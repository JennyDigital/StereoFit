"""Inspect media files with FFprobe to learn their container contents.

An extension such as ``.mp4`` only names a container.  Compatibility depends on
the actual primary video and audio encodings inside it, so every queued file is
inspected in the background and the result is attached to its ``InputFile``.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from .codecs import codec_group_for
from .models import MediaKind

PROBE_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class VideoEncoding:
    """The primary non-cover-art video stream of a file."""

    codec_name: Optional[str] = None
    codec_group: Optional[str] = None
    profile: Optional[str] = None
    pix_fmt: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None


@dataclass(frozen=True)
class AudioEncoding:
    """The primary audio stream of a file."""

    codec_name: Optional[str] = None
    codec_group: Optional[str] = None
    profile: Optional[str] = None
    channels: Optional[int] = None
    sample_rate: Optional[int] = None


@dataclass(frozen=True)
class MediaInfo:
    """What FFprobe found in a file.  ``probe_error`` marks unreadable files."""

    video: Optional[VideoEncoding] = None
    audio: Optional[AudioEncoding] = None
    duration: Optional[float] = None
    probe_error: Optional[str] = None

    @property
    def readable(self) -> bool:
        return self.probe_error is None


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _parse_int(value: Any) -> Optional[int]:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _parse_positive_float(value: Any) -> Optional[float]:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number <= 0 or number != number or number == float("inf"):
        return None
    return number


def parse_frame_rate(value: Any) -> Optional[float]:
    """Parse an FFprobe rational frame rate such as ``30000/1001``."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ("0/0", "N/A"):
        return None
    if "/" in text:
        numerator, _, denominator = text.partition("/")
        try:
            top = float(numerator)
            bottom = float(denominator)
        except ValueError:
            return None
        if bottom == 0 or top <= 0:
            return None
        rate = top / bottom
    else:
        try:
            rate = float(text)
        except ValueError:
            return None
    if rate <= 0 or rate != rate or rate == float("inf") or rate > 1000:
        return None
    return rate


def _clean_probe_error(stderr: str, returncode: int = 0) -> str:
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    message = lines[-1] if lines else ""
    if not message:
        message = (
            f"ffprobe exited with code {returncode}."
            if returncode
            else "ffprobe could not read this file."
        )
    if len(message) > 200:
        message = message[:199].rstrip() + "…"
    return message


def _video_encoding(stream: Dict[str, Any]) -> VideoEncoding:
    codec_name = stream.get("codec_name")
    fps = parse_frame_rate(stream.get("avg_frame_rate"))
    if fps is None:
        fps = parse_frame_rate(stream.get("r_frame_rate"))
    return VideoEncoding(
        codec_name=codec_name,
        codec_group=codec_group_for(MediaKind.VIDEO, codec_name),
        profile=stream.get("profile"),
        pix_fmt=stream.get("pix_fmt"),
        width=_parse_int(stream.get("width")),
        height=_parse_int(stream.get("height")),
        fps=fps,
    )


def _audio_encoding(stream: Dict[str, Any]) -> AudioEncoding:
    codec_name = stream.get("codec_name")
    return AudioEncoding(
        codec_name=codec_name,
        codec_group=codec_group_for(MediaKind.AUDIO, codec_name),
        profile=stream.get("profile"),
        channels=_parse_int(stream.get("channels")),
        sample_rate=_parse_int(stream.get("sample_rate")),
    )


def _is_attached_picture(stream: Dict[str, Any]) -> bool:
    disposition = stream.get("disposition")
    return bool(isinstance(disposition, dict) and disposition.get("attached_pic"))


def probe_media_file(
    ffprobe: Optional[str], path: Path, *, timeout: float = PROBE_TIMEOUT_SECONDS
) -> MediaInfo:
    """Run FFprobe once and return the primary video/audio encodings.

    Failures never raise: they come back as ``MediaInfo(probe_error=...)`` so
    the planner can treat the file as incompatible (and note that inspection
    failed) instead of crashing the queue.
    """
    if not ffprobe:
        return MediaInfo(probe_error="ffprobe is not available.")
    try:
        completed = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_no_window_flags(),
        )
    except subprocess.TimeoutExpired:
        return MediaInfo(probe_error="ffprobe timed out while reading this file.")
    except OSError as exc:
        return MediaInfo(probe_error=f"ffprobe could not be started: {exc.strerror or exc}")
    if completed.returncode != 0:
        return MediaInfo(
            probe_error=_clean_probe_error(completed.stderr, completed.returncode)
        )
    try:
        payload = json.loads(completed.stdout or "")
    except (json.JSONDecodeError, ValueError):
        return MediaInfo(probe_error="ffprobe returned invalid JSON.")
    if not isinstance(payload, dict):
        return MediaInfo(probe_error="ffprobe returned an unexpected result.")

    streams = payload.get("streams")
    streams = streams if isinstance(streams, list) else []
    fmt = payload.get("format")
    fmt = fmt if isinstance(fmt, dict) else {}
    duration = _parse_positive_float(fmt.get("duration"))

    video_stream: Optional[Dict[str, Any]] = None
    audio_stream: Optional[Dict[str, Any]] = None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        codec_type = stream.get("codec_type")
        if codec_type == "video" and video_stream is None and not _is_attached_picture(stream):
            video_stream = stream
        elif codec_type == "audio" and audio_stream is None:
            audio_stream = stream

    if video_stream is None and audio_stream is None:
        return MediaInfo(
            duration=duration,
            probe_error="No audio or video streams were found in this file.",
        )

    return MediaInfo(
        video=_video_encoding(video_stream) if video_stream is not None else None,
        audio=_audio_encoding(audio_stream) if audio_stream is not None else None,
        duration=duration,
    )
