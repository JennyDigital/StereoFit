from __future__ import annotations

import os
from pathlib import Path

import pytest

from stereofit.compatibility import CompatibilityRules
from stereofit.models import MediaKind
from stereofit.scanner import collect_inputs, dedupe_key, extension_of


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_extension_and_dedupe_key_helpers(tmp_path: Path) -> None:
    assert extension_of(Path("Movie.MKV")) == "mkv"
    assert extension_of(Path("noext")) == ""
    a = touch(tmp_path / "clip.mp4")
    assert dedupe_key(a) == dedupe_key(tmp_path / "." / "clip.mp4")
    assert dedupe_key(a) == dedupe_key(a.resolve())


def test_collects_folder_recursively_with_origin_and_ignores_junk(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Trip"
    clip = touch(root / "Day 1" / "clip.mkv")
    song = touch(root / "Music" / "song.FLAC")
    root_mp3 = touch(root / "theme.mp3")
    touch(root / "notes.txt")
    touch(root / ".hidden.mp4")
    touch(root / ".thumbnails" / "thumb.mp4")
    touch(root / "__MACOSX" / "junk.mov")
    touch(root / "$RECYCLE.BIN" / "junk.avi")

    result = collect_inputs([root], rules)

    assert {item.path for item in result.inputs} == {
        clip.resolve(),
        song.resolve(),
        root_mp3.resolve(),
    }
    by_name = {item.path.name: item for item in result.inputs}
    assert by_name["clip.mkv"].origin == "Trip/Day 1"
    assert by_name["song.FLAC"].origin == "Trip/Music"
    assert by_name["theme.mp3"].origin == "Trip"
    assert by_name["clip.mkv"].kind is MediaKind.VIDEO
    assert by_name["song.FLAC"].kind is MediaKind.AUDIO
    assert by_name["theme.mp3"].kind is MediaKind.AUDIO
    # notes.txt and the hidden loose file are ignored; files inside ignored
    # directories are never visited or counted.
    assert result.ignored == 2
    assert result.messages == []


def test_results_are_sorted_deterministically(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Mixed"
    touch(root / "b.mkv")
    touch(root / "a.mp4")
    touch(root / "Z.mp3")
    touch(root / "sub" / "c.avi")

    first = [item.path.name for item in collect_inputs([root], rules).inputs]
    second = [item.path.name for item in collect_inputs([root], rules).inputs]

    assert first == second
    assert first == ["a.mp4", "b.mkv", "Z.mp3", "c.avi"]


def test_loose_files_deduplicate_and_report_unknown(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    clip = touch(tmp_path / "clip.mkv")
    text = touch(tmp_path / "readme.txt")

    result = collect_inputs([clip, clip, text, tmp_path / "nope.mp4"], rules)

    assert [item.path for item in result.inputs] == [clip.resolve()]
    assert result.inputs[0].origin is None
    assert result.ignored == 1
    joined = " ".join(result.messages)
    assert "readme.txt" in joined
    assert "not found" in joined.lower() or "Not found" in joined


def test_folder_and_loose_file_deduplicate_with_each_other(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Folder"
    clip = touch(root / "clip.mkv")

    result = collect_inputs([root, clip], rules)

    assert len(result.inputs) == 1
    assert result.inputs[0].origin == "Folder"


def test_output_folder_inside_dropped_folder_is_pruned(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Library"
    touch(root / "keep.mkv")
    out = root / "Converted"
    touch(out / "old-output.mp4")
    touch(root / "Nested" / "keep2.avi")

    result = collect_inputs([root], rules, output_dir=out)

    names = {item.path.name for item in result.inputs}
    assert names == {"keep.mkv", "keep2.avi"}
    assert "old-output.mp4" not in names


def test_dropping_output_folder_itself_is_skipped(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    out = tmp_path / "Out"
    touch(out / "old.mp4")

    result = collect_inputs([out], rules, output_dir=out)

    assert result.inputs == []
    assert any("output folder" in message for message in result.messages)


def test_dropping_folder_inside_output_folder_is_skipped(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    out = tmp_path / "Out"
    touch(out / "Sub" / "old.mp4")

    result = collect_inputs([out / "Sub"], rules, output_dir=out)

    assert result.inputs == []
    assert any("output folder" in message for message in result.messages)


def test_explicit_file_inside_output_folder_is_allowed(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    out = tmp_path / "Out"
    clip = touch(out / "clip.mp4")

    result = collect_inputs([clip], rules, output_dir=out)

    assert [item.path for item in result.inputs] == [clip.resolve()]


def test_empty_and_missing_folders_produce_messages(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    empty = tmp_path / "Empty"
    empty.mkdir()

    empty_result = collect_inputs([empty], rules)
    assert empty_result.inputs == []
    assert any("No supported media files" in message for message in empty_result.messages)

    missing_result = collect_inputs([tmp_path / "does-not-exist"], rules)
    assert missing_result.inputs == []
    assert any("Not found" in message for message in missing_result.messages)


def test_nested_folder_with_same_name_as_output_dir_is_kept(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Library" / "Converted"
    root.mkdir(parents=True)
    clip = touch(root / "clip.mkv")
    nested = touch(root / "Converted" / "nested.mkv")
    out = tmp_path / "Out" / "Converted"

    result = collect_inputs([root], rules, output_dir=out)

    assert {item.path for item in result.inputs} == {clip.resolve(), nested.resolve()}


def test_folder_with_only_nested_media_is_scanned(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Library"
    clip = touch(root / "Season 1" / "Disc 1" / "episode.mkv")

    result = collect_inputs([root], rules)

    assert [item.path for item in result.inputs] == [clip.resolve()]
    assert result.inputs[0].origin == "Library/Season 1/Disc 1"
    assert result.messages == []


def test_symlinked_subfolders_are_scanned_without_cycles(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Library"
    target = tmp_path / "External" / "Album"
    clip = touch(target / "track.flac")
    root.mkdir()
    try:
        os.symlink(target, root / "Linked", target_is_directory=True)
        # A link back to the root must not cause an endless walk.
        os.symlink(root, target / "Back", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    result = collect_inputs([root], rules)

    assert [item.path for item in result.inputs] == [clip.resolve()]
    assert result.messages == []


def test_symlink_to_output_folder_is_pruned(
    tmp_path: Path, rules: CompatibilityRules
) -> None:
    root = tmp_path / "Library"
    out = tmp_path / "Out"
    root.mkdir()
    touch(root / "keep.mkv")
    touch(out / "old.mp4")
    try:
        os.symlink(out, root / "Recent", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    result = collect_inputs([root], rules, output_dir=out)

    assert [item.path.name for item in result.inputs] == ["keep.mkv"]
