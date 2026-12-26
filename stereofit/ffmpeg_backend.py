"""FFmpeg/FFprobe backend: probing durations, converting and safe copying."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from .models import Action, Job, JobStatus, RunSummary, resolution_limit

# Conservative MP4 profile for car head units: H.264 Baseline, up to 1080p at
# 30 fps, 4:2:0 colour, AAC-LC stereo and the index at the start of the file.
DEFAULT_LIMIT = resolution_limit()
MAX_WIDTH = DEFAULT_LIMIT.width
MAX_HEIGHT = DEFAULT_LIMIT.height
MAX_FPS = 30


def video_filter(max_resolution: Optional[str] = None) -> str:
    """FFmpeg scale/fps filter for the selected maximum resolution."""
    limit = resolution_limit(max_resolution)
    if limit.width is None or limit.height is None:
        # No limit: keep the source dimensions and only normalise frame rate.
        return f"fps={MAX_FPS}"
    return (
        f"scale=w='min({limit.width},iw)':h='min({limit.height},ih)'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"fps={MAX_FPS}"
    )


VIDEO_FILTER = video_filter()
AUDIO_BITRATE = "192k"
VIDEO_AUDIO_BITRATE = "160k"
COPY_CHUNK_SIZE = 1024 * 1024

_PROGRESS_KEYS = {
    "frame",
    "fps",
    "bitrate",
    "total_size",
    "out_time_us",
    "out_time_ms",
    "out_time",
    "dup_frames",
    "drop_frames",
    "speed",
    "progress",
}
_VERSION_RE = re.compile(r"ffmpeg version (\S+)")


class ConversionSetupError(RuntimeError):
    """Raised when a run cannot start (missing FFmpeg, output dir, ...)."""


class ConversionError(RuntimeError):
    """A single file could not be converted."""


class CancelledError(Exception):
    """The user cancelled the run."""


def _no_window_flags() -> int:
    """Prevent console windows popping up on Windows."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


@dataclass(frozen=True)
class FFmpegTools:
    """Locations and version of the external FFmpeg binaries."""

    ffmpeg: Optional[str] = None
    ffprobe: Optional[str] = None
    version: Optional[str] = None
    error: Optional[str] = None

    @property
    def available(self) -> bool:
        return bool(self.ffmpeg and self.ffprobe and not self.error)

    @property
    def label(self) -> str:
        if self.available:
            return f"FFmpeg {self.version}" if self.version else "FFmpeg ready"
        return "FFmpeg not found"

    @classmethod
    def discover(cls) -> "FFmpegTools":
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg and not ffprobe:
            return cls(
                error="FFmpeg was not found on PATH. Install FFmpeg (which includes "
                "ffprobe), make sure it is on PATH, then restart StereoFit."
            )
        if not ffmpeg:
            return cls(
                ffprobe=ffprobe,
                error="ffmpeg was not found on PATH. Install FFmpeg, make sure it is "
                "on PATH, then restart StereoFit.",
            )
        if not ffprobe:
            return cls(
                ffmpeg=ffmpeg,
                error="ffprobe was not found on PATH. It is normally installed together "
                "with FFmpeg; add it to PATH and restart StereoFit.",
            )
        try:
            completed = subprocess.run(
                [ffmpeg, "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=_no_window_flags(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return cls(error=f"FFmpeg could not be started: {exc}")
        if completed.returncode != 0:
            return cls(error="FFmpeg was found but failed to start. Check your installation.")
        first_line = (completed.stdout or "").splitlines()[0] if completed.stdout else ""
        match = _VERSION_RE.search(first_line)
        version = match.group(1) if match else None
        return cls(ffmpeg=ffmpeg, ffprobe=ffprobe, version=version)


def _output_extension(path: Path) -> str:
    return path.suffix.lower().lstrip(".")


def _video_encoder_args(ext: str, scale_filter: str = VIDEO_FILTER) -> List[str]:
    """FFmpeg output options for *ext* after the input mappings.

    The default (MP4) profile is the conservative H.264 Baseline + AAC one.
    Other non-blacklisted output containers get a compatible, sensible codec
    pair instead of failing on an unsupported muxing/codec combination.
    """
    h264 = [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-profile:v",
        "baseline",
        "-level:v",
        "4.0",
        "-pix_fmt",
        "yuv420p",
    ]
    aac = [
        "-c:a",
        "aac",
        "-b:a",
        VIDEO_AUDIO_BITRATE,
        "-ac",
        "2",
        "-ar",
        "48000",
    ]
    if ext in ("mp4", "mov", "m4v"):
        args = ["-vf", scale_filter] + h264 + aac + ["-movflags", "+faststart"]
        if ext == "m4v":
            args += ["-f", "mp4"]
        return args + ["-max_muxing_queue_size", "2048"]
    if ext in ("mkv", "ts", "mts", "m2ts", "flv", "3gp", "3g2", "f4v"):
        args = ["-vf", scale_filter] + h264 + aac
        if ext == "f4v":
            args += ["-f", "mp4"]
        return args + ["-max_muxing_queue_size", "2048"]
    if ext == "avi":
        return (
            ["-vf", scale_filter]
            + h264
            + [
                "-c:a",
                "libmp3lame",
                "-b:a",
                AUDIO_BITRATE,
                "-ac",
                "2",
                "-ar",
                "44100",
                "-max_muxing_queue_size",
                "2048",
            ]
        )
    if ext in ("wmv", "asf"):
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "wmv2",
            "-b:v",
            "5M",
            "-c:a",
            "wmav2",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "2",
            "-ar",
            "44100",
        ]
    if ext == "webm":
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "libvpx-vp9",
            "-b:v",
            "0",
            "-crf",
            "32",
            "-row-mt",
            "1",
            "-c:a",
            "libopus",
            "-b:a",
            "128k",
            "-ac",
            "2",
            "-ar",
            "48000",
        ]
    if ext == "ogv":
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "libtheora",
            "-q:v",
            "7",
            "-c:a",
            "libvorbis",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "2",
            "-ar",
            "44100",
        ]
    if ext in ("mpg", "mpeg", "mpe"):
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "mpeg2video",
            "-q:v",
            "3",
            "-c:a",
            "libmp3lame",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "2",
            "-ar",
            "44100",
        ]
    if ext == "m2v":
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "mpeg2video",
            "-q:v",
            "3",
            "-an",
        ]
    if ext == "vob":
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "mpeg2video",
            "-q:v",
            "3",
            "-c:a",
            "mp2",
            "-b:a",
            AUDIO_BITRATE,
            "-ac",
            "2",
            "-ar",
            "48000",
        ]
    if ext == "mxf":
        return [
            "-vf",
            scale_filter,
            "-c:v",
            "mpeg2video",
            "-q:v",
            "3",
            "-c:a",
            "pcm_s16le",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-f",
            "mxf",
        ]
    return ["-vf", scale_filter] + h264 + aac + ["-max_muxing_queue_size", "2048"]


def build_video_command(
    tools: FFmpegTools,
    source: Path,
    destination: Path,
    *,
    max_resolution: Optional[str] = None,
) -> List[str]:
    """Command that transcodes *source* to the destination container.

    The destination extension picks the output profile; MP4 remains the
    conservative H.264 Baseline + AAC target.  Non-blacklisted destination
    formats such as MKV or MOV use the same H.264/AAC encodings where the
    container supports them.  *max_resolution* selects one of the
    :data:`stereofit.models.RESOLUTION_LIMITS` presets (1080p by default).
    """
    ext = _output_extension(destination)
    return [
        tools.ffmpeg or "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-nostats",
        "-progress",
        "pipe:1",
        "-i",
        str(source),
        "-map",
        "0:v:0?",
        "-map",
        "0:a:0?",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    ] + _video_encoder_args(ext, video_filter(max_resolution)) + [str(destination)]


def _audio_encoder_args(ext: str) -> List[str]:
    """FFmpeg output options for an audio-only destination extension."""
    profiles = {
        "mp3": [
            "-c:a",
            "libmp3lame",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
            "-id3v2_version",
            "3",
            "-write_id3v1",
            "1",
        ],
        "wav": ["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"],
        "flac": ["-c:a", "flac", "-ar", "44100", "-ac", "2"],
        "m4a": [
            "-c:a",
            "aac",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
        ],
        "aac": ["-c:a", "aac", "-b:a", AUDIO_BITRATE, "-ar", "44100", "-ac", "2"],
        "ogg": [
            "-c:a",
            "libvorbis",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
        ],
        "oga": [
            "-c:a",
            "libvorbis",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
        ],
        "opus": [
            "-c:a",
            "libopus",
            "-b:a",
            "128k",
            "-ar",
            "48000",
            "-ac",
            "2",
        ],
        "wma": [
            "-c:a",
            "wmav2",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
        ],
        "aiff": ["-c:a", "pcm_s16be", "-ar", "44100", "-ac", "2"],
        "aif": ["-c:a", "pcm_s16be", "-ar", "44100", "-ac", "2"],
        "alac": ["-c:a", "alac", "-ar", "44100", "-ac", "2"],
        "ac3": ["-c:a", "ac3", "-b:a", AUDIO_BITRATE, "-ar", "48000", "-ac", "2"],
        "amr": [
            "-c:a",
            "libopencore_amrnb",
            "-b:a",
            "12.2k",
            "-ar",
            "8000",
            "-ac",
            "1",
        ],
        "mka": [
            "-c:a",
            "libmp3lame",
            "-b:a",
            AUDIO_BITRATE,
            "-ar",
            "44100",
            "-ac",
            "2",
        ],
        "wv": ["-c:a", "wavpack", "-ar", "44100", "-ac", "2"],
        "caf": ["-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2"],
    }
    return list(
        profiles.get(
            ext,
            ["-c:a", "libmp3lame", "-b:a", AUDIO_BITRATE, "-ar", "44100", "-ac", "2"],
        )
    )


def build_audio_command(tools: FFmpegTools, source: Path, destination: Path) -> List[str]:
    """Command that extracts/converts the first audio stream to the target format.

    The default target is MP3 (no video); other non-blacklisted destinations
    such as WAV choose the matching audio encoder and container.
    """
    ext = _output_extension(destination)
    return [
        tools.ffmpeg or "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-nostats",
        "-progress",
        "pipe:1",
        "-i",
        str(source),
        "-map",
        "0:a:0?",
        "-vn",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    ] + _audio_encoder_args(ext) + [str(destination)]


def probe_duration(ffprobe: Optional[str], source: Path) -> Optional[float]:
    """Return the media duration in seconds, or None when it cannot be read."""
    if not ffprobe:
        return None
    try:
        completed = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(source),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=_no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    try:
        value = float((completed.stdout or "").strip().splitlines()[0])
    except (ValueError, IndexError):
        return None
    if value <= 0 or value != value or value == float("inf"):
        return None
    return value


def copy_file(
    source: Path,
    destination: Path,
    *,
    on_progress: Optional[Callable[[float], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Copy *source* to *destination* atomically with progress reporting.

    The data is written to a hidden temporary file next to the destination and
    renamed into place only after a complete copy.
    """
    cancel = cancel_event or threading.Event()
    try:
        total = source.stat().st_size
    except OSError:
        total = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{destination.stem}.", suffix=f".part{destination.suffix}", dir=str(destination.parent)
    )
    temp_path = Path(temp_name)
    copied = 0
    try:
        with os.fdopen(fd, "wb") as dst, open(source, "rb") as src:
            while True:
                if cancel.is_set():
                    raise CancelledError()
                chunk = src.read(COPY_CHUNK_SIZE)
                if not chunk:
                    break
                dst.write(chunk)
                copied += len(chunk)
                if on_progress is not None:
                    on_progress(min(1.0, copied / total) if total > 0 else 0.0)
        if cancel.is_set():
            raise CancelledError()
        os.replace(temp_path, destination)
        try:
            shutil.copystat(source, destination)
        except OSError:
            pass
        if on_progress is not None:
            on_progress(1.0)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def _make_temp_path(output_path: Path) -> Path:
    """Reserve a hidden temporary file next to the final output.

    The suffix is kept so FFmpeg can infer the container from the extension.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{output_path.stem}.",
        suffix=f".part{output_path.suffix or '.tmp'}",
        dir=str(output_path.parent),
    )
    os.close(fd)
    return Path(name)


def _short_error(text: str, temp_path: Path, output_path: Path, limit: int = 320) -> str:
    cleaned = text.replace(str(temp_path), output_path.name).replace(str(output_path), output_path.name)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return "FFmpeg could not convert this file."
    if len(cleaned) > limit:
        # FFmpeg prints the decisive diagnostic last (for example an assertion
        # failure), so keep the end of the output when shortening it.
        cleaned = "…" + cleaned[-(limit - 1):].lstrip()
    return cleaned


class ConversionEngine:
    """Run planned jobs sequentially in a worker thread.

    One engine instance is intended for one run.  Call :meth:`cancel` from any
    thread to stop the current FFmpeg process (or copy) and skip the remaining
    jobs.  Callbacks are invoked from the thread that called :meth:`run`.
    """

    def __init__(self, tools: FFmpegTools) -> None:
        self.tools = tools
        self._cancel_event = threading.Event()
        self._proc_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

    @property
    def cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def cancel(self) -> None:
        """Ask the run to stop and terminate the active FFmpeg process."""
        self._cancel_event.set()
        with self._proc_lock:
            proc = self._proc
        if proc is not None:
            self._stop_process(proc)

    def run(
        self,
        jobs: Sequence[Job],
        *,
        on_job: Optional[Callable[[int, JobStatus, float, str], None]] = None,
    ) -> RunSummary:
        """Process *jobs* in order and return a :class:`RunSummary`.

        *on_job(job_id, status, progress, message)* is called for every state
        change and progress update.  Jobs not reached because of cancellation
        keep their previous state; the caller is responsible for marking them
        cancelled.
        """
        jobs = list(jobs)
        summary = RunSummary(total=len(jobs))
        started = time.monotonic()
        emit = on_job or (lambda *args, **kwargs: None)

        if not self.tools.available:
            raise ConversionSetupError(
                self.tools.error or "FFmpeg and ffprobe are required to convert files."
            )
        if not jobs:
            summary.elapsed = time.monotonic() - started
            return summary
        if any(job.action is Action.ANALYZE for job in jobs):
            raise ConversionSetupError(
                "Cannot start conversion while files are still being analyzed."
            )

        try:
            for job in jobs:
                job.output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConversionSetupError(
                f"Could not create the output folder {jobs[0].output_path.parent}: "
                f"{exc.strerror or exc}"
            ) from exc

        try:
            for job in jobs:
                if self._cancel_event.is_set():
                    summary.cancelled = True
                    break
                emit(job.id, JobStatus.RUNNING, 0.0, "")
                try:
                    if job.action is Action.COPY:
                        self._run_copy(job, emit, summary)
                    elif job.action is Action.CONVERT_VIDEO:
                        self._run_ffmpeg_job(
                            job,
                            emit,
                            lambda tools, source, destination, job=job: build_video_command(
                                tools,
                                source,
                                destination,
                                max_resolution=job.max_resolution,
                            ),
                        )
                        summary.converted += 1
                        emit(
                            job.id,
                            JobStatus.DONE,
                            1.0,
                            f"Converted to {job.output_ext.upper()}",
                        )
                    else:
                        self._run_ffmpeg_job(job, emit, build_audio_command)
                        summary.converted += 1
                        detail = (
                            f"Audio extracted to {job.output_ext.upper()}"
                            if job.removes_video
                            else f"Converted to {job.output_ext.upper()}"
                        )
                        emit(job.id, JobStatus.DONE, 1.0, detail)
                except CancelledError:
                    emit(job.id, JobStatus.CANCELLED, 0.0, "Cancelled")
                    summary.cancelled = True
                    break
                except (_JobFailure, ConversionError, OSError) as exc:
                    message = str(exc) or "Conversion failed."
                    summary.failed += 1
                    summary.failures.append((job.input_path.name, message))
                    emit(job.id, JobStatus.FAILED, 0.0, message)
        finally:
            summary.elapsed = time.monotonic() - started
        return summary

    # ------------------------------------------------------------------ copy
    def _run_copy(
        self,
        job: Job,
        emit: Callable[[int, JobStatus, float, str], None],
        summary: RunSummary,
    ) -> None:
        try:
            same = job.in_place or job.input_path.resolve() == job.output_path.resolve()
        except OSError:
            same = job.in_place
        if same:
            summary.already_present += 1
            emit(job.id, JobStatus.DONE, 1.0, "Already in the output folder")
            return
        if not job.input_path.exists():
            raise _JobFailure("Input file no longer exists.")

        # copy_file reports every chunk (1 MiB).  Forward at most a handful of
        # updates per second so a fast copy of a huge file cannot flood the
        # GUI event queue; the final DONE event always reports 100%.
        last_fraction = 0.0
        last_emit = time.monotonic()

        def progress(fraction: float) -> None:
            nonlocal last_fraction, last_emit
            if fraction >= 1.0:
                return
            now = time.monotonic()
            if fraction - last_fraction >= 0.02 and now - last_emit >= 0.08:
                last_fraction = fraction
                last_emit = now
                emit(job.id, JobStatus.RUNNING, fraction, "")

        try:
            copy_file(
                job.input_path,
                job.output_path,
                on_progress=progress,
                cancel_event=self._cancel_event,
            )
        except CancelledError:
            raise
        except OSError as exc:
            raise _JobFailure(f"Could not copy file: {exc.strerror or exc}") from exc
        summary.copied += 1
        emit(job.id, JobStatus.DONE, 1.0, "Copied unchanged")

    # --------------------------------------------------------------- ffmpeg
    def _run_ffmpeg_job(
        self,
        job: Job,
        emit: Callable[[int, JobStatus, float, str], None],
        builder: Callable[[FFmpegTools, Path, Path], List[str]],
    ) -> None:
        if not job.input_path.exists():
            raise _JobFailure("Input file no longer exists.")
        if self._cancel_event.is_set():
            raise CancelledError()
        duration = job.media_duration
        if duration is None or duration <= 0 or duration != duration:
            # Jobs planned without an add-time probe (for example from the core
            # API) still get progress reporting via a quick FFprobe call.
            duration = probe_duration(self.tools.ffprobe, job.input_path)
        if self._cancel_event.is_set():
            raise CancelledError()

        temp_path = _make_temp_path(job.output_path)
        try:
            cmd = builder(self.tools, job.input_path, temp_path)

            def progress(fraction: float) -> None:
                emit(job.id, JobStatus.RUNNING, max(0.0, min(0.99, fraction)), "")

            self._execute_ffmpeg(
                cmd,
                duration=duration,
                on_progress=progress,
                temp_path=temp_path,
                output_path=job.output_path,
            )
            if self._cancel_event.is_set():
                raise CancelledError()
            os.replace(temp_path, job.output_path)
        except CancelledError:
            raise
        except ConversionError:
            raise
        except OSError as exc:
            raise _JobFailure(f"Could not write output file: {exc.strerror or exc}") from exc
        finally:
            try:
                temp_path.unlink()
            except OSError:
                pass

    def _execute_ffmpeg(
        self,
        cmd: Sequence[str],
        *,
        duration: Optional[float],
        on_progress: Callable[[float], None],
        temp_path: Path,
        output_path: Path,
    ) -> None:
        try:
            proc = subprocess.Popen(
                list(cmd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=_no_window_flags(),
            )
        except OSError as exc:
            raise _JobFailure(f"Could not start FFmpeg: {exc.strerror or exc}") from exc

        with self._proc_lock:
            self._proc = proc
        # Close the race where cancel() was called between Popen and registering
        # the process above.
        if self._cancel_event.is_set():
            self._stop_process(proc)

        captured: List[str] = []
        try:
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    key, sep, value = line.partition("=")
                    if sep and (key in _PROGRESS_KEYS or key.endswith("_q")):
                        if key in ("out_time_us", "out_time_ms"):
                            try:
                                microseconds = float(value)
                            except ValueError:
                                continue
                            if duration and microseconds > 0:
                                on_progress(microseconds / 1_000_000.0 / duration)
                        elif key == "progress" and value == "end":
                            on_progress(0.995)
                    else:
                        captured.append(line)
                        if len(captured) > 30:
                            del captured[0]
            returncode = proc.wait()
        finally:
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            with self._proc_lock:
                if self._proc is proc:
                    self._proc = None

        if self._cancel_event.is_set():
            raise CancelledError()
        if returncode != 0:
            text = " ".join(captured[-6:]) if captured else ""
            detail = _short_error(text, temp_path, output_path)
            if not text:
                detail = f"FFmpeg could not convert this file (exit code {returncode})."
            raise ConversionError(detail)

    @staticmethod
    def _stop_process(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
        except OSError:
            return
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        except OSError:
            pass


class _JobFailure(Exception):
    """Internal wrapper for a user-facing per-file failure message."""
