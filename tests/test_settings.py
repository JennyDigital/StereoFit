from __future__ import annotations

import json
from pathlib import Path

from stereofit.compatibility import CompatibilityRules
from stereofit.settings import (
    CONFIG_DIR_ENV,
    Preferences,
    SettingsStore,
    default_config_dir,
    default_output_dir,
    load_preferences,
    preferences_from_saved,
    preferences_to_saved,
    save_preferences,
)


def test_defaults_come_from_blacklist(rules: CompatibilityRules, tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    prefs = load_preferences(store, rules, fallback_output_dir=tmp_path / "Out")

    assert prefs.compatible_video == set(rules.default_video_compatible) == {"mp4"}
    assert prefs.compatible_audio == {"mp3", "wav"}
    assert prefs.compatible_video_codecs == {"h264"}
    assert prefs.compatible_audio_codecs == {"aac", "mp3", "pcm"}
    assert prefs.audio_only is False
    assert prefs.output_dir == tmp_path / "Out"


def test_round_trip_saves_ticks_flags_and_output(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    store = SettingsStore(tmp_path / "config" / "settings.json")
    prefs = Preferences(
        compatible_video={"mp4", "mkv"},
        compatible_audio={"mp3", "wav", "flac"},
        compatible_video_codecs={"h264", "hevc"},
        compatible_audio_codecs={"aac", "mp3", "flac"},
        audio_only=True,
        output_dir=tmp_path / "USB Stick",
    )
    save_preferences(store, prefs, rules)

    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw["blacklist_fingerprint"] == rules.fingerprint
    assert raw["compatible_video"] == ["mkv", "mp4"]
    assert raw["compatible_audio"] == ["flac", "mp3", "wav"]
    assert raw["compatible_video_codecs"] == ["h264", "hevc"]
    assert raw["compatible_audio_codecs"] == ["aac", "flac", "mp3"]
    assert raw["audio_only"] is True
    assert raw["output_dir"] == str(tmp_path / "USB Stick")

    loaded = load_preferences(store, rules)
    assert loaded.compatible_video == {"mp4", "mkv"}
    assert loaded.compatible_audio == {"mp3", "wav", "flac"}
    assert loaded.compatible_video_codecs == {"h264", "hevc"}
    assert loaded.compatible_audio_codecs == {"aac", "mp3", "flac"}
    assert loaded.audio_only is True
    assert loaded.output_dir == tmp_path / "USB Stick"


def test_changed_blacklist_resets_ticks_but_keeps_other_preferences(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    saved = {
        "blacklist_fingerprint": "outdated-fingerprint",
        "compatible_video": ["mp4", "mkv", "not-a-format"],
        "compatible_audio": ["mp3", "wav", "flac"],
        "compatible_video_codecs": ["h264", "hevc"],
        "compatible_audio_codecs": ["aac", "mp3", "flac"],
        "audio_only": True,
        "output_dir": str(tmp_path / "Out"),
    }
    prefs = preferences_from_saved(saved, rules)

    assert prefs.compatible_video == {"mp4"}
    assert prefs.compatible_audio == {"mp3", "wav"}
    assert prefs.compatible_video_codecs == {"h264"}
    assert prefs.compatible_audio_codecs == {"aac", "mp3", "pcm"}
    assert prefs.audio_only is True
    assert prefs.output_dir == tmp_path / "Out"


def test_matching_fingerprint_filters_unknown_and_always_includes_targets(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    saved = {
        "blacklist_fingerprint": rules.fingerprint,
        "compatible_video": ["mkv", "bogus", 42],
        "compatible_audio": ["flac"],
        "compatible_video_codecs": ["hevc", "bogus", 42],
        "compatible_audio_codecs": ["flac", "bogus"],
        "audio_only": "yes",  # not a bool -> ignored
        "output_dir": "relative/path",  # not absolute -> ignored
    }
    prefs = preferences_from_saved(saved, rules, fallback_output_dir=tmp_path / "Fallback")

    assert prefs.compatible_video == {"mp4", "mkv"}
    assert prefs.compatible_audio == {"mp3", "flac"}
    assert prefs.compatible_video_codecs == {"h264", "hevc"}
    assert prefs.compatible_audio_codecs == {"aac", "mp3", "flac"}
    assert prefs.audio_only is False
    assert prefs.output_dir == tmp_path / "Fallback"


def test_corrupt_or_non_object_settings_are_ignored(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.path.write_text("{broken json", encoding="utf-8")
    assert store.load() == {}
    store.path.write_text('["not", "an", "object"]', encoding="utf-8")
    assert store.load() == {}
    assert store.load() == {}


def test_to_saved_always_includes_targets(rules: CompatibilityRules, tmp_path: Path) -> None:
    prefs = Preferences(
        compatible_video=set(),
        compatible_audio={"wav"},
        audio_only=False,
        output_dir=tmp_path,
    )
    raw = preferences_to_saved(prefs, rules)
    assert raw["compatible_video"] == ["mp4"]
    assert raw["compatible_audio"] == ["mp3", "wav"]
    assert raw["compatible_video_codecs"] == ["h264"]
    assert raw["compatible_audio_codecs"] == ["aac", "mp3"]


def test_config_dir_env_override_and_defaults(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "custom"))
    assert default_config_dir() == tmp_path / "custom"
    monkeypatch.delenv(CONFIG_DIR_ENV)
    if not any(__import__("sys").platform.startswith(p) for p in ("win", "darwin")):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        assert default_config_dir() == tmp_path / "xdg" / "stereofit"
    out = default_output_dir()
    assert out.name == "StereoFit"
    assert out.is_absolute()


def test_saved_output_formats_are_restored_only_when_selected_compatible(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    prefs = Preferences(
        compatible_video={"mp4"},
        compatible_audio={"mp3", "wav"},
        compatible_video_codecs={"h264"},
        compatible_audio_codecs={"aac", "mp3", "pcm"},
        target_video="mp4",
        target_audio="wav",
        output_dir=tmp_path / "Out",
    )
    save_preferences(store, prefs, rules)
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw["target_video"] == "mp4"
    assert raw["target_audio"] == "wav"

    loaded = load_preferences(store, rules)
    assert loaded.target_video == "mp4"
    assert loaded.target_audio == "wav"
    assert "wav" in loaded.compatible_audio

    # A saved output format that is not ticked in the compatible container
    # list is ignored and falls back to the default target.
    saved = store.load()
    saved["target_audio"] = "flac"
    saved["target_video"] = "mkv"
    fallback = preferences_from_saved(saved, rules)
    assert fallback.target_audio == "mp3"
    assert fallback.target_video == "mp4"

    # Once the user ticks those formats as compatible, they can be restored.
    saved["compatible_audio"].append("flac")
    saved["compatible_video"].append("mkv")
    selected = preferences_from_saved(saved, rules)
    assert selected.target_audio == "flac"
    assert selected.target_video == "mkv"

    # Missing target keys keep the blacklist defaults.
    defaults = preferences_from_saved({}, rules)
    assert defaults.target_video == "mp4"
    assert defaults.target_audio == "mp3"


def test_max_resolution_defaults_round_trips_and_validates(
    rules: CompatibilityRules, tmp_path: Path
) -> None:
    default = preferences_from_saved({}, rules)
    assert default.max_resolution == "1080p"
    assert preferences_to_saved(default, rules)["max_resolution"] == "1080p"

    store = SettingsStore(tmp_path / "settings.json")
    prefs = preferences_from_saved({}, rules)
    prefs.max_resolution = "720p"
    save_preferences(store, prefs, rules)
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw["max_resolution"] == "720p"
    assert load_preferences(store, rules).max_resolution == "720p"

    # Saved values are normalised, invalid values fall back, and the choice
    # survives a blacklist fingerprint mismatch like the other display flags.
    assert preferences_from_saved({"max_resolution": " 480P "}, rules).max_resolution == "480p"
    assert preferences_from_saved({"max_resolution": "No limit"}, rules).max_resolution == "none"
    assert preferences_from_saved({"max_resolution": "none"}, rules).max_resolution == "none"
    assert preferences_from_saved({"max_resolution": "4k"}, rules).max_resolution == "1080p"
    assert preferences_from_saved(
        {"blacklist_fingerprint": "old", "max_resolution": "720p"}, rules
    ).max_resolution == "720p"
