from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from stereofit.codecs import (
    REQUIRED_AUDIO_CODECS,
    REQUIRED_VIDEO_CODECS,
    codec_group_for,
    codec_spec,
    codec_specs_for,
    required_codecs,
)
from stereofit.ffmpeg_backend import FFmpegTools
from stereofit.media import MediaInfo, probe_media_file, parse_frame_rate
from stereofit.models import MediaKind


def test_codec_catalog_maps_ffprobe_names_to_families() -> None:
    assert codec_group_for(MediaKind.VIDEO, "h264") == "h264"
    assert codec_group_for(MediaKind.VIDEO, "HEVC") == "hevc"
    assert codec_group_for(MediaKind.VIDEO, "msmpeg4v3") == "mpeg4"
    assert codec_group_for(MediaKind.VIDEO, "mpeg2video") == "mpeg2"
    assert codec_group_for(MediaKind.VIDEO, "wmv3") == "wmv"
    assert codec_group_for(MediaKind.VIDEO, "vc1") == "wmv"
    assert codec_group_for(MediaKind.VIDEO, "vp9") == "vp9"
    assert codec_group_for(MediaKind.VIDEO, "vp6f") is None
    assert codec_group_for(MediaKind.VIDEO, None) is None

    assert codec_group_for(MediaKind.AUDIO, "aac") == "aac"
    assert codec_group_for(MediaKind.AUDIO, "mp3") == "mp3"
    assert codec_group_for(MediaKind.AUDIO, "pcm_s16le") == "pcm"
    assert codec_group_for(MediaKind.AUDIO, "pcm_s24le") == "pcm"
    assert codec_group_for(MediaKind.AUDIO, "wmav2") == "wma"
    assert codec_group_for(MediaKind.AUDIO, "amr_wb") == "amr"
    assert codec_group_for(MediaKind.AUDIO, "not-a-codec") is None


def test_codec_catalog_specs_and_required_ids() -> None:
    video_ids = [spec.id for spec in codec_specs_for(MediaKind.VIDEO)]
    audio_ids = [spec.id for spec in codec_specs_for(MediaKind.AUDIO)]
    assert video_ids[:2] == ["h264", "hevc"]
    assert "mpeg4" in video_ids and "av1" in video_ids and "wmv" in video_ids
    assert audio_ids[:3] == ["aac", "mp3", "pcm"]
    assert "ac3" in audio_ids and "flac" in audio_ids and "opus" in audio_ids
    assert len(set(video_ids)) == len(video_ids)
    assert len(set(audio_ids)) == len(audio_ids)
    assert codec_spec(MediaKind.VIDEO, "h264").label == "H.264 / AVC"
    assert codec_spec(MediaKind.VIDEO, "h264").short == "H.264"
    assert codec_spec(MediaKind.AUDIO, "ac3").short == "AC-3"
    with pytest.raises(KeyError):
        codec_spec(MediaKind.AUDIO, "h264")
    assert required_codecs(MediaKind.VIDEO) == REQUIRED_VIDEO_CODECS == ("h264",)
    assert required_codecs(MediaKind.AUDIO) == REQUIRED_AUDIO_CODECS == ("aac", "mp3")


@pytest.mark.parametrize(
    "value, expected",
    [
        ("30/1", 30.0),
        ("30000/1001", 29.97002997),
        ("24", 24.0),
        ("0/0", None),
        ("N/A", None),
        ("29.97", 29.97),
        ("", None),
        (None, None),
        ("-30/1", None),
        ("abc/def", None),
    ],
)
def test_parse_frame_rate(value, expected) -> None:
    result = parse_frame_rate(value)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected, rel=1e-5)


def test_probe_without_tool_or_with_missing_file_never_raises(tmp_path: Path) -> None:
    no_tool = probe_media_file(None, tmp_path / "clip.mp4")
    assert not no_tool.readable
    assert no_tool.probe_error and "ffprobe" in no_tool.probe_error

    tools = FFmpegTools.discover()
    if tools.available:
        missing = probe_media_file(tools.ffprobe, tmp_path / "missing.mp4")
        assert not missing.readable
        assert missing.probe_error
    unreadable = tmp_path / "not-media.mp4"
    unreadable.write_bytes(b"not a media file at all")
    fake = probe_media_file(tools.ffprobe or "/nonexistent/ffprobe", unreadable)
    assert not fake.readable
    assert fake.probe_error


def test_media_info_readable_flag() -> None:
    assert MediaInfo().readable
    assert not MediaInfo(probe_error="broken").readable


def test_probe_real_files(
    tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    clip = media_factory.video(
        tmp_path / "clip.mp4", duration=0.6, width=640, height=360, fps=30
    )
    mpeg4_mp4 = media_factory.video(
        tmp_path / "mpeg4.mp4", duration=0.6, vcodec="mpeg4", acodec="aac"
    )
    ac3_mp4 = media_factory.video(
        tmp_path / "ac3.mp4", duration=0.6, vcodec="libx264", acodec="ac3"
    )
    wav = media_factory.audio(tmp_path / "voice.wav", duration=0.6)
    mp3 = media_factory.audio(tmp_path / "tune.mp3", duration=0.6)

    info = probe_media_file(ffmpeg_tools.ffprobe, clip)
    assert info.readable
    assert info.duration == pytest.approx(0.6, abs=0.15)
    assert info.video is not None and info.audio is not None
    assert info.video.codec_name == "h264"
    assert info.video.codec_group == "h264"
    assert info.video.pix_fmt == "yuv420p"
    assert (info.video.width, info.video.height) == (640, 360)
    assert info.video.fps == pytest.approx(30.0)
    assert info.audio.codec_name == "aac"
    assert info.audio.codec_group == "aac"
    assert info.audio.channels in (1, 2)
    assert info.audio.sample_rate in (44100, 48000)
    assert info.audio.bit_rate and info.audio.bit_rate > 0

    # Format-level details and every stream are returned for the details UI.
    assert info.container == "QuickTime / MOV"
    assert info.format_name and "mp4" in info.format_name
    assert info.bit_rate and info.bit_rate > 0
    assert info.size and info.size > 0
    assert [stream.kind for stream in info.streams] == ["video", "audio"]
    assert info.streams[0].index == 0 and info.streams[1].index == 1
    assert info.streams[0].codec_name == "h264"
    assert info.streams[0].width == 640 and info.streams[0].height == 360
    assert info.streams[0].bit_rate == info.video.bit_rate
    assert info.streams[1].codec_name == "aac"
    assert info.streams[1].bit_rate == info.audio.bit_rate

    mpeg4_info = probe_media_file(ffmpeg_tools.ffprobe, mpeg4_mp4)
    assert mpeg4_info.readable and mpeg4_info.video and mpeg4_info.audio
    assert mpeg4_info.video.codec_name == "mpeg4"
    assert mpeg4_info.video.codec_group == "mpeg4"
    assert mpeg4_info.audio.codec_group == "aac"

    ac3_info = probe_media_file(ffmpeg_tools.ffprobe, ac3_mp4)
    assert ac3_info.readable and ac3_info.video and ac3_info.audio
    assert ac3_info.video.codec_group == "h264"
    assert ac3_info.audio.codec_name == "ac3"
    assert ac3_info.audio.codec_group == "ac3"

    wav_info = probe_media_file(ffmpeg_tools.ffprobe, wav)
    assert wav_info.readable and wav_info.video is None and wav_info.audio
    assert wav_info.audio.codec_group == "pcm"
    assert wav_info.audio.sample_rate == 44100

    mp3_info = probe_media_file(ffmpeg_tools.ffprobe, mp3)
    assert mp3_info.readable and mp3_info.video is None and mp3_info.audio
    assert mp3_info.audio.codec_group == "mp3"


def test_probe_ignores_attached_cover_art(
    tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    base_mp3 = media_factory.audio(tmp_path / "base.mp3", duration=0.5)
    cover = tmp_path / "cover.png"
    completed = subprocess.run(
        [
            ffmpeg_tools.ffmpeg or "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:size=64x64:duration=0.1",
            "-frames:v",
            "1",
            str(cover),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    with_art = tmp_path / "with-art.mp3"
    completed = subprocess.run(
        [
            ffmpeg_tools.ffmpeg or "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(base_mp3),
            "-i",
            str(cover),
            "-map",
            "0:a",
            "-map",
            "1:v",
            "-c",
            "copy",
            "-id3v2_version",
            "3",
            "-disposition:v",
            "attached_pic",
            str(with_art),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    info = probe_media_file(ffmpeg_tools.ffprobe, with_art)
    assert info.readable
    assert info.video is None  # cover art is not a real video track
    assert info.audio is not None and info.audio.codec_group == "mp3"


def test_probe_lists_all_streams_inside_a_container(
    tmp_path: Path, ffmpeg_tools: FFmpegTools
) -> None:
    subs = tmp_path / "subs.srt"
    subs.write_text("1\n00:00:00,000 --> 00:00:00,500\nHello\n", encoding="utf-8")
    multi = tmp_path / "multi.mkv"
    completed = subprocess.run(
        [
            ffmpeg_tools.ffmpeg or "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=30:duration=0.6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=0.6",
            "-i",
            str(subs),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-map",
            "3:s",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-c:s",
            "srt",
            "-metadata:s:a:0",
            "language=eng",
            "-metadata:s:a:1",
            "language=fra",
            "-metadata:s:s:0",
            "language=eng",
            "-shortest",
            str(multi),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr

    info = probe_media_file(ffmpeg_tools.ffprobe, multi)
    assert info.readable
    assert info.container == "Matroska / WebM"
    assert info.format_name and "matroska" in info.format_name
    assert info.bit_rate and info.bit_rate > 0
    assert info.size and info.size > 0
    assert [stream.kind for stream in info.streams] == [
        "video",
        "audio",
        "audio",
        "subtitle",
    ]
    assert [stream.codec_name for stream in info.streams] == [
        "h264",
        "aac",
        "aac",
        "subrip",
    ]
    assert [stream.language for stream in info.streams[1:]] == ["eng", "fra", "eng"]
    # The primary encodings still come from the first real video/audio tracks.
    assert info.video is not None and info.video.codec_group == "h264"
    assert info.audio is not None and info.audio.codec_group == "aac"
