"""Human-readable summaries of FFprobe data for the file details window."""

from __future__ import annotations

from typing import List, Optional

from .codecs import codec_group_for, codec_label
from .media import MediaInfo, MediaStream
from .models import MediaKind


def format_bitrate(bit_rate: Optional[int]) -> str:
    """Format a bitrate in bits per second, e.g. ``128 kbps`` or ``1.5 Mbps``."""
    if bit_rate is None or bit_rate <= 0:
        return "Not reported"
    if bit_rate >= 1_000_000:
        value = f"{bit_rate / 1_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{value} Mbps"
    if bit_rate >= 1_000:
        return f"{int(round(bit_rate / 1000))} kbps"
    return f"{bit_rate} bps"


def format_duration(seconds: Optional[float]) -> str:
    """Format a duration as ``m:ss`` or ``h:mm:ss``."""
    if seconds is None or seconds <= 0:
        return "Not reported"
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(size: Optional[int]) -> str:
    """Format a byte count using binary units."""
    if size is None or size <= 0:
        return "Not reported"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            text = f"{value:.1f}".rstrip("0").rstrip(".")
            return f"{text} {unit}"
        value /= 1024.0
    return f"{size} B"


def format_sample_rate(sample_rate: Optional[int]) -> str:
    if sample_rate is None or sample_rate <= 0:
        return ""
    if sample_rate % 1000 == 0:
        return f"{sample_rate // 1000} kHz"
    return f"{sample_rate / 1000:.1f}".rstrip("0").rstrip(".") + " kHz"


def format_fps(fps: Optional[float]) -> str:
    if fps is None or fps <= 0:
        return ""
    text = f"{fps:.2f}".rstrip("0").rstrip(".")
    return f"{text} fps"


def format_channels(stream: MediaStream) -> str:
    channels = stream.channels
    layout = (stream.channel_layout or "").strip()
    if channels == 1:
        return "Mono"
    if channels == 2:
        return "Stereo"
    if layout and layout.casefold() not in ("unknown", "none"):
        return layout[:1].upper() + layout[1:]
    if channels:
        return f"{channels} channels"
    return ""


def stream_type_label(stream: MediaStream) -> str:
    """Short UI label for the kind of track."""
    kind = (stream.kind or "").lower()
    if kind == "video":
        return "Cover art" if stream.attached_picture else "Video"
    if kind == "audio":
        return "Audio"
    if kind == "subtitle":
        return "Subtitle"
    if kind == "data":
        return "Data"
    if kind == "attachment":
        return "Attachment"
    return kind.replace("_", " ").capitalize() or "Stream"


def stream_encoding_label(stream: MediaStream) -> str:
    """User-facing encoding name with the raw FFprobe codec when different."""
    codec_name = (stream.codec_name or "").strip()
    label: Optional[str] = None
    if stream.kind == "video":
        group = stream.codec_group or codec_group_for(MediaKind.VIDEO, codec_name)
        if group:
            label = codec_label(MediaKind.VIDEO, group)
    elif stream.kind == "audio":
        group = stream.codec_group or codec_group_for(MediaKind.AUDIO, codec_name)
        if group:
            label = codec_label(MediaKind.AUDIO, group)
    if label and codec_name and label.casefold() != codec_name.casefold():
        return f"{label} ({codec_name})"
    return label or codec_name or "Unknown encoding"


def stream_detail_text(stream: MediaStream) -> str:
    """One-line technical summary for a track: layout, rate and bitrate."""
    parts: List[str] = []
    if stream.kind == "video":
        if stream.width and stream.height:
            parts.append(f"{stream.width}×{stream.height}")
        fps = format_fps(stream.fps)
        if fps:
            parts.append(fps)
        if stream.pix_fmt:
            parts.append(stream.pix_fmt)
        if stream.profile:
            parts.append(f"{stream.profile} profile")
    elif stream.kind == "audio":
        channels = format_channels(stream)
        if channels:
            parts.append(channels)
        sample_rate = format_sample_rate(stream.sample_rate)
        if sample_rate:
            parts.append(sample_rate)
        if stream.profile:
            parts.append(f"{stream.profile} profile")
    elif stream.kind in ("attachment", "data"):
        if stream.title:
            parts.append(stream.title)

    parts.append(f"Bitrate: {format_bitrate(stream.bit_rate)}")
    if stream.kind in ("video", "audio", "subtitle"):
        if stream.language:
            parts.append(f"Language: {stream.language}")
        if stream.title:
            parts.append(stream.title)
    return "  ·  ".join(parts)


def container_label(info: Optional[MediaInfo], ext: str = "") -> str:
    """Describe the container using the file extension and FFprobe format name."""
    ext_label = ext.upper().strip()
    if info is not None and info.container:
        container = str(info.container).strip()
        if ext_label and container.casefold() != ext_label.casefold():
            return f"{ext_label}  ·  {container}"
        return container or ext_label
    return ext_label or "Not reported"


def detail_streams(info: Optional[MediaInfo]) -> List[MediaStream]:
    """Return every track in *info*, falling back to the primary encodings.

    Older or injected ``MediaInfo`` objects may only fill ``video``/``audio``;
    synthesising streams from them keeps the details window useful everywhere.
    """
    if info is None:
        return []
    if info.streams:
        return list(info.streams)
    streams: List[MediaStream] = []
    position = 0
    if info.video is not None:
        video = info.video
        streams.append(
            MediaStream(
                index=position,
                kind="video",
                codec_name=video.codec_name,
                codec_group=video.codec_group
                or codec_group_for(MediaKind.VIDEO, video.codec_name),
                profile=video.profile,
                pix_fmt=video.pix_fmt,
                width=video.width,
                height=video.height,
                fps=video.fps,
                bit_rate=video.bit_rate,
            )
        )
        position += 1
    if info.audio is not None:
        audio = info.audio
        streams.append(
            MediaStream(
                index=position,
                kind="audio",
                codec_name=audio.codec_name,
                codec_group=audio.codec_group
                or codec_group_for(MediaKind.AUDIO, audio.codec_name),
                profile=audio.profile,
                channels=audio.channels,
                sample_rate=audio.sample_rate,
                bit_rate=audio.bit_rate,
            )
        )
    return streams
