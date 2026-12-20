from __future__ import annotations

from pathlib import Path

from stereofit.compatibility import CompatibilityRules
from stereofit.models import Action, InputFile, MediaKind
from stereofit.planner import (
    badge_for,
    convert_button_text,
    decide_action,
    input_subline,
    output_subline,
    plan_counts,
    plan_jobs,
)


def inp(path: str, kind: MediaKind, origin=None) -> InputFile:
    return InputFile(path=Path(path), kind=kind, origin=origin)


def plan(inputs, rules: CompatibilityRules, audio_only=False, out="/out", **kw):
    return plan_jobs(
        inputs,
        rules,
        kw.get("compatible_video", rules.default_video_compatible),
        kw.get("compatible_audio", rules.default_audio_compatible),
        audio_only,
        Path(out),
    )


def test_decide_action_covers_both_modes_and_overrides(rules: CompatibilityRules) -> None:
    video_ok = {"mp4"}
    audio_ok = {"mp3"}
    # Normal video mode
    assert decide_action("mp4", MediaKind.VIDEO, video_ok, audio_ok, False) is Action.COPY
    assert decide_action(".MP4", MediaKind.VIDEO, video_ok, audio_ok, False) is Action.COPY
    assert decide_action("mkv", MediaKind.VIDEO, video_ok, audio_ok, False) is Action.CONVERT_VIDEO
    assert decide_action("mp3", MediaKind.AUDIO, video_ok, audio_ok, False) is Action.COPY
    assert decide_action("flac", MediaKind.AUDIO, video_ok, audio_ok, False) is Action.CONVERT_AUDIO
    # Audio-only mode: video is always converted, even if its container is ticked.
    assert decide_action("mp4", MediaKind.VIDEO, video_ok, audio_ok, True) is Action.CONVERT_AUDIO
    assert decide_action("mkv", MediaKind.VIDEO, video_ok, audio_ok, True) is Action.CONVERT_AUDIO
    assert decide_action("mp3", MediaKind.AUDIO, video_ok, audio_ok, True) is Action.COPY
    assert decide_action("flac", MediaKind.AUDIO, video_ok, audio_ok, True) is Action.CONVERT_AUDIO


def test_normal_plan_only_converts_unticked_formats(rules: CompatibilityRules) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO, "Trip"),
        inp("/in/clip.mp4", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
        inp("/in/tune.mp3", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, out="/out")

    assert [(job.output_name, job.action) for job in jobs] == [
        ("movie.mp4", Action.CONVERT_VIDEO),
        ("clip.mp4", Action.COPY),
        ("song.mp3", Action.CONVERT_AUDIO),
        ("tune.mp3", Action.COPY),
    ]
    assert [job.id for job in jobs] == [1, 2, 3, 4]
    assert all(job.output_path == Path("/out") / job.output_name for job in jobs)
    assert jobs[0].needs_conversion and not jobs[1].needs_conversion
    assert jobs[0].removes_video is False
    assert plan_counts(jobs) == (2, 2)
    assert convert_button_text(jobs) == "Convert 2 · Copy 2"


def test_audio_only_strips_every_video_and_outputs_mp3(rules: CompatibilityRules) -> None:
    inputs = [
        inp("/in/clip.mp4", MediaKind.VIDEO),
        inp("/in/movie.mkv", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
        inp("/in/tune.mp3", MediaKind.AUDIO),
        inp("/in/voice.wav", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, audio_only=True, out="/out")

    assert [(job.output_name, job.action) for job in jobs] == [
        ("clip.mp3", Action.CONVERT_AUDIO),
        ("movie.mp3", Action.CONVERT_AUDIO),
        ("song.mp3", Action.CONVERT_AUDIO),
        ("tune.mp3", Action.COPY),
        ("voice.wav", Action.COPY),
    ]
    assert jobs[0].removes_video is True
    assert jobs[2].removes_video is False
    assert all(job.output_ext != "mp4" for job in jobs)
    assert convert_button_text(jobs) == "Convert 3 · Copy 2"
    assert badge_for(jobs[0]) == ("AUDIO", "audio")
    assert badge_for(jobs[2]) == ("CONVERT", "convert")
    assert badge_for(jobs[3]) == ("KEEP", "keep")


def test_custom_ticks_make_files_compatible(rules: CompatibilityRules) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO),
        inp("/in/song.flac", MediaKind.AUDIO),
    ]
    jobs = plan(
        inputs,
        rules,
        compatible_video={"mp4", "mkv"},
        compatible_audio={"mp3", "wav", "flac"},
    )
    assert [job.action for job in jobs] == [Action.COPY, Action.COPY]
    assert convert_button_text(jobs) == "Copy 2 files"
    assert convert_button_text(jobs[:1]) == "Copy 1 file"


def test_button_text_and_counts_for_empty_and_single_jobs(rules: CompatibilityRules) -> None:
    assert plan_counts([]) == (0, 0)
    assert convert_button_text([]) == "Convert files"
    only_convert = plan([inp("/in/a.mkv", MediaKind.VIDEO)], rules)
    assert convert_button_text(only_convert) == "Convert 1 file"
    only_convert_many = plan(
        [inp("/in/a.mkv", MediaKind.VIDEO), inp("/in/b.avi", MediaKind.VIDEO)], rules
    )
    assert convert_button_text(only_convert_many) == "Convert 2 files"


def test_output_name_collisions_are_resolved_case_insensitively(rules: CompatibilityRules) -> None:
    inputs = [
        inp("/in/a.mkv", MediaKind.VIDEO),
        inp("/in/a.mp4", MediaKind.VIDEO),
        inp("/other/A.mp4", MediaKind.VIDEO),
        inp("/in/a.avi", MediaKind.VIDEO),
        inp("/in/notes.txt", MediaKind.VIDEO),  # extension never matches, but stem collides
    ]
    jobs = plan(inputs[:4], rules, out="/out")
    assert [job.output_name for job in jobs] == [
        "a.mp4",
        "a (1).mp4",
        "A (2).mp4",
        "a (3).mp4",
    ]
    assert len({job.output_name.casefold() for job in jobs}) == 4


def test_existing_files_in_output_folder_are_reserved_and_never_overwritten(
    rules: CompatibilityRules,
) -> None:
    inputs = [
        inp("/in/movie.mkv", MediaKind.VIDEO),  # would become movie.mp4
        inp("/out/movie.mp4", MediaKind.VIDEO),  # source already lives in output folder
        inp("/in/song.mp3", MediaKind.AUDIO),  # copy would become song.mp3
        inp("/out/song.mp3", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, out="/out")
    by_input = {str(job.input_path): job for job in jobs}

    # In-place compatible files stay where they are and are not rewritten.
    assert by_input["/out/movie.mp4"].in_place is True
    assert by_input["/out/movie.mp4"].output_path == Path("/out/movie.mp4")
    assert by_input["/out/movie.mp4"].action is Action.COPY
    assert by_input["/out/song.mp3"].in_place is True
    assert by_input["/out/song.mp3"].action is Action.COPY

    # Conversions and copies of external files cannot take names reserved by
    # any input that sits inside the output folder.
    assert by_input["/in/movie.mkv"].output_path == Path("/out/movie (1).mp4")
    assert by_input["/in/song.mp3"].output_path == Path("/out/song (1).mp3")


def test_audio_only_video_in_output_folder_gets_distinct_name(rules: CompatibilityRules) -> None:
    # The output folder already contains clip.mp4; two other inputs also want
    # to become clip.mp3.  All three jobs must receive distinct output names.
    inputs = [
        inp("/out/clip.mp4", MediaKind.VIDEO),
        inp("/in/clip.mp3", MediaKind.AUDIO),
        inp("/in/clip.flac", MediaKind.AUDIO),
    ]
    jobs = plan(inputs, rules, audio_only=True, out="/out")
    names = [job.output_name for job in jobs]
    assert names == ["clip.mp3", "clip (1).mp3", "clip (2).mp3"]
    assert len({name.casefold() for name in names}) == 3
    assert jobs[0].input_path == Path("/out/clip.mp4")  # source is not overwritten


def test_in_place_copy_of_external_audio_in_normal_mode(rules: CompatibilityRules) -> None:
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


def test_badges_and_sublines(rules: CompatibilityRules) -> None:
    jobs = plan(
        [
            inp("/in/movie.mkv", MediaKind.VIDEO, "Trip/Day 1"),
            inp("/in/clip.mp4", MediaKind.VIDEO),
            inp("/in/song.flac", MediaKind.AUDIO, "Music"),
            inp("/out/tune.mp3", MediaKind.AUDIO),
        ],
        rules,
        out="/out",
    )
    assert [badge_for(job) for job in jobs] == [
        ("CONVERT", "convert"),
        ("KEEP", "keep"),
        ("CONVERT", "convert"),
        ("KEEP", "keep"),
    ]
    assert "Trip/Day 1" in input_subline(jobs[0])
    assert "movie.mp4" in input_subline(jobs[0])
    assert input_subline(jobs[1]) == "Copied unchanged"
    assert "Music" in input_subline(jobs[2]) and "song.mp3" in input_subline(jobs[2])
    assert input_subline(jobs[3]) == "Stays in output folder"
    assert output_subline(jobs[0]) == "From Trip/Day 1/movie.mkv"
    assert output_subline(jobs[1]) == "From clip.mp4"
    assert output_subline(jobs[3]) == "Already in the output folder"


def test_very_long_names_are_shortened_in_sublines(rules: CompatibilityRules) -> None:
    long_name = "a very long holiday video filename that keeps going and going and going.mkv"
    job = plan([inp(f"/in/{long_name}", MediaKind.VIDEO, "Holiday")], rules)[0]
    sub = input_subline(job)
    assert "…" in sub
    assert len(sub) < 100


def test_sublines_fit_narrow_panes_without_losing_key_information(
    rules: CompatibilityRules,
) -> None:
    inputs = [
        inp("/in/beach.mkv", MediaKind.VIDEO, "Holiday/Day 1/Beach"),
        inp("/in/keep.mp4", MediaKind.VIDEO, "Holiday/Day 1/Beach"),
    ]
    normal = plan(inputs, rules, out="/out")
    convert_job, copy_job = normal

    for limit in (20, 26, 34, 48):
        text = input_subline(convert_job, limit)
        assert len(text) <= limit
        assert "beach.mp4" in text or "beach" in text
        copy_text = input_subline(copy_job, limit)
        assert len(copy_text) <= limit
        out_text = output_subline(convert_job, limit)
        assert len(out_text) <= limit
        assert out_text.startswith("From ")

    assert input_subline(convert_job, 20) == "→ beach.mp4"
    assert input_subline(convert_job, 26) == "…/Day 1/Beach  → beach.mp4"
    assert "Beach" in input_subline(convert_job, 48)
    assert "Holiday/Day 1/Beach" in input_subline(convert_job, 48)

    # A narrow pane drops the origin before chopping the action label.
    assert input_subline(copy_job, 26) == "Copied unchanged"
    assert "·  copied unchanged" in input_subline(copy_job, 34)
    assert "Beach" in input_subline(copy_job, 34)
    # Long paths keep whole trailing folder names instead of mid-word cuts.
    out_text = output_subline(convert_job, 26)
    assert "…/" in out_text and out_text.endswith("/beach.mkv")
    assert len(out_text) <= 26

    # Audio-only notes stay visible; very tight panes switch to "no video".
    audio_jobs = plan(inputs[:1], rules, audio_only=True, out="/out")
    video_job = audio_jobs[0]
    tight = input_subline(video_job, 24)
    assert tight == "→ beach.mp3 · no video"
    medium = input_subline(video_job, 34)
    assert "video removed" in medium and len(medium) <= 34
    wide = input_subline(video_job, 48)
    assert "Beach" in wide and "video removed" in wide and len(wide) <= 48

    in_place_jobs = plan([inp("/out/keep.mp4", MediaKind.VIDEO)], rules, out="/out")
    assert len(output_subline(in_place_jobs[0], 24)) <= 24
    assert len(output_subline(in_place_jobs[0], 16)) <= 16
