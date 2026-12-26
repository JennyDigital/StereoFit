from __future__ import annotations

from pathlib import Path
from typing import Optional

from stereofit.compatibility import CompatibilityRules
from stereofit.media import AudioEncoding, MediaInfo, VideoEncoding
from stereofit.models import Action, InputFile, MediaKind
from stereofit.planner import (
    analysis_count,
    badge_for,
    compatibility_for,
    convert_button_text,
    decide_action,
    input_subline,
    output_subline,
    plan_counts,
    plan_jobs,
)

H264_AAC = MediaInfo(
    video=VideoEncoding(
        codec_name="h264",
        codec_group="h264",
        profile="High",
        pix_fmt="yuv420p",
        width=1280,
        height=720,
        fps=30.0,
    ),
    audio=AudioEncoding(
        codec_name="aac",
        codec_group="aac",
        profile="LC",
        channels=2,
        sample_rate=48000,
    ),
    duration=12.5,
)
MP3_ONLY = MediaInfo(
    audio=AudioEncoding(
        codec_name="mp3",
        codec_group="mp3",
        channels=2,
        sample_rate=44100,
    ),
    duration=3.0,
)


def video_info(
    codec: str = "h264",
    *,
    pix_fmt: Optional[str] = "yuv420p",
    width: Optional[int] = 1280,
    height: Optional[int] = 720,
    fps: Optional[float] = 30.0,
    audio_group: Optional[str] = "aac",
    channels: Optional[int] = 2,
    sample_rate: Optional[int] = 48000,
    codec_name: Optional[str] = None,
) -> MediaInfo:
    group = codec if codec not in ("unknown",) else None
    return MediaInfo(
        video=VideoEncoding(
            codec_name=codec_name or (group or "vp6f"),
            codec_group=group,
            pix_fmt=pix_fmt,
            width=width,
            height=height,
            fps=fps,
        ),
        audio=(
            AudioEncoding(
                codec_name=audio_group or "unknown",
                codec_group=audio_group,
                channels=channels,
                sample_rate=sample_rate,
            )
            if audio_group is not None
            else None
        ),
        duration=5.0,
    )


def audio_info(
    codec: str = "mp3",
    *,
    channels: Optional[int] = 2,
    sample_rate: Optional[int] = 44100,
    codec_name: Optional[str] = None,
) -> MediaInfo:
    group = codec if codec != "unknown" else None
    return MediaInfo(
        audio=AudioEncoding(
            codec_name=codec_name or (group or "pcm_s24le"),
            codec_group=group,
            channels=channels,
            sample_rate=sample_rate,
        ),
        duration=4.0,
    )


def inp(
    path: str,
    kind: MediaKind,
    origin=None,
    *,
    info: Optional[MediaInfo] = ...,
    analyzed: bool = False,
) -> InputFile:
    if info is ...:
        info = H264_AAC if kind is MediaKind.VIDEO else MP3_ONLY
    return InputFile(path=Path(path), kind=kind, origin=origin, info=info, analyzed=analyzed)


def plan(inputs, rules: CompatibilityRules, audio_only=False, out="/out", **kw):
    return plan_jobs(
        inputs,
        rules,
        kw.get("compatible_video", rules.default_video_compatible),
        kw.get("compatible_audio", rules.default_audio_compatible),
        audio_only,
        Path(out),
        compatible_video_codecs=kw.get("compatible_video_codecs"),
        compatible_audio_codecs=kw.get("compatible_audio_codecs"),
        max_resolution=kw.get("max_resolution"),
    )


def verdict(item: InputFile, rules: CompatibilityRules, audio_only=False, **kw):
    return compatibility_for(
        item,
        rules,
        kw.get("compatible_video", rules.default_video_compatible),
        kw.get("compatible_audio", rules.default_audio_compatible),
        kw.get("compatible_video_codecs", rules.default_video_codecs_compatible),
        kw.get("compatible_audio_codecs", rules.default_audio_codecs_compatible),
        audio_only,
        max_resolution=kw.get("max_resolution"),
    )


# ----------------------------------------------------------- codec awareness
def test_mp4_is_judged_by_its_encodings_not_just_its_extension(rules) -> None:
    h264_aac = inp("/in/clip.mp4", MediaKind.VIDEO)
    action, reasons = verdict(h264_aac, rules)
    assert action is Action.COPY and reasons == ()

    hevc_aac = inp("/in/clip.mp4", MediaKind.VIDEO, info=video_info("hevc"))
    action, reasons = verdict(hevc_aac, rules)
    assert action is Action.CONVERT_VIDEO
    assert reasons == ("HEVC unticked",)

    h264_ac3 = inp(
        "/in/clip.mp4", MediaKind.VIDEO, info=video_info("h264", audio_group="ac3")
    )
    action, reasons = verdict(h264_ac3, rules)
    assert action is Action.CONVERT_VIDEO
    assert reasons == ("AC-3 unticked",)

    hevc_ac3 = inp(
        "/in/clip.mp4",
        MediaKind.VIDEO,
        info=video_info("hevc", audio_group="ac3"),
    )
    _action, reasons = verdict(hevc_ac3, rules)
    assert reasons == ("HEVC unticked", "AC-3 unticked")


def test_ticking_codecs_allows_matching_files_to_pass(rules) -> None:
    hevc_aac = inp("/in/clip.mp4", MediaKind.VIDEO, info=video_info("hevc"))
    assert verdict(hevc_aac, rules, compatible_video_codecs={"h264", "hevc"})[0] is Action.COPY
    assert verdict(
        hevc_aac,
        rules,
        compatible_video_codecs={"h264"},
    )[0] is Action.CONVERT_VIDEO

    h264_ac3 = inp(
        "/in/clip.mp4", MediaKind.VIDEO, info=video_info("h264", audio_group="ac3")
    )
    assert verdict(
        h264_ac3, rules, compatible_audio_codecs={"aac", "mp3", "ac3"}
    )[0] is Action.COPY

    # Ticking a container is not enough if its encodings are still unticked.
    mkv_hevc = inp("/in/movie.mkv", MediaKind.VIDEO, info=video_info("hevc"))
    action, reasons = verdict(mkv_hevc, rules, compatible_video={"mp4", "mkv"})
    assert action is Action.CONVERT_VIDEO
    assert reasons == ("HEVC unticked",)
    assert verdict(
        mkv_hevc,
        rules,
        compatible_video={"mp4", "mkv"},
        compatible_video_codecs={"h264", "hevc"},
    )[0] is Action.COPY

    # Required output codecs cannot be unticked away.
    assert verdict(
        inp("/in/clip.mp4", MediaKind.VIDEO),
        rules,
        compatible_audio_codecs=set(),
    )[0] is Action.COPY


def test_unticked_container_wins_and_codes_are_not_needed(rules) -> None:
    mkv = inp("/in/movie.mkv", MediaKind.VIDEO, origin="Trip")
    action, reasons = verdict(mkv, rules)
    assert action is Action.CONVERT_VIDEO
    assert reasons == ("MKV unticked",)

    failed_probe_mkv = inp("/in/movie.mkv", MediaKind.VIDEO, info=None, analyzed=True)
    action, reasons = verdict(failed_probe_mkv, rules)
    # Unticked containers convert even when probing failed.
    assert action is Action.CONVERT_VIDEO and reasons == ("MKV unticked",)


def test_video_encoding_limits_trigger_conversion(rules) -> None:
    cases = [
        (video_info("h264", pix_fmt="yuv420p10le"), "video over 8-bit"),
        (video_info("h264", pix_fmt="yuv422p"), "4:2:2 video"),
        (video_info("h264", pix_fmt="yuv444p"), "4:4:4 video"),
        (video_info("h264", width=3840, height=2160), "over 1920x1080"),
        (video_info("h264", width=1080, height=1920), "over 1920x1080"),
        (video_info("h264", width=2560, height=1080), "over 1920x1080"),
        (video_info("h264", fps=59.94), "over 30 fps"),
        (video_info("h264", fps=31.0), "over 30 fps"),
        (video_info("h264", channels=6), "over 2 channels"),
        (video_info("h264", sample_rate=96000), "over 48 kHz"),
    ]
    for media_info, reason in cases:
        action, reasons = verdict(
            inp("/in/clip.mp4", MediaKind.VIDEO, info=media_info), rules
        )
        assert action is Action.CONVERT_VIDEO, (reason, action)
        assert reasons == (reason,), (reason, reasons)

    accepted = [
        video_info("h264", pix_fmt="yuvj420p", width=1920, height=1080, fps=29.97),
        video_info("h264", width=640, height=360, fps=25.0, channels=1, sample_rate=44100),
        video_info("h264", pix_fmt=None, width=None, height=None, fps=None, channels=None, sample_rate=None),
    ]
    for media_info in accepted:
        action, reasons = verdict(
            inp("/in/clip.mp4", MediaKind.VIDEO, info=media_info), rules
        )
        assert action is Action.COPY and reasons == (), reasons


def test_max_resolution_limits_pass_through_and_mark_jobs(rules) -> None:
    hd = inp("/in/hd.mp4", MediaKind.VIDEO, info=video_info("h264", width=1920, height=1080))
    assert verdict(hd, rules, max_resolution="1080p") == (Action.COPY, ())
    assert verdict(hd, rules, max_resolution="720p") == (
        Action.CONVERT_VIDEO,
        ("over 1280x720",),
    )
    assert verdict(hd, rules, max_resolution="480p") == (
        Action.CONVERT_VIDEO,
        ("over 854x480",),
    )

    hd720 = inp("/in/720.mp4", MediaKind.VIDEO, info=video_info("h264", width=1280, height=720))
    assert verdict(hd720, rules, max_resolution="720p") == (Action.COPY, ())
    assert verdict(hd720, rules, max_resolution="480p") == (
        Action.CONVERT_VIDEO,
        ("over 854x480",),
    )

    jobs = plan([hd], rules, max_resolution="720p")
    assert jobs[0].action is Action.CONVERT_VIDEO
    assert jobs[0].reason == "over 1280x720"
    assert jobs[0].max_resolution == "720p"

    # No limit removes the resolution check entirely, including for 4K files.
    uhd = inp("/in/uhd.mp4", MediaKind.VIDEO, info=video_info("h264", width=3840, height=2160))
    assert verdict(uhd, rules, max_resolution="none") == (Action.COPY, ())
    no_limit_jobs = plan([uhd], rules, max_resolution="none")
    assert no_limit_jobs[0].action is Action.COPY
    assert no_limit_jobs[0].max_resolution == "none"

    # Unknown preset values fall back to the default 1080p cap.
    assert plan([hd], rules, max_resolution="4k")[0].action is Action.COPY


def test_unknown_and_missing_codecs_are_converted(rules) -> None:
    unknown_video = inp(
        "/in/clip.mp4",
        MediaKind.VIDEO,
        info=video_info("unknown", codec_name="vp6f"),
    )
    action, reasons = verdict(unknown_video, rules)
    assert action is Action.CONVERT_VIDEO and reasons == ("unknown video codec",)

    unknown_audio = inp(
        "/in/clip.mp4", MediaKind.VIDEO, info=video_info("h264", audio_group="unknown")
    )
    action, reasons = verdict(unknown_audio, rules)
    assert action is Action.CONVERT_VIDEO and reasons == ("unknown audio codec",)

    silent_video = inp(
        "/in/clip.mp4", MediaKind.VIDEO, info=video_info("h264", audio_group=None)
    )
    assert verdict(silent_video, rules)[0] is Action.COPY

    no_audio = inp("/in/song.mp3", MediaKind.AUDIO, info=video_info("h264", audio_group=None))
    action, reasons = verdict(no_audio, rules)
    assert action is Action.CONVERT_AUDIO and reasons == ("no audio stream",)


def test_audio_files_need_compatible_audio_encoding(rules) -> None:
    mp3 = inp("/in/tune.mp3", MediaKind.AUDIO, info=audio_info("mp3"))
    assert verdict(mp3, rules)[0] is Action.COPY

    wav_pcm = inp("/in/voice.wav", MediaKind.AUDIO, info=audio_info("pcm", sample_rate=48000))
    assert verdict(wav_pcm, rules)[0] is Action.COPY

    wav_24bit_group = inp("/in/voice.wav", MediaKind.AUDIO, info=audio_info("pcm", channels=1))
    assert verdict(wav_24bit_group, rules)[0] is Action.COPY

    wav_surround = inp("/in/voice.wav", MediaKind.AUDIO, info=audio_info("pcm", channels=6))
    action, reasons = verdict(wav_surround, rules)
    assert action is Action.CONVERT_AUDIO and reasons == ("over 2 channels",)

    # Container ticked, codec not.
    flac_format_ticked = inp("/in/song.flac", MediaKind.AUDIO, info=audio_info("flac"))
    action, reasons = verdict(
        flac_format_ticked, rules, compatible_audio={"mp3", "wav", "flac"}
    )
    assert action is Action.CONVERT_AUDIO and reasons == ("FLAC unticked",)

    flac_both_ticked = verdict(
        flac_format_ticked,
        rules,
        compatible_audio={"mp3", "wav", "flac"},
        compatible_audio_codecs={"aac", "mp3", "pcm", "flac"},
    )
    assert flac_both_ticked == (Action.COPY, ())

    unknown_audio = inp("/in/file.ogg", MediaKind.AUDIO, info=audio_info("unknown", codec_name="xyz"))
    action, reasons = verdict(
        unknown_audio, rules, compatible_audio={"mp3", "wav", "ogg"}
    )
    assert action is Action.CONVERT_AUDIO and reasons == ("unknown audio codec",)


def test_audio_only_mode_strips_even_ticked_mp4_with_unknown_codecs(rules) -> None:
    # Video inputs are always stripped in audio-only mode, regardless of ticks.
    mp4 = inp("/in/clip.mp4", MediaKind.VIDEO)
    assert verdict(mp4, rules, audio_only=True) == (Action.CONVERT_AUDIO, ())
    weird = inp("/in/clip.mp4", MediaKind.VIDEO, info=video_info("hevc", audio_group="ac3"))
    assert verdict(weird, rules, audio_only=True) == (Action.CONVERT_AUDIO, ())
    unprobed = inp("/in/clip.mp4", MediaKind.VIDEO, info=None)
    # Unanalyzed files always wait for analysis first so the plan stays stable.
    assert verdict(unprobed, rules, audio_only=True) == (None, ())

    # Audio inputs follow the audio container + encoding ticks.
    mp3 = inp("/in/tune.mp3", MediaKind.AUDIO)
    assert verdict(mp3, rules, audio_only=True)[0] is Action.COPY
    flac = inp("/in/song.flac", MediaKind.AUDIO, info=audio_info("flac"))
    action, reasons = verdict(flac, rules, audio_only=True)
    assert action is Action.CONVERT_AUDIO and reasons == ("FLAC unticked",)
    wav_surround = inp("/in/voice.wav", MediaKind.AUDIO, info=audio_info("pcm", channels=6))
    assert verdict(wav_surround, rules, audio_only=True) == (
        Action.CONVERT_AUDIO,
        ("over 2 channels",),
    )


def test_probe_failure_and_analysis_states(rules) -> None:
    # No info and not yet attempted -> ANALYZE (None from compatibility_for).
    pending = InputFile(Path("/in/clip.mp4"), MediaKind.VIDEO)
    assert pending.needs_analysis
    assert verdict(pending, rules) == (None, ())
    jobs = plan([pending], rules)
    assert jobs[0].action is Action.ANALYZE
    assert badge_for(jobs[0]) == ("CHECK", "check")
    assert convert_button_text(jobs) == "Analyzing 1 file…"
    assert analysis_count(jobs) == 1
    assert plan_counts(jobs) == (0, 0)

    # Attempted but unreadable -> ticked container gives "inspection failed".
    failed = InputFile(Path("/in/clip.mp4"), MediaKind.VIDEO, info=None, analyzed=True)
    action, reasons = verdict(failed, rules)
    assert action is Action.CONVERT_VIDEO and reasons == ("inspection failed",)
    failed_audio = InputFile(Path("/in/tune.mp3"), MediaKind.AUDIO, info=None, analyzed=True)
    assert verdict(failed_audio, rules) == (Action.CONVERT_AUDIO, ("inspection failed",))

    # A MediaInfo carrying an error is treated like a failed probe.
    broken_info = MediaInfo(probe_error="Invalid data found")
    broken = inp("/in/clip.mp4", MediaKind.VIDEO, info=broken_info)
    assert verdict(broken, rules) == (Action.CONVERT_VIDEO, ("inspection failed",))
    assert verdict(inp("/in/clip.mkv", MediaKind.VIDEO, info=broken_info), rules) == (
        Action.CONVERT_VIDEO,
        ("MKV unticked",),
    )


def test_decide_action_wrapper(rules) -> None:
    assert decide_action(
        "mp4",
        MediaKind.VIDEO,
        H264_AAC,
        rules,
        {"mp4"},
        {"mp3", "wav"},
        {"h264"},
        {"aac", "mp3", "pcm"},
        False,
    ) is Action.COPY
    assert decide_action(
        "mp4",
        MediaKind.VIDEO,
        video_info("hevc"),
        rules,
        {"mp4"},
        {"mp3"},
        {"h264"},
        {"aac", "mp3"},
        False,
    ) is Action.CONVERT_VIDEO
    assert decide_action(
        "mp4",
        MediaKind.VIDEO,
        None,
        rules,
        {"mp4"},
        {"mp3"},
        {"h264"},
        {"aac", "mp3"},
        False,
        analyzed=False,
    ) is Action.ANALYZE
    assert decide_action(
        "mp3",
        MediaKind.AUDIO,
        MP3_ONLY,
        rules,
        {"mp4"},
        {"mp3"},
        {"h264"},
        {"aac", "mp3"},
        True,
    ) is Action.COPY


# ----------------------------------------------------------------- plan tests
def test_normal_plan_only_converts_incompatible_files(rules) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO, "Trip"),
        inp("/in/clip.mp4", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
        inp("/in/tune.mp3", MediaKind.AUDIO),
        inp("/in/clip_hevc.mp4", MediaKind.VIDEO, info=video_info("hevc")),
        inp("/in/clip_ac3.mp4", MediaKind.VIDEO, info=video_info("h264", audio_group="ac3")),
    ]
    jobs = plan(inputs, rules, out="/out")

    assert [(job.output_name, job.action) for job in jobs] == [
        ("movie.mp4", Action.CONVERT_VIDEO),
        ("clip.mp4", Action.COPY),
        ("song.mp3", Action.CONVERT_AUDIO),
        ("tune.mp3", Action.COPY),
        ("clip_hevc.mp4", Action.CONVERT_VIDEO),
        ("clip_ac3.mp4", Action.CONVERT_VIDEO),
    ]
    assert [job.id for job in jobs] == [1, 2, 3, 4, 5, 6]
    assert all(job.output_path == Path("/out") / job.output_name for job in jobs)
    assert jobs[0].reason == "MKV unticked"
    assert jobs[1].reason == ""
    assert jobs[2].reason == "FLAC unticked"
    assert jobs[3].reason == ""
    assert jobs[4].reason == "HEVC unticked"
    assert jobs[5].reason == "AC-3 unticked"
    assert jobs[0].needs_conversion and not jobs[1].needs_conversion
    assert jobs[0].removes_video is False
    assert jobs[0].media_duration == 12.5
    assert plan_counts(jobs) == (4, 2)
    assert convert_button_text(jobs) == "Convert 4 · Copy 2"


def test_audio_only_plan_outputs_only_audio_extensions(rules) -> None:
    inputs = [
        inp("/in/clip.mp4", MediaKind.VIDEO),
        inp("/in/movie.mkv", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
        inp("/in/tune.mp3", MediaKind.AUDIO),
        inp("/in/voice.wav", MediaKind.AUDIO, info=audio_info("pcm")),
    ]
    jobs = plan(inputs, rules, audio_only=True, out="/out")

    assert [(job.output_name, job.action) for job in jobs] == [
        ("clip.mp3", Action.CONVERT_AUDIO),
        ("movie.mp3", Action.CONVERT_AUDIO),
        ("song.mp3", Action.CONVERT_AUDIO),
        ("tune.mp3", Action.COPY),
        ("voice.wav", Action.COPY),
    ]
    assert jobs[0].removes_video is True and jobs[0].reason == ""
    assert jobs[2].removes_video is False and jobs[2].reason == "FLAC unticked"
    assert all(job.output_ext != "mp4" for job in jobs)
    assert convert_button_text(jobs) == "Convert 3 · Copy 2"
    assert badge_for(jobs[0]) == ("AUDIO", "audio")
    assert badge_for(jobs[2]) == ("CONVERT", "convert")
    assert badge_for(jobs[3]) == ("KEEP", "keep")


def test_custom_format_and_codec_ticks_make_files_compatible(rules) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO, info=video_info("hevc", audio_group="aac")),
        inp("/in/song.flac", MediaKind.AUDIO, info=audio_info("flac")),
    ]
    jobs = plan(
        inputs,
        rules,
        compatible_video={"mp4", "mkv"},
        compatible_audio={"mp3", "wav", "flac"},
        compatible_video_codecs={"h264", "hevc"},
        compatible_audio_codecs={"aac", "mp3", "pcm", "flac"},
    )
    assert [job.action for job in jobs] == [Action.COPY, Action.COPY]
    assert convert_button_text(jobs) == "Copy 2 files"
    assert convert_button_text(jobs[:1]) == "Copy 1 file"


def test_button_text_for_empty_single_and_analyzing_jobs(rules) -> None:
    assert plan_counts([]) == (0, 0)
    assert convert_button_text([]) == "Convert files"

    only_convert = plan([inp("/in/a.mkv", MediaKind.VIDEO)], rules)
    assert convert_button_text(only_convert) == "Convert 1 file"
    only_convert_many = plan(
        [inp("/in/a.mkv", MediaKind.VIDEO), inp("/in/b.avi", MediaKind.VIDEO)], rules
    )
    assert convert_button_text(only_convert_many) == "Convert 2 files"

    analyzing = plan(
        [
            InputFile(Path("/in/a.mkv"), MediaKind.VIDEO),
            InputFile(Path("/in/b.mp4"), MediaKind.VIDEO),
            inp("/in/c.avi", MediaKind.VIDEO),
        ],
        rules,
    )
    assert [job.action for job in analyzing] == [
        Action.ANALYZE,
        Action.ANALYZE,
        Action.CONVERT_VIDEO,
    ]
    assert analysis_count(analyzing) == 2
    assert plan_counts(analyzing) == (1, 0)
    assert convert_button_text(analyzing) == "Analyzing 2 files…"
    # Placeholders do not consume output names reserved for analyzed files.
    analyzing_one = plan(
        [
            InputFile(Path("/in/a.mkv"), MediaKind.VIDEO),
            inp("/in/a.mp4", MediaKind.VIDEO),
        ],
        rules,
    )
    assert analyzing_one[0].action is Action.ANALYZE
    assert analyzing_one[0].output_name == "a.mkv"
    assert analyzing_one[1].output_name == "a.mp4"


def test_output_name_collisions_are_resolved_case_insensitively(rules) -> None:
    inputs = [
        inp("/in/a.mkv", MediaKind.VIDEO),
        inp("/in/a.mp4", MediaKind.VIDEO),
        inp("/other/A.mp4", MediaKind.VIDEO),
        inp("/in/a.avi", MediaKind.VIDEO),
        inp("/in/b.mp4", MediaKind.VIDEO, info=video_info("hevc")),
    ]
    jobs = plan(inputs, rules, out="/out")
    assert [job.output_name for job in jobs] == [
        "a.mp4",
        "a (1).mp4",
        "A (2).mp4",
        "a (3).mp4",
        "b.mp4",
    ]
    assert len({job.output_name.casefold() for job in jobs}) == 5


def test_existing_files_in_output_folder_are_reserved_and_never_overwritten(
    rules,
) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO),  # would become movie.mp4
        inp("/out/movie.mp4", MediaKind.VIDEO),  # source already lives in output folder
        inp("/in/song.mp3", MediaKind.AUDIO),  # copy would become song.mp3
        inp("/out/song.mp3", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, out="/out")
    by_input = {str(job.input_path): job for job in jobs}

    assert by_input["/out/movie.mp4"].in_place is True
    assert by_input["/out/movie.mp4"].output_path == Path("/out/movie.mp4")
    assert by_input["/out/movie.mp4"].action is Action.COPY
    assert by_input["/out/song.mp3"].in_place is True
    assert by_input["/out/song.mp3"].action is Action.COPY
    assert by_input["/in/movie.mkv"].output_path == Path("/out/movie (1).mp4")
    assert by_input["/in/song.mp3"].output_path == Path("/out/song (1).mp3")


def test_audio_only_video_in_output_folder_gets_distinct_name(rules) -> None:
    inputs = [
        inp("/out/clip.mp4", MediaKind.VIDEO),
        inp("/in/clip.mp3", MediaKind.AUDIO),
        inp("/in/clip.flac", MediaKind.AUDIO, info=audio_info("flac")),
    ]
    jobs = plan(inputs, rules, audio_only=True, out="/out")
    names = [job.output_name for job in jobs]
    assert names == ["clip.mp3", "clip (1).mp3", "clip (2).mp3"]
    assert len({name.casefold() for name in names}) == 3
    assert jobs[0].input_path == Path("/out/clip.mp4")  # source is not overwritten


def test_in_place_copy_of_external_audio_in_normal_mode(rules) -> None:
    inputs = [
        inp("/out/theme.mp3", MediaKind.AUDIO),
        inp("/in/theme.mp3", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, out="/out")
    assert jobs[0].in_place is True and jobs[0].output_path == Path("/out/theme.mp3")
    assert jobs[1].in_place is False and jobs[1].output_path == Path("/out/theme (1).mp3")


def test_output_dir_is_resolved_and_relative_paths_work(
    tmp_path: Path, monkeypatch, rules: CompatibilityRules
) -> None:
    monkeypatch.chdir(tmp_path)
    jobs = plan([inp(str(tmp_path / "a.mkv"), MediaKind.VIDEO)], rules, out="out")
    assert jobs[0].output_path == (tmp_path / "out" / "a.mp4").resolve()


# --------------------------------------------------------------- UI text helpers
def test_badges_and_sublines(rules) -> None:
    jobs = plan(
        [
            inp("/in/movie.mkv", MediaKind.VIDEO, "Trip/Day 1"),
            inp("/in/clip.mp4", MediaKind.VIDEO),
            inp("/in/song.flac", MediaKind.AUDIO, "Music", info=audio_info("flac")),
            inp("/out/tune.mp3", MediaKind.AUDIO),
            inp("/in/hevc.mp4", MediaKind.VIDEO, info=video_info("hevc")),
        ],
        rules,
        out="/out",
    )
    assert [badge_for(job) for job in jobs] == [
        ("CONVERT", "convert"),
        ("KEEP", "keep"),
        ("CONVERT", "convert"),
        ("KEEP", "keep"),
        ("CONVERT", "convert"),
    ]
    assert input_subline(jobs[0]) == "MKV unticked  → movie.mp4"
    assert input_subline(jobs[1]) == "Copied unchanged"
    assert input_subline(jobs[2]) == "FLAC unticked  → song.mp3"
    assert input_subline(jobs[3]) == "Stays in output folder"
    assert input_subline(jobs[4]) == "HEVC unticked  → hevc.mp4"
    assert output_subline(jobs[0]) == "From Trip/Day 1/movie.mkv"
    assert output_subline(jobs[1]) == "From clip.mp4"
    assert output_subline(jobs[3]) == "Already in the output folder"


def test_audio_only_subline_keeps_origin_and_video_removed_note(rules) -> None:
    jobs = plan(
        [inp("/in/clip.mp4", MediaKind.VIDEO, "Trip/Day 1")],
        rules,
        audio_only=True,
        out="/out",
    )
    assert badge_for(jobs[0]) == ("AUDIO", "audio")
    assert input_subline(jobs[0]) == "Trip/Day 1  → clip.mp3  ·  video removed"


def test_analyzing_sublines(rules) -> None:
    jobs = plan([InputFile(Path("/in/a.mp4"), MediaKind.VIDEO)], rules, out="/out")
    assert input_subline(jobs[0]) == "Checking encodings…"
    assert output_subline(jobs[0]) == "Waiting for encoding check"
    assert badge_for(jobs[0]) == ("CHECK", "check")


def test_very_long_names_are_shortened_in_sublines(rules) -> None:
    long_name = "a very long holiday video filename that keeps going and going and going.mkv"
    job = plan([inp(f"/in/{long_name}", MediaKind.VIDEO, "Holiday")], rules)[0]
    sub = input_subline(job)
    assert "…" in sub
    assert len(sub) < 100


def test_sublines_fit_narrow_panes_without_losing_key_information(rules) -> None:
    inputs = [
        inp("/in/beach.mkv", MediaKind.VIDEO, "Holiday/Day 1/Beach"),
        inp("/in/keep.mp4", MediaKind.VIDEO, "Holiday/Day 1/Beach"),
    ]
    convert_job, copy_job = plan(inputs, rules, out="/out")

    for limit in (20, 26, 34, 48):
        text = input_subline(convert_job, limit)
        assert len(text) <= limit
        copy_text = input_subline(copy_job, limit)
        assert len(copy_text) <= limit
        out_text = output_subline(convert_job, limit)
        assert len(out_text) <= limit
        assert out_text.startswith("From ")

    assert input_subline(convert_job, 20) == "MKV unticked"
    assert input_subline(convert_job, 26) == "MKV unticked  → beach.mp4"
    assert "MKV unticked" in input_subline(convert_job, 48)
    assert input_subline(copy_job, 26) == "Copied unchanged"
    assert "·  copied unchanged" in input_subline(copy_job, 34)
    assert "Beach" in input_subline(copy_job, 34)
    out_text = output_subline(copy_job, 26)
    assert "…/" in out_text and out_text.endswith("/keep.mp4")
    assert len(out_text) <= 26

    # Codec-based reasons stay visible when the pane is narrow.
    hevc_job = plan(
        [inp("/in/beach.mp4", MediaKind.VIDEO, "Holiday/Day 1/Beach", info=video_info("hevc"))],
        rules,
        out="/out",
    )[0]
    narrow = input_subline(hevc_job, 26)
    assert narrow == "HEVC unticked  → beach.mp4"
    very_narrow = input_subline(hevc_job, 20)
    assert very_narrow == "HEVC unticked"
    assert len(input_subline(hevc_job, 14)) <= 14

    audio_jobs = plan(inputs[:1], rules, audio_only=True, out="/out")
    video_job = audio_jobs[0]
    assert input_subline(video_job, 24) == "→ beach.mp3 · no video"
    medium = input_subline(video_job, 34)
    assert "video removed" in medium and len(medium) <= 34
    wide = input_subline(video_job, 48)
    assert "Beach" in wide and "video removed" in wide and len(wide) <= 48

    in_place_jobs = plan([inp("/out/keep.mp4", MediaKind.VIDEO)], rules, out="/out")
    assert len(output_subline(in_place_jobs[0], 24)) <= 24
    assert len(output_subline(in_place_jobs[0], 16)) <= 16


def test_selected_output_targets_change_converted_extensions_only(rules) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO),
        inp("/in/clip.mp4", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
        inp("/in/tune.mp3", MediaKind.AUDIO),
    ]
    jobs = plan_jobs(
        inputs,
        rules,
        {"mp4"},
        {"mp3", "wav"},
        False,
        Path("/out"),
        compatible_video_codecs={"h264"},
        compatible_audio_codecs={"aac", "mp3", "pcm"},
        target_video="mp4",
        target_audio="wav",
    )
    assert [(job.output_name, job.action, job.output_ext) for job in jobs] == [
        ("movie.mp4", Action.CONVERT_VIDEO, "mp4"),
        ("clip.mp4", Action.COPY, "mp4"),
        ("song.wav", Action.CONVERT_AUDIO, "wav"),
        ("tune.mp3", Action.COPY, "mp3"),
    ]
    assert "→ movie.mp4" in input_subline(jobs[0])
    assert "→ song.wav" in input_subline(jobs[2])


def test_selected_video_target_from_custom_non_blacklisted_format() -> None:
    rules = CompatibilityRules.from_dict(
        {
            "schema": 1,
            "target_video": "mp4",
            "target_audio": "mp3",
            "video_formats": ["mp4", "mkv"],
            "incompatible_video": [],
            "audio_formats": ["mp3"],
            "incompatible_audio": [],
            "video_codecs": ["h264"],
            "incompatible_video_codecs": [],
            "audio_codecs": ["aac", "mp3"],
            "incompatible_audio_codecs": [],
        }
    )
    jobs = plan_jobs(
        [inp("/in/old.avi", MediaKind.VIDEO, info=video_info("hevc"))],
        rules,
        rules.default_video_compatible,
        rules.default_audio_compatible,
        False,
        Path("/out"),
        compatible_video_codecs={"h264"},
        compatible_audio_codecs={"aac", "mp3"},
        target_video="mkv",
    )
    assert jobs[0].output_name == "old.mkv"
    assert jobs[0].output_ext == "mkv"
    assert jobs[0].action is Action.CONVERT_VIDEO


def test_unselected_target_falls_back_to_a_compatible_output(rules) -> None:
    # WAV is selected compatible and chosen; FLAC is not compatible.
    jobs = plan_jobs(
        [inp("/in/song.flac", MediaKind.AUDIO, info=audio_info("flac"))],
        rules,
        {"mp4"},
        {"mp3", "wav"},
        False,
        Path("/out"),
        compatible_video_codecs={"h264"},
        compatible_audio_codecs={"aac", "mp3", "pcm"},
        target_audio="flac",
    )
    assert jobs[0].output_name == "song.mp3"

    # Ticking FLAC in the compatible list makes it an acceptable target.
    jobs = plan_jobs(
        [inp("/in/song.flac", MediaKind.AUDIO, info=audio_info("flac"))],
        rules,
        {"mp4"},
        {"mp3", "wav", "flac"},
        False,
        Path("/out"),
        compatible_video_codecs={"h264"},
        compatible_audio_codecs={"aac", "mp3", "pcm"},
        target_audio="flac",
    )
    assert jobs[0].output_name == "song.flac"
    assert jobs[0].action is Action.CONVERT_AUDIO
