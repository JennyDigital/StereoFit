from __future__ import annotations

import json
from pathlib import Path

import pytest

from stereofit.compatibility import (
    BlacklistError,
    CompatibilityRules,
    default_blacklist_path,
)
from stereofit.models import MediaKind


def base_blacklist(**overrides):
    data = {
        "schema": 1,
        "target_video": "mp4",
        "target_audio": "mp3",
        "video_formats": ["mp4", "mkv", "avi"],
        "incompatible_video": ["mkv"],
        "audio_formats": ["mp3", "flac"],
        "incompatible_audio": ["flac"],
    }
    data.update(overrides)
    return data


def test_bundled_blacklist_is_loaded_from_package() -> None:
    path = default_blacklist_path()
    assert path.is_file()
    data = json.loads(path.read_text(encoding="utf-8"))

    rules = CompatibilityRules.load()

    assert rules.video_formats[0] == "mp4"
    assert rules.audio_formats[0] == "mp3"
    assert rules.target_video == "mp4"
    assert rules.target_audio == "mp3"
    # Everything listed in the blacklist defaults to unticked.
    assert rules.incompatible_video == frozenset(data["incompatible_video"])
    assert rules.incompatible_audio == frozenset(data["incompatible_audio"])
    assert "mkv" in rules.incompatible_video
    assert "avi" in rules.incompatible_video
    assert "flac" in rules.incompatible_audio
    # Formats absent from the blacklist start ticked.
    assert rules.default_video_compatible == frozenset({"mp4"})
    assert rules.default_audio_compatible == frozenset({"mp3", "wav"})
    assert "mp4" not in rules.incompatible_video
    assert "mp3" not in rules.incompatible_audio
    assert rules.blacklisted_count() == 42
    assert rules.source == str(path)
    assert len(rules.fingerprint) == 64


def test_from_dict_normalises_entries_and_adds_missing_formats() -> None:
    rules = CompatibilityRules.from_dict(
        base_blacklist(
            target_video=".MP4",
            video_formats=[" MKV ", "MP4", "mkv"],
            incompatible_video=["AVI", "mkv", "mkv"],
            audio_formats=["FLAC", "mp3"],
            incompatible_audio=[".FLAC"],
        )
    )
    assert rules.target_video == "mp4"
    assert rules.target_audio == "mp3"
    # Target first, then listed formats, then blacklisted-but-unlisted formats.
    assert rules.video_formats[:2] == ("mp4", "mkv")
    assert "avi" in rules.video_formats
    assert "flac" in rules.audio_formats
    assert "avi" in rules.incompatible_video
    assert rules.default_video_compatible == frozenset({"mp4"})
    assert rules.default_audio_compatible == frozenset({"mp3"})


def test_target_is_always_compatible_even_if_blacklisted() -> None:
    rules = CompatibilityRules.from_dict(
        base_blacklist(incompatible_video=["mp4", "mkv"], incompatible_audio=["mp3"])
    )
    assert "mp4" not in rules.incompatible_video
    assert "mp3" not in rules.incompatible_audio
    assert "mp4" in rules.default_video_compatible
    assert "mp3" in rules.default_audio_compatible


def test_kind_for_extension() -> None:
    rules = CompatibilityRules.from_dict(base_blacklist())
    assert rules.kind_for("mkv") is MediaKind.VIDEO
    assert rules.kind_for(".FLAC") is MediaKind.AUDIO
    assert rules.kind_for("txt") is None
    assert rules.kind_for("") is None
    assert rules.target_for(MediaKind.VIDEO) == "mp4"
    assert rules.target_for(MediaKind.AUDIO) == "mp3"


def test_fingerprint_changes_with_rules() -> None:
    a = CompatibilityRules.from_dict(base_blacklist())
    b = CompatibilityRules.from_dict(base_blacklist())
    c = CompatibilityRules.from_dict(base_blacklist(incompatible_video=["mkv", "avi"]))
    assert a.fingerprint == b.fingerprint
    assert a.fingerprint != c.fingerprint


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"schema": 2}, "unsupported blacklist schema"),
        ({"video_formats": "mp4"}, "must be a JSON list"),
        ({"video_formats": []}, "at least one extension"),
        ({"incompatible_video": [123]}, "extension strings"),
        ({"incompatible_video": ["../evil"]}, "not a valid extension"),
        ({"target_video": ""}, "not a valid extension"),
        ({"target_video": "mp3"}, "must be different"),
        ({"audio_formats": ["mp3", "mkv"]}, "both video and audio"),
    ],
)
def test_invalid_blacklist_values_raise_clear_errors(overrides, message) -> None:
    with pytest.raises(BlacklistError, match=message):
        CompatibilityRules.from_dict(base_blacklist(**overrides))


@pytest.mark.parametrize("key", ["target_video", "video_formats", "incompatible_audio"])
def test_missing_required_key_is_reported(key) -> None:
    data = base_blacklist()
    del data[key]
    with pytest.raises(BlacklistError, match=f'missing required key.*{key}'):
        CompatibilityRules.from_dict(data)


def test_load_reports_missing_file_and_bad_json(tmp_path: Path) -> None:
    with pytest.raises(BlacklistError, match="Could not read blacklist file"):
        CompatibilityRules.load(tmp_path / "missing.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(BlacklistError, match="not valid JSON"):
        CompatibilityRules.load(bad)

    non_object = tmp_path / "list.json"
    non_object.write_text("[]", encoding="utf-8")
    with pytest.raises(BlacklistError, match="must be a JSON object"):
        CompatibilityRules.load(non_object)


def test_load_custom_file(tmp_path: Path) -> None:
    path = tmp_path / "custom-blacklist.json"
    path.write_text(json.dumps(base_blacklist(target_video="mov")), encoding="utf-8")
    rules = CompatibilityRules.load(path)
    assert rules.source == str(path)
    assert rules.target_video == "mov"
    assert rules.video_formats[0] == "mov"
    assert "mov" in rules.default_video_compatible
    assert "mov" not in rules.incompatible_video


def test_to_dict_round_trip() -> None:
    rules = CompatibilityRules.load()
    clone = CompatibilityRules.from_dict(rules.to_dict())
    assert clone == rules
    assert clone.fingerprint == rules.fingerprint
