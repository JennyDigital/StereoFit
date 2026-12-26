from __future__ import annotations

import json
from pathlib import Path

import pytest

from stereofit.codecs import known_codec_ids, required_codecs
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
        "video_codecs": ["h264", "hevc"],
        "incompatible_video_codecs": ["hevc"],
        "audio_codecs": ["aac", "mp3", "pcm", "flac"],
        "incompatible_audio_codecs": ["flac"],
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
    # Everything listed in the format blacklists defaults to unticked.
    assert rules.incompatible_video == frozenset(data["incompatible_video"])
    assert rules.incompatible_audio == frozenset(data["incompatible_audio"])
    assert "mkv" in rules.incompatible_video
    assert "avi" in rules.incompatible_video
    assert "flac" in rules.incompatible_audio
    # Formats absent from the format blacklists start ticked.
    assert rules.default_video_compatible == frozenset({"mp4"})
    assert rules.default_audio_compatible == frozenset({"mp3", "wav"})
    assert "mp4" not in rules.incompatible_video
    assert "mp3" not in rules.incompatible_audio

    # Codec blacklists are loaded as well.
    assert rules.video_codecs[0] == "h264"
    assert rules.audio_codecs[:3] == ("aac", "mp3", "pcm")
    assert rules.incompatible_video_codecs == frozenset(data["incompatible_video_codecs"])
    assert rules.incompatible_audio_codecs == frozenset(data["incompatible_audio_codecs"])
    assert "h264" not in rules.incompatible_video_codecs
    assert {"aac", "mp3"}.isdisjoint(rules.incompatible_audio_codecs)
    assert "pcm" not in rules.incompatible_audio_codecs
    assert "hevc" in rules.incompatible_video_codecs
    assert "ac3" in rules.incompatible_audio_codecs
    # Only H.264 passes video encoding checks by default; AAC, MP3 and PCM
    # (needed for MP4 and WAV pass-through) pass audio checks.
    assert rules.default_video_codecs_compatible == frozenset({"h264"})
    assert rules.default_audio_codecs_compatible == frozenset({"aac", "mp3", "pcm"})

    # 42 formats + 12 video codecs + 10 audio codecs start unticked.
    assert len(rules.video_codecs) == 13
    assert len(rules.audio_codecs) == 13
    assert len(rules.incompatible_video_codecs) == 12
    assert len(rules.incompatible_audio_codecs) == 10
    assert rules.blacklisted_count() == 64
    assert (
        rules.unticked_count(
            rules.default_video_compatible,
            rules.default_audio_compatible,
            rules.default_video_codecs_compatible,
            rules.default_audio_codecs_compatible,
        )
        == 64
    )
    # Locked targets and required output codecs stay ticked even with empty sets.
    assert rules.unticked_count(set(), set(), set(), set()) == 66
    assert rules.unticked_count(rules.video_formats, rules.audio_formats, rules.video_codecs, rules.audio_codecs) == 0
    assert rules.unticked_count({"mp4", "mkv"}, {"mp3", "wav", "flac"}, {"h264", "hevc"}, {"aac", "mp3", "pcm", "flac"}) == 60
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
            video_codecs=["HEVC", "h264", "hevc"],
            incompatible_video_codecs=["HEVC", "MPEG4"],
            audio_codecs=["FLAC", "AAC", "MP3"],
            incompatible_audio_codecs=[" FLAC ", "flac"],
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
    # Codec ids are normalised; blacklisted and required ids join the known list.
    assert rules.video_codecs[:2] == ("hevc", "h264")
    assert "mpeg4" in rules.video_codecs
    assert "mpeg4" in rules.incompatible_video_codecs
    assert rules.audio_codecs[:2] == ("flac", "aac")
    assert "mp3" in rules.audio_codecs
    assert "pcm" not in rules.audio_codecs  # was not listed, blacklisted or required
    assert rules.incompatible_audio_codecs == frozenset({"flac"})
    assert rules.default_video_codecs_compatible == frozenset({"h264"})
    assert rules.default_audio_codecs_compatible == frozenset({"aac", "mp3"})


def test_codec_lists_default_when_missing_from_direct_construction() -> None:
    rules = CompatibilityRules(
        video_formats=("mp4", "mkv"),
        incompatible_video=frozenset({"mkv"}),
        audio_formats=("mp3", "flac"),
        incompatible_audio=frozenset({"flac"}),
    )
    assert rules.video_codecs == known_codec_ids(MediaKind.VIDEO)
    assert rules.audio_codecs == known_codec_ids(MediaKind.AUDIO)
    assert rules.incompatible_video_codecs == frozenset()
    assert rules.incompatible_audio_codecs == frozenset()
    assert rules.required_codecs_for(MediaKind.VIDEO) == frozenset(required_codecs(MediaKind.VIDEO))


def test_target_and_required_codecs_are_always_compatible() -> None:
    rules = CompatibilityRules.from_dict(
        base_blacklist(
            incompatible_video=["mp4", "mkv"],
            incompatible_audio=["mp3"],
            incompatible_video_codecs=["h264", "hevc"],
            incompatible_audio_codecs=["aac", "mp3", "flac"],
        )
    )
    assert "mp4" not in rules.incompatible_video
    assert "mp3" not in rules.incompatible_audio
    assert "h264" not in rules.incompatible_video_codecs
    assert "aac" not in rules.incompatible_audio_codecs
    assert "mp3" not in rules.incompatible_audio_codecs
    assert "mp4" in rules.default_video_compatible
    assert "mp3" in rules.default_audio_compatible
    assert "h264" in rules.default_video_codecs_compatible
    assert {"aac", "mp3"} <= rules.default_audio_codecs_compatible
    assert rules.is_required_codec(MediaKind.VIDEO, "h264")
    assert not rules.is_required_codec(MediaKind.VIDEO, "hevc")
    assert rules.is_required_codec(MediaKind.AUDIO, "aac")
    assert rules.is_required_codec(MediaKind.AUDIO, "mp3")
    assert not rules.is_required_codec(MediaKind.AUDIO, "pcm")


def test_kind_and_codec_queries() -> None:
    rules = CompatibilityRules.from_dict(base_blacklist())
    assert rules.kind_for("mkv") is MediaKind.VIDEO
    assert rules.kind_for(".FLAC") is MediaKind.AUDIO
    assert rules.kind_for("txt") is None
    assert rules.kind_for("") is None
    assert rules.target_for(MediaKind.VIDEO) == "mp4"
    assert rules.target_for(MediaKind.AUDIO) == "mp3"
    assert rules.codecs_for(MediaKind.VIDEO) == ("h264", "hevc")
    assert rules.codecs_for(MediaKind.AUDIO) == ("aac", "mp3", "pcm", "flac")
    specs = rules.codec_specs(MediaKind.VIDEO)
    assert [spec.id for spec in specs] == ["h264", "hevc"]
    assert specs[1].label == "H.265 / HEVC"
    assert rules.codec_specs(MediaKind.AUDIO)[0].label == "AAC"


def test_with_compatible_exports_ticks_and_targets_as_blacklist() -> None:
    rules = CompatibilityRules.from_dict(base_blacklist())
    exported = rules.with_compatible(
        compatible_video={"mp4", "avi"},
        compatible_audio={"mp3", "flac"},
        compatible_video_codecs={"h264", "hevc"},
        compatible_audio_codecs={"aac", "mp3", "flac"},
        target_video="mp4",
        target_audio="flac",
    )
    payload = exported.to_dict()
    assert payload["target_video"] == "mp4"
    assert payload["target_audio"] == "flac"
    assert payload["incompatible_video"] == ["mkv"]
    assert payload["incompatible_audio"] == []
    assert payload["incompatible_video_codecs"] == []
    assert payload["incompatible_audio_codecs"] == ["pcm"]

    reloaded = CompatibilityRules.from_dict(payload)
    assert reloaded.default_video_compatible == {"mp4", "avi"}
    assert reloaded.default_audio_compatible == {"mp3", "flac"}
    assert reloaded.default_video_codecs_compatible == {"h264", "hevc"}
    assert reloaded.default_audio_codecs_compatible == {"aac", "mp3", "flac"}
    assert reloaded.target_video == "mp4"
    assert reloaded.target_audio == "flac"


def test_fingerprint_changes_with_format_or_codec_rules() -> None:
    a = CompatibilityRules.from_dict(base_blacklist())
    b = CompatibilityRules.from_dict(base_blacklist())
    c = CompatibilityRules.from_dict(base_blacklist(incompatible_video=["mkv", "avi"]))
    d = CompatibilityRules.from_dict(
        base_blacklist(incompatible_video_codecs=["hevc", "mpeg4"])
    )
    e = CompatibilityRules.from_dict(
        base_blacklist(incompatible_audio_codecs=["flac", "opus"])
    )
    assert a.fingerprint == b.fingerprint
    assert a.fingerprint != c.fingerprint
    assert a.fingerprint != d.fingerprint
    assert a.fingerprint != e.fingerprint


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
        ({"video_codecs": "h264"}, "must be a JSON list of codec ids"),
        ({"video_codecs": []}, "at least one codec id"),
        ({"video_codecs": ["vp99"]}, "not a known video codec"),
        ({"incompatible_video_codecs": ["h265"]}, "not a known video codec"),
        ({"audio_codecs": ["pcm_s16le"]}, "not a known audio codec"),
        ({"incompatible_audio_codecs": ["aac", 5]}, "codec id strings"),
    ],
)
def test_invalid_blacklist_values_raise_clear_errors(overrides, message) -> None:
    with pytest.raises(BlacklistError, match=message):
        CompatibilityRules.from_dict(base_blacklist(**overrides))


@pytest.mark.parametrize(
    "key",
    [
        "target_video",
        "video_formats",
        "incompatible_audio",
        "video_codecs",
        "incompatible_video_codecs",
        "audio_codecs",
        "incompatible_audio_codecs",
    ],
)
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
    path.write_text(
        json.dumps(
            base_blacklist(
                target_video="mov",
                video_codecs=["hevc"],
                incompatible_video_codecs=["hevc"],
            )
        ),
        encoding="utf-8",
    )
    rules = CompatibilityRules.load(path)
    assert rules.source == str(path)
    assert rules.target_video == "mov"
    assert rules.video_formats[0] == "mov"
    assert "mov" in rules.default_video_compatible
    assert "mov" not in rules.incompatible_video
    # H.264 is added automatically because it is the required video encoding.
    assert rules.video_codecs == ("hevc", "h264")
    assert rules.default_video_codecs_compatible == frozenset({"h264"})


def test_to_dict_round_trip() -> None:
    rules = CompatibilityRules.load()
    clone = CompatibilityRules.from_dict(rules.to_dict())
    assert clone == rules
    assert clone.fingerprint == rules.fingerprint


def test_output_formats_follow_the_selected_compatible_containers() -> None:
    rules = CompatibilityRules.load()

    assert rules.target_for(MediaKind.VIDEO) == "mp4"
    assert rules.target_for(MediaKind.AUDIO) == "mp3"
    # With no explicit selection, blacklist defaults give the existing targets
    # plus the other formats ticked by default (WAV).
    assert rules.output_formats_for(MediaKind.VIDEO) == ("mp4",)
    assert rules.output_formats_for(MediaKind.AUDIO) == ("mp3", "wav")
    assert rules.resolve_output_target(MediaKind.VIDEO, "mkv") == "mp4"
    assert rules.resolve_output_target(MediaKind.AUDIO, "flac") == "mp3"
    assert rules.resolve_output_target(MediaKind.AUDIO, ".WAV") == "wav"
    assert rules.resolve_output_target(MediaKind.VIDEO, None) == "mp4"

    # The options are whatever is ticked in the compatible drop-down lists,
    # including formats that are blacklisted by default once the user ticks
    # them as compatible.
    assert rules.output_formats_for(
        MediaKind.VIDEO, {"mp4", "mkv", "mov"}
    ) == ("mp4", "mkv", "mov")
    assert rules.output_formats_for(
        MediaKind.AUDIO, {"mp3", "wav", "flac"}
    ) == ("mp3", "wav", "flac")
    assert rules.resolve_output_target(
        MediaKind.VIDEO, "mkv", {"mp4", "mkv"}
    ) == "mkv"
    assert rules.resolve_output_target(
        MediaKind.VIDEO, "avi", {"mp4", "mkv"}
    ) == "mp4"
    assert rules.resolve_output_target(
        MediaKind.AUDIO, "flac", {"mp3", "wav", "flac"}
    ) == "flac"
    assert rules.resolve_output_target(
        MediaKind.AUDIO, "ogg", {"mp3", "wav"}
    ) == "mp3"
    # If the default target itself is not ticked, fall back to a ticked one.
    assert rules.resolve_output_target(MediaKind.VIDEO, None, {"mkv", "avi"}) == "mkv"

    # A custom blacklist works the same way: selected containers, not the
    # file's incompatible_* list, decide the available outputs.
    custom = CompatibilityRules.from_dict(
        base_blacklist(
            video_formats=["mp4", "mkv", "mov"],
            incompatible_video=["mov"],
        )
    )
    assert custom.output_formats_for(MediaKind.VIDEO) == ("mp4", "mkv")
    assert custom.output_formats_for(MediaKind.VIDEO, {"mp4", "mov"}) == ("mp4", "mov")
    assert custom.resolve_output_target(MediaKind.VIDEO, "MKV") == "mkv"
    assert custom.resolve_output_target(MediaKind.VIDEO, "mov") == "mp4"
