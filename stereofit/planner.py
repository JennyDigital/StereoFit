"""Decide what happens to each input file and where its output goes.

Only files whose container format or whose actual audio/video encodings are
unticked (or that must lose their video track in audio-only mode) are
converted.  Everything else is copied unchanged.  Compatibility is checked with
FFprobe data attached to each :class:`InputFile`; files that have not been
inspected yet get a temporary ``ANALYZE`` action.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

from .codecs import codec_spec, required_codecs
from .compatibility import CompatibilityRules
from .media import MediaInfo
from .models import (
    Action,
    DEFAULT_MAX_RESOLUTION,
    InputFile,
    Job,
    MediaKind,
    resolution_limit,
)
from .scanner import extension_of

# Pass-through limits mirror the conversion target profile.  A file with a
# ticked codec that exceeds these would still choke a cheap head unit, so it is
# converted to stay within the same safe bounds.  Keep in sync with
# ffmpeg_backend.MAX_WIDTH / MAX_HEIGHT / MAX_FPS.
_DEFAULT_RESOLUTION = resolution_limit(DEFAULT_MAX_RESOLUTION)
MAX_PASSTHROUGH_WIDTH = _DEFAULT_RESOLUTION.width
MAX_PASSTHROUGH_HEIGHT = _DEFAULT_RESOLUTION.height
MAX_PASSTHROUGH_FPS = 30.5
MAX_PASSTHROUGH_CHANNELS = 2
MAX_PASSTHROUGH_SAMPLE_RATE = 48000
# 8-bit planar 4:2:0 is what the H.264 Baseline output produces.  Full-range
# yuvj420p is the same bit depth/subsampling, just with a full-range flag.
ACCEPTED_PIXEL_FORMATS = frozenset({"yuv420p", "yuvj420p"})


def _pixel_format_reason(pix_fmt: str) -> str:
    lowered = pix_fmt.lower()
    if any(token in lowered for token in ("10", "12", "16", "p10", "p12", "p16")):
        return "video over 8-bit"
    if "422" in lowered:
        return "4:2:2 video"
    if "444" in lowered or "rgb" in lowered or "bgr" in lowered:
        return "4:4:4 video"
    return f"video {pix_fmt}"


def _video_reasons(
    info: MediaInfo,
    rules: CompatibilityRules,
    compatible_video_codecs: Set[str],
    *,
    max_width: Optional[int] = MAX_PASSTHROUGH_WIDTH,
    max_height: Optional[int] = MAX_PASSTHROUGH_HEIGHT,
) -> List[str]:
    video = info.video
    if video is None:
        return []
    group = video.codec_group
    if group is None or group not in rules.video_codecs:
        return ["unknown video codec"]
    if group not in compatible_video_codecs:
        return [f"{codec_spec(MediaKind.VIDEO, group).short} unticked"]

    reasons: List[str] = []
    if video.pix_fmt and video.pix_fmt.lower() not in ACCEPTED_PIXEL_FORMATS:
        reasons.append(_pixel_format_reason(video.pix_fmt))
    if (
        max_width is not None
        and max_height is not None
        and video.width is not None
        and video.height is not None
        and (video.width > max_width or video.height > max_height)
    ):
        reasons.append(f"over {max_width}x{max_height}")
    if video.fps is not None and video.fps > MAX_PASSTHROUGH_FPS:
        reasons.append("over 30 fps")
    return reasons


def _audio_reasons(
    info: MediaInfo,
    rules: CompatibilityRules,
    compatible_audio_codecs: Set[str],
    *,
    require_stream: bool,
) -> List[str]:
    audio = info.audio
    if audio is None:
        return ["no audio stream"] if require_stream else []
    group = audio.codec_group
    if group is None or group not in rules.audio_codecs:
        return ["unknown audio codec"]
    if group not in compatible_audio_codecs:
        return [f"{codec_spec(MediaKind.AUDIO, group).short} unticked"]

    reasons: List[str] = []
    if audio.channels is not None and audio.channels > MAX_PASSTHROUGH_CHANNELS:
        reasons.append(f"over {MAX_PASSTHROUGH_CHANNELS} channels")
    if audio.sample_rate is not None and audio.sample_rate > MAX_PASSTHROUGH_SAMPLE_RATE:
        reasons.append("over 48 kHz")
    return reasons


def compatibility_for(
    item: InputFile,
    rules: CompatibilityRules,
    compatible_video: Iterable[str],
    compatible_audio: Iterable[str],
    compatible_video_codecs: Iterable[str],
    compatible_audio_codecs: Iterable[str],
    audio_only: bool,
    *,
    target_video: Optional[str] = None,
    target_audio: Optional[str] = None,
    max_resolution: Optional[str] = None,
) -> Tuple[Optional[Action], Tuple[str, ...]]:
    """Return ``(action, reasons)`` for one input.

    ``action`` is ``None`` while the file still needs FFprobe analysis.  The
    reasons are short user-facing explanations for a conversion (empty for a
    copy or for audio-only extraction, whose badge already says ``AUDIO``).
    """
    if item.needs_analysis:
        return None, ()

    ext = extension_of(item.path)
    video_target = rules.resolve_output_target(
        MediaKind.VIDEO, target_video, compatible_video
    )
    audio_target = rules.resolve_output_target(
        MediaKind.AUDIO, target_audio, compatible_audio
    )
    video_formats = set(compatible_video) | {video_target}
    audio_formats = set(compatible_audio) | {audio_target}
    video_codec_ticks = set(compatible_video_codecs) | set(required_codecs(MediaKind.VIDEO))
    audio_codec_ticks = set(compatible_audio_codecs) | set(required_codecs(MediaKind.AUDIO))

    if audio_only and item.kind is MediaKind.VIDEO:
        # Output must never contain a video track.  Every video file (even one
        # whose container and encodings are ticked) is stripped to target audio.
        return Action.CONVERT_AUDIO, ()

    info = item.info
    if info is not None and not info.readable:
        info = None

    if item.kind is MediaKind.VIDEO:
        if ext not in video_formats:
            return Action.CONVERT_VIDEO, (f"{ext.upper()} unticked",)
        if info is None:
            return Action.CONVERT_VIDEO, ("inspection failed",)
        limit = resolution_limit(max_resolution)
        reasons = _video_reasons(
            info,
            rules,
            video_codec_ticks,
            max_width=limit.width,
            max_height=limit.height,
        )
        reasons += _audio_reasons(
            info, rules, audio_codec_ticks, require_stream=False
        )
        if reasons:
            return Action.CONVERT_VIDEO, tuple(dict.fromkeys(reasons))
        return Action.COPY, ()

    # Standalone audio input, in either normal or Audio only mode.
    if ext not in audio_formats:
        return Action.CONVERT_AUDIO, (f"{ext.upper()} unticked",)
    if info is None:
        return Action.CONVERT_AUDIO, ("inspection failed",)
    reasons = _audio_reasons(info, rules, audio_codec_ticks, require_stream=True)
    if reasons:
        return Action.CONVERT_AUDIO, tuple(reasons)
    return Action.COPY, ()


def decide_action(
    ext: str,
    kind: MediaKind,
    info: Optional[MediaInfo],
    rules: CompatibilityRules,
    compatible_video: Iterable[str],
    compatible_audio: Iterable[str],
    compatible_video_codecs: Iterable[str],
    compatible_audio_codecs: Iterable[str],
    audio_only: bool,
    *,
    analyzed: bool = True,
    target_video: Optional[str] = None,
    target_audio: Optional[str] = None,
    max_resolution: Optional[str] = None,
) -> Action:
    """Convenience wrapper returning just the action for a single file."""
    probe = InputFile(Path(f"input.{ext.lower().lstrip('.')}"), kind, info=info, analyzed=analyzed)
    action, _reasons = compatibility_for(
        probe,
        rules,
        compatible_video,
        compatible_audio,
        compatible_video_codecs,
        compatible_audio_codecs,
        audio_only,
        target_video=target_video,
        target_audio=target_audio,
        max_resolution=max_resolution,
    )
    return action if action is not None else Action.ANALYZE


def _same_folder(path: Path, folder: Path) -> bool:
    try:
        return path.parent.resolve() == folder
    except OSError:
        return path.parent.absolute() == folder


def _key(name: str) -> str:
    # FAT-formatted USB sticks and SD cards are case-insensitive, so treat
    # "Movie.mp4" and "movie.mp4" as the same output name on every platform.
    return name.casefold()


def _unique_name(desired: str, taken: Set[str]) -> str:
    if _key(desired) not in taken:
        taken.add(_key(desired))
        return desired
    stem = Path(desired).stem
    suffix = Path(desired).suffix
    counter = 1
    while True:
        candidate = f"{stem} ({counter}){suffix}"
        if _key(candidate) not in taken:
            taken.add(_key(candidate))
            return candidate
        counter += 1


def plan_jobs(
    inputs: Iterable[InputFile],
    rules: CompatibilityRules,
    compatible_video: Iterable[str],
    compatible_audio: Iterable[str],
    audio_only: bool,
    output_dir: Path,
    *,
    compatible_video_codecs: Optional[Iterable[str]] = None,
    compatible_audio_codecs: Optional[Iterable[str]] = None,
    target_video: Optional[str] = None,
    target_audio: Optional[str] = None,
    max_resolution: Optional[str] = None,
) -> List[Job]:
    """Build the complete, collision-free output plan.

    Compatibility requires both a ticked container format and ticked encodings
    for the streams inside the file.  Compatible files are copied unchanged.
    Incompatible video files become ``target_video`` (MP4) and incompatible
    audio files become ``target_audio`` (MP3).  In audio-only mode every video
    input is stripped to target audio.

    Files that have not been analyzed yet get a temporary ``ANALYZE`` action and
    placeholder output name.  They are never scheduled for conversion; callers
    re-plan once FFprobe results arrive.

    Output files are written flat into *output_dir*.  Existing names are never
    overwritten with a different source: a ``name (1).ext`` suffix is added
    instead.  A compatible file that already lives in the output folder is
    left in place and no copy is made.
    """
    output_dir = Path(output_dir).expanduser()
    try:
        output_dir = output_dir.resolve()
    except OSError:
        output_dir = output_dir.absolute()

    items = list(inputs)
    resolution = resolution_limit(max_resolution)
    video_target = rules.resolve_output_target(
        MediaKind.VIDEO, target_video, compatible_video
    )
    audio_target = rules.resolve_output_target(
        MediaKind.AUDIO, target_audio, compatible_audio
    )
    video_format_ticks = set(compatible_video) | {video_target}
    audio_format_ticks = set(compatible_audio) | {audio_target}
    video_codec_ticks = (
        set(rules.default_video_codecs_compatible)
        if compatible_video_codecs is None
        else set(compatible_video_codecs)
    ) | set(required_codecs(MediaKind.VIDEO))
    audio_codec_ticks = (
        set(rules.default_audio_codecs_compatible)
        if compatible_audio_codecs is None
        else set(compatible_audio_codecs)
    ) | set(required_codecs(MediaKind.AUDIO))

    # Names of all source files sitting in the output folder are reserved so a
    # conversion can never clobber one of its own inputs.
    taken: Set[str] = set()
    for item in items:
        if _same_folder(item.path, output_dir):
            taken.add(_key(item.path.name))

    jobs: List[Job] = []
    for index, item in enumerate(items, start=1):
        ext = extension_of(item.path)
        media_duration = (
            item.info.duration
            if item.info is not None and item.info.duration is not None
            else None
        )

        if item.needs_analysis:
            jobs.append(
                Job(
                    id=index,
                    input_path=item.path,
                    # Placeholder only; the real name is planned after analysis.
                    output_path=output_dir / item.path.name,
                    action=Action.ANALYZE,
                    media_kind=item.kind,
                    input_ext=ext,
                    output_ext=ext,
                    origin=item.origin,
                    media_duration=media_duration,
                    max_resolution=resolution.value,
                )
            )
            continue

        action, reason_tuple = compatibility_for(
            item,
            rules,
            video_format_ticks,
            audio_format_ticks,
            video_codec_ticks,
            audio_codec_ticks,
            audio_only,
            target_video=video_target,
            target_audio=audio_target,
            max_resolution=resolution.value,
        )
        if action is None:  # pragma: no cover - needs_analysis handled above
            action = Action.ANALYZE
        reason = " + ".join(reason_tuple)

        if action is Action.COPY:
            output_ext = ext
            if _same_folder(item.path, output_dir):
                in_place = True
                output_path = item.path
            else:
                in_place = False
                final_name = _unique_name(item.path.name, taken)
                output_path = output_dir / final_name
        else:
            in_place = False
            if action is Action.CONVERT_VIDEO:
                output_ext = video_target
            elif action is Action.CONVERT_AUDIO:
                output_ext = audio_target
            else:
                output_ext = ext
            desired = f"{item.path.stem}.{output_ext}"
            final_name = _unique_name(desired, taken)
            output_path = output_dir / final_name

        jobs.append(
            Job(
                id=index,
                input_path=item.path,
                output_path=output_path,
                action=action,
                media_kind=item.kind,
                input_ext=ext,
                output_ext=output_ext,
                origin=item.origin,
                reason=reason,
                media_duration=media_duration,
                in_place=in_place,
                max_resolution=resolution.value,
            )
        )
    return jobs


def badge_for(job: Job) -> Tuple[str, str]:
    """Return ``(label, tone)`` for the action pill shown on an input row.

    Tones are ``"keep"``, ``"convert"``, ``"audio"`` and ``"check"``; the GUI
    maps them to colours.
    """
    if job.action is Action.ANALYZE:
        return "CHECK", "check"
    if job.action is Action.COPY:
        return "KEEP", "keep"
    if job.action is Action.CONVERT_AUDIO and job.media_kind is MediaKind.VIDEO:
        return "AUDIO", "audio"
    return "CONVERT", "convert"


def plan_counts(jobs: Iterable[Job]) -> Tuple[int, int]:
    """Return ``(files_to_convert, files_to_copy)`` for settled jobs."""
    convert = 0
    copy = 0
    for job in jobs:
        if job.action is Action.COPY:
            copy += 1
        elif job.action is not Action.ANALYZE:
            convert += 1
    return convert, copy


def analysis_count(jobs: Iterable[Job]) -> int:
    """Number of jobs still waiting for FFprobe analysis."""
    return sum(1 for job in jobs if job.action is Action.ANALYZE)


def convert_button_text(jobs: Iterable[Job]) -> str:
    jobs = list(jobs)
    pending = analysis_count(jobs)
    if not jobs:
        return "Convert files"
    if pending:
        return f"Analyzing {pending} file{'s' if pending != 1 else ''}…"
    convert, copy = plan_counts(jobs)
    if convert and copy:
        return f"Convert {convert} · Copy {copy}"
    if convert:
        return f"Convert {convert} file{'s' if convert != 1 else ''}"
    return f"Copy {copy} file{'s' if copy != 1 else ''}"


def input_subline(job: Job, limit: Optional[int] = None) -> str:
    """Small second line under a filename in the input list.

    Conversions explain *why* they are needed (for example "HEVC unticked" or
    "AC-3 unticked"), which is especially useful when an MP4 is converted even
    though its container format is ticked.  When *limit* is given the text is
    fitted to that many characters.
    """
    if job.action is Action.ANALYZE:
        return _shorten("Checking encodings…", limit) if limit is not None else "Checking encodings…"

    if limit is None:
        output_name = _shorten(job.output_name, 30)
        if job.action is Action.COPY:
            detail = "stays in output folder" if job.in_place else "copied unchanged"
            if job.origin:
                return f"{_shorten(job.origin, 24)}  ·  {detail}"
            return detail.capitalize()
        arrow = f"→ {output_name}"
        if job.removes_video:
            arrow += "  ·  video removed"
        if job.reason:
            return f"{job.reason}  {arrow}"
        if job.origin:
            arrow = f"{_shorten(job.origin, 24)}  {arrow}"
        return arrow

    limit = max(12, int(limit))
    if job.action is Action.COPY:
        detail = "stays in output folder" if job.in_place else "copied unchanged"
        fallback = "Stays in output folder" if job.in_place else "Copied unchanged"
        if not job.origin:
            return _shorten(fallback, limit)
        separator = "  ·  "
        room = limit - len(detail) - len(separator)
        # A heavily truncated origin (for example "de…ay") is less useful than
        # simply showing the action, so drop the origin unless ~10 chars fit.
        if room < 10:
            return _shorten(fallback, limit)
        return f"{_shorten_path_tail(job.origin, room)}{separator}{detail}"

    tail = "  ·  video removed" if job.removes_video else ""
    # At very narrow widths use a shorter note instead of losing the filename.
    if job.removes_video and limit < len("→ ") + 8 + len(tail) + 2:
        tail = " · no video"

    if job.reason:
        arrow = f"→ {job.output_name}{tail}"
        candidate = f"{job.reason}  {arrow}"
        if len(candidate) <= limit:
            return candidate
        # Keep the explanation and shorten the output name; the right pane
        # still shows the full planned filename.
        available = limit - len(job.reason) - 2 - len("→ ") - len(tail)
        if available >= 6:
            candidate = f"{job.reason}  → {_shorten(job.output_name, available)}{tail}"
            if len(candidate) <= limit:
                return candidate
        return _shorten(job.reason, limit)

    core = f"→ {job.output_name}{tail}"
    if len(core) > limit:
        available = max(4, limit - len("→ ") - len(tail))
        core = f"→ {_shorten(job.output_name, available)}{tail}"
        if len(core) > limit:
            return _shorten(core, limit)
    if job.origin:
        room = limit - len(core) - 2
        if room >= 8:
            core = f"{_shorten_path_tail(job.origin, room)}  {core}"
    return core


def output_subline(job: Job, limit: Optional[int] = None) -> str:
    """Small second line under an output filename before processing starts."""
    if job.action is Action.ANALYZE:
        text = "Waiting for encoding check"
        return _shorten(text, limit) if limit is not None else text
    if limit is None:
        if job.in_place:
            return "Already in the output folder"
        if job.origin:
            return f"From {_shorten(job.origin + '/' + job.input_name, 46)}"
        return f"From {_shorten(job.input_name, 46)}"

    limit = max(12, int(limit))
    if job.in_place:
        full = "Already in the output folder"
        if len(full) <= limit:
            return full
        return _shorten("Already in output folder", limit)
    source = f"{job.origin}/{job.input_name}" if job.origin else job.input_name
    prefix = "From "
    if len(prefix) + len(source) > limit:
        source = _shorten_path_tail(source, max(4, limit - len(prefix)))
    text = prefix + source
    if len(text) > limit:
        text = _shorten(text, limit)
    return text


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    # Keep the tail so file extensions and final folder names remain visible.
    head = max(2, (limit - 1) // 3)
    tail = limit - 1 - head
    return text[:head].rstrip() + "…" + text[-tail:].lstrip()


def _shorten_path_tail(path_text: str, limit: int) -> str:
    """Shorten a slash-separated path by keeping whole trailing segments.

    ``demo_in/Holiday/Day 1`` with a budget of 15 becomes ``…/Holiday/Day 1``
    rather than cutting folder names in the middle.  A single over-long
    segment falls back to a middle ellipsis so its extension stays visible.
    """
    if len(path_text) <= limit:
        return path_text
    normalised = path_text.replace("\\", "/")
    parts = [part for part in normalised.split("/") if part]
    if len(parts) > 1 and limit >= 4:
        kept: List[str] = []
        used = 2  # leading "…/"
        for part in reversed(parts):
            extra = len(part) + (1 if kept else 0)
            if used + extra <= limit:
                kept.insert(0, part)
                used += extra
            else:
                break
        if kept:
            return "…/" + "/".join(kept)
    return _shorten(parts[-1] if parts else path_text, limit)


def ellipsize_middle(text: str, limit: int) -> str:
    """Public helper used by the GUI for filenames and paths."""
    return _shorten(text, limit)
