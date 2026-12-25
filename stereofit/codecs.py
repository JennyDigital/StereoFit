"""Encoding families and their FFprobe codec names.

Extensions describe containers (MP4, MKV, ...); these specs describe the audio
or video encoding *inside* a container.  Several raw FFprobe codec names can
belong to one user-facing family (for example all PCM sample formats, or WMA
versions).  Unlisted codecs are treated as unknown and therefore incompatible.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

from .models import MediaKind


@dataclass(frozen=True)
class CodecSpec:
    """One user-facing encoding family."""

    id: str
    label: str
    short: str
    ffprobe_names: Tuple[str, ...]


VIDEO_CODEC_SPECS: Tuple[CodecSpec, ...] = (
    CodecSpec("h264", "H.264 / AVC", "H.264", ("h264",)),
    CodecSpec("hevc", "H.265 / HEVC", "HEVC", ("hevc",)),
    CodecSpec(
        "mpeg4",
        "MPEG-4 / DivX",
        "MPEG-4",
        ("mpeg4", "msmpeg4v1", "msmpeg4v2", "msmpeg4v3"),
    ),
    CodecSpec("mpeg2", "MPEG-1 / 2", "MPEG-1/2", ("mpeg1video", "mpeg2video")),
    CodecSpec("h263", "H.263", "H.263", ("h263", "h263p")),
    CodecSpec("vp8", "VP8", "VP8", ("vp8",)),
    CodecSpec("vp9", "VP9", "VP9", ("vp9",)),
    CodecSpec("av1", "AV1", "AV1", ("av1",)),
    CodecSpec(
        "wmv",
        "WMV / VC-1",
        "WMV",
        ("wmv1", "wmv2", "wmv3", "wmv3image", "vc1", "vc1image"),
    ),
    CodecSpec("mjpeg", "Motion JPEG", "MJPEG", ("mjpeg",)),
    CodecSpec("prores", "ProRes", "ProRes", ("prores",)),
    CodecSpec("theora", "Theora", "Theora", ("theora",)),
    CodecSpec("flv1", "Sorenson Spark", "FLV1", ("flv1",)),
)

AUDIO_CODEC_SPECS: Tuple[CodecSpec, ...] = (
    CodecSpec("aac", "AAC", "AAC", ("aac",)),
    CodecSpec("mp3", "MP3", "MP3", ("mp3",)),
    CodecSpec(
        "pcm",
        "PCM / WAV",
        "PCM",
        (
            "pcm_s16le",
            "pcm_s16be",
            "pcm_u8",
            "pcm_s24le",
            "pcm_s24be",
            "pcm_s32le",
            "pcm_s32be",
            "pcm_f32le",
            "pcm_f32be",
            "pcm_f64le",
            "pcm_f64be",
            "pcm_alaw",
            "pcm_mulaw",
            "pcm_bluray",
            "pcm_dvd",
        ),
    ),
    CodecSpec("ac3", "AC-3", "AC-3", ("ac3",)),
    CodecSpec("eac3", "E-AC-3", "E-AC-3", ("eac3",)),
    CodecSpec("flac", "FLAC", "FLAC", ("flac",)),
    CodecSpec("vorbis", "Vorbis", "Vorbis", ("vorbis",)),
    CodecSpec("opus", "Opus", "Opus", ("opus",)),
    CodecSpec(
        "wma",
        "WMA",
        "WMA",
        ("wmav1", "wmav2", "wmapro", "wmalossless"),
    ),
    CodecSpec("alac", "ALAC", "ALAC", ("alac",)),
    CodecSpec("dts", "DTS", "DTS", ("dts",)),
    CodecSpec("amr", "AMR", "AMR", ("amr_nb", "amr_wb")),
    CodecSpec("mp2", "MP2", "MP2", ("mp2",)),
)

# Output profiles in ffmpeg_backend.py encode the matching streams for each
# output container (H.264 + AAC by default for video, MP3 by default for
# audio).  These encoding ticks are therefore locked on in the interface and
# always count as compatible.
REQUIRED_VIDEO_CODECS: Tuple[str, ...] = ("h264",)
REQUIRED_AUDIO_CODECS: Tuple[str, ...] = ("aac", "mp3")

VIDEO_CODEC_SPECS_BY_ID: Dict[str, CodecSpec] = {spec.id: spec for spec in VIDEO_CODEC_SPECS}
AUDIO_CODEC_SPECS_BY_ID: Dict[str, CodecSpec] = {spec.id: spec for spec in AUDIO_CODEC_SPECS}

_SPECS_BY_KIND = {
    MediaKind.VIDEO: (VIDEO_CODEC_SPECS, VIDEO_CODEC_SPECS_BY_ID),
    MediaKind.AUDIO: (AUDIO_CODEC_SPECS, AUDIO_CODEC_SPECS_BY_ID),
}


def _build_name_map(specs: Iterable[CodecSpec]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for spec in specs:
        for name in spec.ffprobe_names:
            mapping[name.lower()] = spec.id
    return mapping


_GROUP_BY_FFPROBE_NAME = {
    MediaKind.VIDEO: _build_name_map(VIDEO_CODEC_SPECS),
    MediaKind.AUDIO: _build_name_map(AUDIO_CODEC_SPECS),
}


def codec_specs_for(kind: MediaKind) -> Tuple[CodecSpec, ...]:
    return _SPECS_BY_KIND[kind][0]


def known_codec_ids(kind: MediaKind) -> Tuple[str, ...]:
    return tuple(spec.id for spec in codec_specs_for(kind))


def codec_spec(kind: MediaKind, codec_id: str) -> CodecSpec:
    """Return the spec for a codec id, raising ``KeyError`` when unknown."""
    return _SPECS_BY_KIND[kind][1][codec_id]


def codec_label(kind: MediaKind, codec_id: str) -> str:
    specs = _SPECS_BY_KIND[kind][1]
    spec = specs.get(codec_id)
    return spec.label if spec is not None else codec_id.upper()


def codec_short(kind: MediaKind, codec_id: str) -> str:
    specs = _SPECS_BY_KIND[kind][1]
    spec = specs.get(codec_id)
    return spec.short if spec is not None else codec_id.upper()


def codec_group_for(kind: MediaKind, ffprobe_name: Optional[str]) -> Optional[str]:
    """Map a raw FFprobe ``codec_name`` to a user-facing encoding family."""
    if not ffprobe_name:
        return None
    return _GROUP_BY_FFPROBE_NAME[kind].get(ffprobe_name.strip().lower())


def required_codecs(kind: MediaKind) -> Tuple[str, ...]:
    return REQUIRED_VIDEO_CODECS if kind is MediaKind.VIDEO else REQUIRED_AUDIO_CODECS
