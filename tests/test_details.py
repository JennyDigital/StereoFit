from __future__ import annotations

from stereofit.details import (
    container_label,
    detail_streams,
    format_bitrate,
    format_channels,
    format_duration,
    format_fps,
    format_sample_rate,
    format_size,
    stream_detail_text,
    stream_encoding_label,
    stream_type_label,
)
from stereofit.media import AudioEncoding, MediaInfo, MediaStream, VideoEncoding


def test_bitrate_duration_size_and_rate_formatters() -> None:
    assert format_bitrate(None) == "Not reported"
    assert format_bitrate(0) == "Not reported"
    assert format_bitrate(450) == "450 bps"
    assert format_bitrate(128_000) == "128 kbps"
    assert format_bitrate(1_500_000) == "1.5 Mbps"
    assert format_bitrate(2_000_000) == "2 Mbps"
    assert format_bitrate(6_250_000) == "6.25 Mbps"

    assert format_duration(None) == "Not reported"
    assert format_duration(0) == "Not reported"
    assert format_duration(0.6) == "0:01"
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"

    assert format_size(None) == "Not reported"
    assert format_size(512) == "512 B"
    assert format_size(1536) == "1.5 KB"
    assert format_size(1024 ** 2 * 2) == "2 MB"
    assert format_size(1024 ** 3 * 3 // 2) == "1.5 GB"

    assert format_sample_rate(None) == ""
    assert format_sample_rate(48_000) == "48 kHz"
    assert format_sample_rate(44_100) == "44.1 kHz"
    assert format_fps(None) == ""
    assert format_fps(29.97002997) == "29.97 fps"
    assert format_fps(30.0) == "30 fps"


def test_stream_labels_and_details_for_video_and_audio() -> None:
    video = MediaStream(
        index=0,
        kind="video",
        codec_name="h264",
        codec_group="h264",
        profile="High",
        pix_fmt="yuv420p",
        width=1920,
        height=1080,
        fps=30.0,
        bit_rate=4_500_000,
    )
    assert stream_type_label(video) == "Video"
    assert stream_encoding_label(video) == "H.264 / AVC (h264)"
    detail = stream_detail_text(video)
    assert "1920×1080" in detail
    assert "30 fps" in detail
    assert "yuv420p" in detail
    assert "Bitrate: 4.5 Mbps" in detail

    audio = MediaStream(
        index=1,
        kind="audio",
        codec_name="pcm_s16le",
        codec_group="pcm",
        channels=2,
        sample_rate=48_000,
        bit_rate=1_536_000,
        language="eng",
        title="Commentary",
    )
    assert stream_type_label(audio) == "Audio"
    assert stream_encoding_label(audio) == "PCM / WAV (pcm_s16le)"
    assert format_channels(audio) == "Stereo"
    detail = stream_detail_text(audio)
    assert "Stereo" in detail and "48 kHz" in detail
    assert "Bitrate: 1.54 Mbps" in detail
    assert "Language: eng" in detail and "Commentary" in detail

    unknown_audio = MediaStream(index=2, kind="audio", codec_name="aac", bit_rate=None)
    assert "Bitrate: Not reported" in stream_detail_text(unknown_audio)

    cover = MediaStream(
        index=3,
        kind="video",
        codec_name="mjpeg",
        attached_picture=True,
    )
    assert stream_type_label(cover) == "Cover art"

    subtitle = MediaStream(
        index=4,
        kind="subtitle",
        codec_name="subrip",
        language="fra",
    )
    assert stream_type_label(subtitle) == "Subtitle"
    assert stream_encoding_label(subtitle) == "subrip"
    assert "Language: fra" in stream_detail_text(subtitle)


def test_container_label_and_fallback_streams() -> None:
    info = MediaInfo(
        video=VideoEncoding(
            codec_name="hevc",
            codec_group="hevc",
            width=1280,
            height=720,
            bit_rate=2_000_000,
        ),
        audio=AudioEncoding(
            codec_name="ac3",
            codec_group="ac3",
            channels=6,
            sample_rate=48_000,
            bit_rate=384_000,
        ),
        container="Matroska / WebM",
    )
    assert container_label(info, "mkv") == "MKV  ·  Matroska / WebM"
    assert container_label(info, "") == "Matroska / WebM"
    assert container_label(None, "mp4") == "MP4"
    assert container_label(None, "") == "Not reported"

    streams = detail_streams(info)
    assert [stream.kind for stream in streams] == ["video", "audio"]
    assert streams[0].codec_group == "hevc" and streams[0].width == 1280
    assert streams[1].codec_group == "ac3" and streams[1].channels == 6
    assert detail_streams(None) == []

    with_streams = MediaInfo(
        streams=(
            MediaStream(index=0, kind="audio", codec_name="mp3"),
            MediaStream(index=1, kind="audio", codec_name="mp3"),
        )
    )
    assert len(detail_streams(with_streams)) == 2
