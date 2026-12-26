from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from stereofit.compatibility import CompatibilityRules
from stereofit.ffmpeg_backend import (
    CancelledError,
    ConversionEngine,
    ConversionSetupError,
    FFmpegTools,
    VIDEO_FILTER,
    _short_error,
    build_audio_command,
    build_video_command,
    copy_file,
    probe_duration,
)
from stereofit.media import probe_media_file
from stereofit.models import Action, Job, JobStatus, MediaKind, RunSummary
from stereofit.planner import plan_jobs
from stereofit.scanner import collect_inputs


def probe_json(ffprobe: str, path: Path) -> Dict[str, Any]:
    completed = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(completed.stdout)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def visible_files(directory: Path) -> List[str]:
    return sorted(p.name for p in directory.iterdir() if not p.name.startswith("."))


def hidden_files(directory: Path) -> List[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.startswith("."))


def plan_for(
    rules: CompatibilityRules,
    inputs: List[Path],
    out: Path,
    ffprobe: str,
    *,
    audio_only: bool = False,
):
    """Scan, probe every input with real FFprobe, then build the plan."""
    scanned = collect_inputs(inputs, rules, output_dir=out)
    for item in scanned.inputs:
        info = probe_media_file(ffprobe, item.path)
        item.info = info if info.readable else None
        item.analyzed = True
    return plan_jobs(
        scanned.inputs,
        rules,
        rules.default_video_compatible,
        rules.default_audio_compatible,
        audio_only,
        out,
    )


def fake_copy_job(source: Path, destination: Path, *, in_place: bool = False) -> Job:
    return Job(
        id=1,
        input_path=source,
        output_path=destination,
        action=Action.COPY,
        media_kind=MediaKind.VIDEO,
        input_ext=source.suffix.lstrip("."),
        output_ext=source.suffix.lstrip("."),
        in_place=in_place,
    )


def fake_convert_job(source: Path, destination: Path) -> Job:
    return Job(
        id=1,
        input_path=source,
        output_path=destination,
        action=Action.CONVERT_VIDEO,
        media_kind=MediaKind.VIDEO,
        input_ext=source.suffix.lstrip("."),
        output_ext="mp4",
        media_duration=1.0,
    )


# --------------------------------------------------------------------- units
def test_tools_properties_and_labels() -> None:
    ready = FFmpegTools(ffmpeg="/usr/bin/ffmpeg", ffprobe="/usr/bin/ffprobe", version="7.1")
    assert ready.available is True
    assert ready.label == "FFmpeg 7.1"
    assert FFmpegTools(ffmpeg="f", ffprobe="p").label == "FFmpeg ready"

    missing = FFmpegTools(error="FFmpeg was not found")
    assert missing.available is False
    assert missing.label == "FFmpeg not found"


def test_discover_reports_missing_binaries(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "")
    tools = FFmpegTools.discover()
    assert tools.available is False
    assert "FFmpeg was not found on PATH" in (tools.error or "")


def test_engine_requires_available_tools_and_handles_empty_batch() -> None:
    missing = ConversionEngine(FFmpegTools(error="FFmpeg is missing"))
    with pytest.raises(ConversionSetupError, match="FFmpeg is missing"):
        missing.run([])

    ready = ConversionEngine(FFmpegTools(ffmpeg="ffmpeg", ffprobe="ffprobe", version="test"))
    summary = ready.run([])
    assert summary.total == 0
    assert summary.converted == summary.copied == summary.failed == 0
    assert summary.cancelled is False
    assert summary.elapsed >= 0


def test_short_error_keeps_the_end_of_long_ffmpeg_output(tmp_path: Path) -> None:
    text = " ".join(["warning: decoder complained about this video"] * 20)
    text += "\nAssertion pkt failed at src/fftools/ffmpeg_dec.c:710"
    message = _short_error(text, tmp_path / "clip.part.mp4", tmp_path / "clip.mp4")
    assert len(message) <= 320
    assert message.endswith("Assertion pkt failed at src/fftools/ffmpeg_dec.c:710")


def test_video_command_is_conservative_and_safe() -> None:
    tools = FFmpegTools(ffmpeg="/opt/ffmpeg", ffprobe="/opt/ffprobe", version="test")
    cmd = build_video_command(tools, Path("/in/clip.mkv"), Path("/out/clip.part.mp4"))
    joined = " ".join(cmd)

    assert cmd[0] == "/opt/ffmpeg"
    assert cmd[-1] == "/out/clip.part.mp4"
    assert "-y" in cmd and "-nostdin" in cmd
    assert "-progress" in cmd and "pipe:1" in cmd
    assert "0:v:0?" in cmd and "0:a:0?" in cmd
    assert "-sn" in cmd and "-dn" in cmd
    assert "libx264" in cmd and "baseline" in cmd and "yuv420p" in cmd
    assert "aac" in cmd and "48000" in cmd and "+faststart" in cmd
    assert VIDEO_FILTER in cmd
    assert "min(1920,iw)" in VIDEO_FILTER and "min(1080,ih)" in VIDEO_FILTER
    assert "fps=30" in VIDEO_FILTER
    assert "libmp3lame" not in joined
    assert cmd.index("-i") < cmd.index("/in/clip.mkv")


def test_video_command_uses_selected_max_resolution() -> None:
    tools = FFmpegTools(ffmpeg="/opt/ffmpeg", ffprobe="/opt/ffprobe", version="test")
    hd = build_video_command(tools, Path("/in/clip.mkv"), Path("/out/clip.part.mp4"))
    assert VIDEO_FILTER in hd
    sd = build_video_command(
        tools,
        Path("/in/clip.mkv"),
        Path("/out/clip.part.mp4"),
        max_resolution="480p",
    )
    joined = " ".join(sd)
    assert "min(854,iw)" in joined and "min(480,ih)" in joined
    assert "min(1920,iw)" not in joined
    assert "fps=30" in joined

    unlimited = build_video_command(
        tools,
        Path("/in/clip.mkv"),
        Path("/out/clip.part.mp4"),
        max_resolution="none",
    )
    unlimited_joined = " ".join(unlimited)
    assert "-vf" in unlimited and "fps=30" in unlimited_joined
    assert "scale=" not in unlimited_joined


def test_audio_command_strips_video() -> None:
    tools = FFmpegTools(ffmpeg="/opt/ffmpeg", ffprobe="/opt/ffprobe", version="test")
    cmd = build_audio_command(tools, Path("/in/clip.mkv"), Path("/out/clip.part.mp3"))
    assert cmd[0] == "/opt/ffmpeg"
    assert cmd[-1] == "/out/clip.part.mp3"
    assert "0:a:0?" in cmd
    assert "-vn" in cmd
    assert "0:v:0?" not in cmd
    assert "libmp3lame" in cmd and "192k" in cmd and "44100" in cmd
    assert "libx264" not in cmd
    assert "-progress" in cmd and "pipe:1" in cmd


def test_copy_file_reports_progress_and_is_atomic(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(os.urandom(3 * 1024 * 1024 + 123))
    destination = tmp_path / "out" / "target.bin"
    progress: List[float] = []

    copy_file(source, destination, on_progress=progress.append)

    assert destination.read_bytes() == source.read_bytes()
    assert progress and progress[-1] == 1.0
    assert progress == sorted(progress)
    assert hidden_files(destination.parent) == []


def test_copy_file_cancel_removes_partial_file(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(os.urandom(1024 * 1024))
    destination = tmp_path / "target.bin"
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(CancelledError):
        copy_file(source, destination, cancel_event=cancel)
    assert not destination.exists()
    assert hidden_files(tmp_path) == []


def test_engine_rejects_jobs_that_are_still_being_analyzed(rules) -> None:
    job = Job(
        id=1,
        input_path=Path("/in/clip.mp4"),
        output_path=Path("/out/clip.mp4"),
        action=Action.ANALYZE,
        media_kind=MediaKind.VIDEO,
        input_ext="mp4",
        output_ext="mp4",
    )
    engine = ConversionEngine(FFmpegTools(ffmpeg="ffmpeg", ffprobe="ffprobe", version="test"))
    with pytest.raises(ConversionSetupError, match="still being analyzed"):
        engine.run([job])


def test_engine_with_fake_tools_fails_missing_input_without_spawning(tmp_path: Path) -> None:
    source = tmp_path / "gone.mkv"
    source.write_bytes(b"not really there")
    out = tmp_path / "out"
    job = fake_convert_job(source, out / "gone.mp4")
    source.unlink()
    engine = ConversionEngine(FFmpegTools(ffmpeg="ffmpeg", ffprobe="ffprobe", version="test"))
    events = []
    summary = engine.run([job], on_job=lambda *event: events.append(event))
    assert summary.failed == 1 and summary.converted == 0
    assert summary.failures[0][0] == "gone.mkv"
    assert "no longer exists" in summary.failures[0][1]
    assert events[-1][1] is JobStatus.FAILED
    assert not out.exists() or visible_files(out) == []


def test_engine_in_place_copy_needs_no_tools_or_copy(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    clip = out / "clip.mp4"
    clip.write_bytes(b"already here")
    before = clip.stat().st_mtime_ns
    job = fake_copy_job(clip, clip, in_place=True)
    engine = ConversionEngine(FFmpegTools(ffmpeg="ffmpeg", ffprobe="ffprobe", version="test"))
    events = []
    summary = engine.run([job], on_job=lambda *event: events.append(event))
    assert summary.already_present == 1
    assert summary.copied == 0 and summary.converted == 0 and summary.failed == 0
    assert clip.read_bytes() == b"already here"
    assert clip.stat().st_mtime_ns == before
    assert events[0][1] is JobStatus.RUNNING
    assert events[-1][1] is JobStatus.DONE
    assert "Already" in events[-1][3]


def test_copy_progress_events_are_throttled(tmp_path: Path) -> None:
    source = tmp_path / "big.mp4"
    source.write_bytes(b"\0" * (24 * 1024 * 1024))
    out = tmp_path / "out"
    job = fake_copy_job(source, out / "big.mp4")
    engine = ConversionEngine(FFmpegTools(ffmpeg="ffmpeg", ffprobe="ffprobe", version="test"))
    events = []
    summary = engine.run([job], on_job=lambda *event: events.append(event))
    assert summary.copied == 1 and summary.failed == 0
    assert (out / "big.mp4").read_bytes() == source.read_bytes()
    # Without throttling a 24 MiB copy emitted one event per MiB (24+ events).
    assert len(events) <= 6, events
    assert events[0][1] is JobStatus.RUNNING
    assert events[-1][1] is JobStatus.DONE and events[-1][2] == 1.0


# --------------------------------------------------------------- integration
def test_engine_converts_only_incompatible_formats(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    clip = media_factory.video(src / "Trip" / "clip.mp4", duration=0.8)
    # Spaces and non-ASCII names must survive scanning, copying and FFmpeg.
    movie = media_factory.video(src / "Trip" / "vidéo été.mkv", duration=0.8)
    # These two are MP4s (ticked container) with unticked encodings inside:
    # MPEG-4 Part 2 video, and AC-3 audio respectively.  Both must be converted.
    mpeg4_film = media_factory.video(
        src / "Trip" / "mpeg4film.mp4",
        duration=0.8,
        vcodec="mpeg4",
        acodec="aac",
        sample_rate=48000,
        channels=2,
    )
    ac3_film = media_factory.video(
        src / "Trip" / "ac3film.mp4",
        duration=0.8,
        vcodec="libx264",
        acodec="ac3",
        sample_rate=48000,
        channels=2,
    )
    song = media_factory.audio(src / "Music" / "song.flac")
    tune = media_factory.audio(src / "Music" / "tune.mp3")
    voice = media_factory.audio(src / "Music" / "voice.wav")
    out = tmp_path / "out"
    ffprobe = ffmpeg_tools.ffprobe or "ffprobe"

    # Sanity-check the fixtures: FFprobe really sees the differing encodings.
    assert probe_media_file(ffprobe, clip).video.codec_group == "h264"
    assert probe_media_file(ffprobe, mpeg4_film).video.codec_group == "mpeg4"
    assert probe_media_file(ffprobe, mpeg4_film).audio.codec_group == "aac"
    assert probe_media_file(ffprobe, ac3_film).video.codec_group == "h264"
    assert probe_media_file(ffprobe, ac3_film).audio.codec_group == "ac3"

    ordered_inputs = [clip, movie, mpeg4_film, ac3_film, song, tune, voice]
    jobs = plan_for(rules, ordered_inputs, out, ffprobe)
    assert [(job.output_name, job.action, job.reason) for job in jobs] == [
        ("clip.mp4", Action.COPY, ""),
        ("vidéo été.mp4", Action.CONVERT_VIDEO, "MKV unticked"),
        ("mpeg4film.mp4", Action.CONVERT_VIDEO, "MPEG-4 unticked"),
        ("ac3film.mp4", Action.CONVERT_VIDEO, "AC-3 unticked"),
        ("song.mp3", Action.CONVERT_AUDIO, "FLAC unticked"),
        ("tune.mp3", Action.COPY, ""),
        ("voice.wav", Action.COPY, ""),
    ]
    assert all(job.media_duration == pytest.approx(0.8, abs=0.2) for job in jobs if job.input_ext != "wav")

    events: List[Tuple] = []
    engine = ConversionEngine(ffmpeg_tools)
    summary = engine.run(jobs, on_job=lambda *event: events.append(event))

    assert summary.total == 7
    assert summary.converted == 4
    assert summary.copied == 3
    assert summary.failed == 0
    assert summary.cancelled is False
    assert summary.completed == 7
    assert summary.failures == []
    assert summary.elapsed >= 0
    assert visible_files(out) == [
        "ac3film.mp4",
        "clip.mp4",
        "mpeg4film.mp4",
        "song.mp3",
        "tune.mp3",
        "vidéo été.mp4",
        "voice.wav",
    ]
    assert hidden_files(out) == []

    # Compatible files are byte-for-byte copies, never re-encoded.
    assert sha256(out / "clip.mp4") == sha256(clip)
    assert sha256(out / "tune.mp3") == sha256(tune)
    assert sha256(out / "voice.wav") == sha256(voice)
    # Sources are never modified.
    assert sha256(clip) == sha256(src / "Trip" / "clip.mp4")
    assert probe_media_file(ffprobe, mpeg4_film).video.codec_group == "mpeg4"
    assert probe_media_file(ffprobe, out / "mpeg4film.mp4").video.codec_group == "h264"
    assert probe_media_file(ffprobe, out / "ac3film.mp4").audio.codec_group == "aac"
    assert probe_media_file(ffprobe, out / "clip.mp4").video.codec_group == "h264"

    converted_video = out / "vidéo été.mp4"
    assert probe_duration(ffmpeg_tools.ffprobe, converted_video) == pytest.approx(0.8, abs=0.2)

    # Converted video: MP4 container, H.264 Baseline 4:2:0, AAC-LC 48 kHz stereo.
    video_info = probe_json(ffprobe, converted_video)
    streams = {stream["codec_type"]: stream for stream in video_info["streams"]}
    assert "mp4" in video_info["format"]["format_name"]
    assert streams["video"]["codec_name"] == "h264"
    assert "Baseline" in streams["video"]["profile"]
    assert streams["video"]["pix_fmt"] == "yuv420p"
    assert (streams["video"]["width"], streams["video"]["height"]) == (640, 360)
    assert streams["audio"]["codec_name"] == "aac"
    assert streams["audio"]["profile"] == "LC"
    assert streams["audio"]["sample_rate"] == "48000"
    assert streams["audio"]["channels"] == 2
    assert len(video_info["streams"]) == 2  # subtitles/data streams are not copied

    # Converted audio: MP3 only, no video track.
    audio_info = probe_json(ffprobe, out / "song.mp3")
    assert len(audio_info["streams"]) == 1
    audio_stream = audio_info["streams"][0]
    assert audio_stream["codec_type"] == "audio"
    assert audio_stream["codec_name"] == "mp3"
    assert audio_stream["sample_rate"] == "44100"
    assert audio_stream["channels"] == 2

    # Events: each job starts, progresses within range and finishes Done.
    by_job: dict = {}
    for job_id, status, progress, _message in events:
        by_job.setdefault(job_id, []).append((status, progress))
    assert set(by_job) == {1, 2, 3, 4, 5, 6, 7}
    for states in by_job.values():
        assert states[0][0] is JobStatus.RUNNING
        assert states[-1][0] is JobStatus.DONE
        assert states[-1][1] == 1.0
        assert all(0.0 <= fraction <= 1.0 for _status, fraction in states)


def test_engine_audio_only_strips_video_even_for_ticked_mp4(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    clip = media_factory.video(src / "clip.mp4", duration=0.6)
    tune = media_factory.audio(src / "tune.mp3")
    out = tmp_path / "audio_out"

    jobs = plan_for(
        rules, [clip, tune], out, ffmpeg_tools.ffprobe or "ffprobe", audio_only=True
    )
    assert [(job.output_name, job.action) for job in jobs] == [
        ("clip.mp3", Action.CONVERT_AUDIO),
        ("tune.mp3", Action.COPY),
    ]
    events = []
    summary = ConversionEngine(ffmpeg_tools).run(jobs, on_job=lambda *event: events.append(event))

    assert summary.converted == 1 and summary.copied == 1 and summary.failed == 0
    assert visible_files(out) == ["clip.mp3", "tune.mp3"]
    assert not (out / "clip.mp4").exists()
    assert sha256(out / "tune.mp3") == sha256(tune)

    info = probe_json(ffmpeg_tools.ffprobe or "ffprobe", out / "clip.mp3")
    assert [stream["codec_type"] for stream in info["streams"]] == ["audio"]
    assert info["streams"][0]["codec_name"] == "mp3"

    done = [event for event in events if event[1] is JobStatus.DONE]
    messages = {event[0]: event[3] for event in done}
    assert messages[1] == "Audio extracted to MP3"
    assert messages[2] == "Copied unchanged"


def test_engine_caps_resolution_and_frame_rate(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    landscape = media_factory.video(
        src / "wide.mkv", duration=0.4, width=2560, height=1440, fps=60, with_audio=False
    )
    portrait = media_factory.video(
        src / "tall.mkv", duration=0.4, width=1080, height=1920, fps=24, with_audio=False
    )
    out = tmp_path / "out"
    jobs = plan_for(rules, [landscape, portrait], out, ffmpeg_tools.ffprobe or "ffprobe")
    summary = ConversionEngine(ffmpeg_tools).run(jobs)
    assert summary.converted == 2 and summary.failed == 0

    ffprobe = ffmpeg_tools.ffprobe or "ffprobe"
    wide = probe_json(ffprobe, out / "wide.mp4")
    wide_video = [s for s in wide["streams"] if s["codec_type"] == "video"][0]
    assert (wide_video["width"], wide_video["height"]) == (1920, 1080)
    assert wide_video["avg_frame_rate"] == "30/1"
    assert [s["codec_type"] for s in wide["streams"]] == ["video"]  # no audio invented

    tall = probe_json(ffprobe, out / "tall.mp4")
    tall_video = [s for s in tall["streams"] if s["codec_type"] == "video"][0]
    assert (tall_video["width"], tall_video["height"]) == (608, 1080)
    assert tall_video["avg_frame_rate"] == "30/1"
    assert tall_video["width"] % 2 == 0 and tall_video["height"] % 2 == 0


def test_engine_scales_to_selected_max_resolution(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    clip = media_factory.video(
        src / "clip.mp4", duration=0.4, width=1280, height=720, fps=30
    )
    out = tmp_path / "out"
    scanned = collect_inputs([clip], rules, output_dir=out)
    for item in scanned.inputs:
        info = probe_media_file(ffmpeg_tools.ffprobe or "ffprobe", item.path)
        item.info = info if info.readable else None
        item.analyzed = True
    jobs = plan_jobs(
        scanned.inputs,
        rules,
        rules.default_video_compatible,
        rules.default_audio_compatible,
        False,
        out,
        compatible_video_codecs=rules.default_video_codecs_compatible,
        compatible_audio_codecs=rules.default_audio_codecs_compatible,
        max_resolution="480p",
    )
    assert jobs[0].action is Action.CONVERT_VIDEO
    assert jobs[0].reason == "over 854x480"
    summary = ConversionEngine(ffmpeg_tools).run(jobs)
    assert summary.converted == 1 and summary.failed == 0
    info = probe_json(ffmpeg_tools.ffprobe or "ffprobe", out / "clip.mp4")
    video = [stream for stream in info["streams"] if stream["codec_type"] == "video"][0]
    assert video["height"] == 480
    assert video["width"] <= 854 and video["width"] % 2 == 0


def test_engine_failure_does_not_stop_batch_and_keeps_previous_output(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    bad = src / "bad.mkv"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"this is definitely not a matroska video")
    good = media_factory.video(src / "good.avi", duration=0.5)
    out = tmp_path / "out"
    out.mkdir()
    (out / "bad.mp4").write_bytes(b"previous good output")

    jobs = plan_for(rules, [bad, good], out, ffmpeg_tools.ffprobe or "ffprobe")
    events: List[Tuple] = []
    summary = ConversionEngine(ffmpeg_tools).run(jobs, on_job=lambda *event: events.append(event))

    assert summary.total == 2
    assert summary.failed == 1
    assert summary.converted == 1
    assert summary.failures and summary.failures[0][0] == "bad.mkv"
    assert summary.failures[0][1]
    assert (out / "bad.mp4").read_bytes() == b"previous good output"
    assert hidden_files(out) == []
    good_info = probe_json(ffmpeg_tools.ffprobe or "ffprobe", out / "good.mp4")
    assert any(s["codec_type"] == "video" and s["codec_name"] == "h264" for s in good_info["streams"])

    statuses = [(event[0], event[1]) for event in events]
    assert (1, JobStatus.FAILED) in statuses
    assert (2, JobStatus.DONE) in statuses


def test_engine_cancellation_terminates_ffmpeg_and_cleans_up(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    long_video = media_factory.video(
        src / "long.mkv", duration=6.0, width=1280, height=720, fps=30, preset="ultrafast"
    )
    out = tmp_path / "out"
    jobs = plan_for(rules, [long_video], out, ffmpeg_tools.ffprobe or "ffprobe")

    started = threading.Event()
    engine = ConversionEngine(ffmpeg_tools)

    def on_job(job_id, status, progress, message):
        if status is JobStatus.RUNNING and not started.is_set():
            started.set()

    result: List[RunSummary] = []

    def worker():
        result.append(engine.run(jobs, on_job=on_job))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert started.wait(timeout=10), "conversion never started"
    time.sleep(0.15)
    engine.cancel()
    thread.join(timeout=20)

    assert not thread.is_alive()
    summary = result[0]
    assert summary.cancelled is True
    assert summary.total == 1
    assert summary.converted == 0
    assert summary.failed == 0
    assert not (out / "long.mp4").exists()
    assert out.exists()
    assert visible_files(out) == []
    assert hidden_files(out) == []


def test_wav_and_custom_container_commands_use_matching_profiles() -> None:
    tools = FFmpegTools(ffmpeg="/opt/ffmpeg", ffprobe="/opt/ffprobe", version="test")
    wav = build_audio_command(tools, Path("/in/clip.mkv"), Path("/out/clip.part.wav"))
    assert "pcm_s16le" in wav and "libmp3lame" not in wav
    assert "0:a:0?" in wav and "-vn" in wav
    assert "-id3v2_version" not in wav
    assert wav[-1] == "/out/clip.part.wav"

    mkv = build_video_command(tools, Path("/in/clip.avi"), Path("/out/clip.part.mkv"))
    assert "libx264" in mkv and "aac" in mkv
    assert "-movflags" not in mkv
    assert mkv[-1] == "/out/clip.part.mkv"

    mp4 = build_video_command(tools, Path("/in/clip.avi"), Path("/out/clip.part.mp4"))
    assert "-movflags" in mp4 and "+faststart" in mp4


def test_engine_converts_audio_to_selected_wav_target(
    tmp_path: Path, rules: CompatibilityRules, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "in"
    song = media_factory.audio(src / "song.flac", duration=0.5)
    out = tmp_path / "out"
    scanned = collect_inputs([song], rules, output_dir=out)
    for item in scanned.inputs:
        info = probe_media_file(ffmpeg_tools.ffprobe or "ffprobe", item.path)
        item.info = info if info.readable else None
        item.analyzed = True
    jobs = plan_jobs(
        scanned.inputs,
        rules,
        rules.default_video_compatible,
        rules.default_audio_compatible,
        False,
        out,
        compatible_video_codecs=rules.default_video_codecs_compatible,
        compatible_audio_codecs=rules.default_audio_codecs_compatible,
        target_audio="wav",
    )
    assert [job.output_name for job in jobs] == ["song.wav"]
    summary = ConversionEngine(ffmpeg_tools).run(jobs)
    assert summary.converted == 1 and summary.failed == 0
    info = probe_json(ffmpeg_tools.ffprobe or "ffprobe", out / "song.wav")
    assert info["format"]["format_name"] == "wav"
    assert info["streams"][0]["codec_name"] == "pcm_s16le"
    assert info["streams"][0]["channels"] == 2
