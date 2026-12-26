"""Persist the stereo's compatibility ticks and a few UI preferences.

Defaults always come from the blacklist file.  Saved ticks are only applied
when the blacklist fingerprint matches, so editing or upgrading the blacklist
starts fresh from the new defaults instead of silently keeping stale ticks.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Set

from .compatibility import CompatibilityRules
from .models import (
    DEFAULT_MAX_RESOLUTION,
    MediaKind,
    find_resolution_limit,
)

APP_DIR_NAME = "StereoFit"
CONFIG_DIR_ENV = "STEREOTFIT_CONFIG_DIR"


def default_config_dir() -> Path:
    """Return the per-user directory used for settings.json."""
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override).expanduser()

    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base).expanduser() / "stereofit"
    return Path.home() / ".config" / "stereofit"


def default_output_dir() -> Path:
    """Pick a sensible output folder for a first run."""
    home = Path.home()
    videos = home / "Videos"
    if videos.is_dir():
        return videos / "StereoFit"
    return home / "StereoFit"


@dataclass
class Preferences:
    compatible_video: Set[str] = field(default_factory=set)
    compatible_audio: Set[str] = field(default_factory=set)
    compatible_video_codecs: Set[str] = field(default_factory=set)
    compatible_audio_codecs: Set[str] = field(default_factory=set)
    audio_only: bool = False
    output_dir: Path = field(default_factory=default_output_dir)
    # Selected output containers (extensions without a dot).  Empty means the
    # blacklist's default target is used.
    target_video: str = ""
    target_audio: str = ""
    # Maximum output resolution preset (for example "1080p" or "720p").
    max_resolution: str = DEFAULT_MAX_RESOLUTION


class SettingsStore:
    """Tiny JSON settings file stored next to the user's other app config."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else default_config_dir() / "settings.json"

    def load(self) -> Dict[str, Any]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            return {}
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, data: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        os.replace(tmp, self.path)


def preferences_from_saved(
    saved: Mapping[str, Any],
    rules: CompatibilityRules,
    fallback_output_dir: Optional[Path] = None,
) -> Preferences:
    """Build live preferences from blacklist defaults plus optional saved state."""
    prefs = Preferences(
        compatible_video=set(rules.default_video_compatible),
        compatible_audio=set(rules.default_audio_compatible),
        compatible_video_codecs=set(rules.default_video_codecs_compatible),
        compatible_audio_codecs=set(rules.default_audio_codecs_compatible),
        audio_only=False,
        output_dir=Path(fallback_output_dir) if fallback_output_dir else default_output_dir(),
        target_video=rules.target_video,
        target_audio=rules.target_audio,
        max_resolution=DEFAULT_MAX_RESOLUTION,
    )

    if isinstance(saved.get("audio_only"), bool):
        # Audio-only is independent of the blacklist, so it is always restored.
        prefs.audio_only = saved["audio_only"]

    saved_limit = find_resolution_limit(saved.get("max_resolution")) if isinstance(
        saved.get("max_resolution"), str
    ) else None
    if saved_limit is not None:
        prefs.max_resolution = saved_limit.value

    raw_output = saved.get("output_dir")
    if isinstance(raw_output, str) and raw_output.strip():
        try:
            candidate = Path(raw_output).expanduser()
            if candidate.is_absolute():
                prefs.output_dir = candidate
        except (OSError, ValueError):
            pass

    if saved.get("blacklist_fingerprint") == rules.fingerprint:
        raw_video = saved.get("compatible_video")
        raw_audio = saved.get("compatible_audio")
        if isinstance(raw_video, list):
            prefs.compatible_video = {
                ext
                for ext in raw_video
                if isinstance(ext, str) and ext in rules.video_formats
            }
        if isinstance(raw_audio, list):
            prefs.compatible_audio = {
                ext
                for ext in raw_audio
                if isinstance(ext, str) and ext in rules.audio_formats
            }

        raw_video_codecs = saved.get("compatible_video_codecs")
        raw_audio_codecs = saved.get("compatible_audio_codecs")
        if isinstance(raw_video_codecs, list):
            prefs.compatible_video_codecs = {
                codec_id
                for codec_id in raw_video_codecs
                if isinstance(codec_id, str) and codec_id in rules.video_codecs
            } | set(rules.required_codecs_for(MediaKind.VIDEO))
        if isinstance(raw_audio_codecs, list):
            prefs.compatible_audio_codecs = {
                codec_id
                for codec_id in raw_audio_codecs
                if isinstance(codec_id, str) and codec_id in rules.audio_codecs
            } | set(rules.required_codecs_for(MediaKind.AUDIO))

    # Output formats must be selected in the compatible container lists.  Restore
    # a saved target only when it is ticked there; otherwise use the blacklist
    # default (which is always kept ticked as the locked output format).
    requested_video = saved.get("target_video")
    requested_audio = saved.get("target_audio")
    video_options = rules.output_formats_for(MediaKind.VIDEO, prefs.compatible_video)
    audio_options = rules.output_formats_for(MediaKind.AUDIO, prefs.compatible_audio)
    requested_video = (
        requested_video.strip().lower().lstrip(".")
        if isinstance(requested_video, str)
        else None
    )
    requested_audio = (
        requested_audio.strip().lower().lstrip(".")
        if isinstance(requested_audio, str)
        else None
    )
    prefs.target_video = (
        requested_video if requested_video in video_options else rules.target_video
    )
    prefs.target_audio = (
        requested_audio if requested_audio in audio_options else rules.target_audio
    )
    prefs.compatible_video.add(prefs.target_video)
    prefs.compatible_audio.add(prefs.target_audio)

    return prefs


def preferences_to_saved(prefs: Preferences, rules: CompatibilityRules) -> Dict[str, Any]:
    # An empty target means "not chosen yet" -> keep the blacklist default.
    target_video = (
        rules.resolve_output_target(
            MediaKind.VIDEO, prefs.target_video, prefs.compatible_video
        )
        if prefs.target_video
        else rules.target_video
    )
    target_audio = (
        rules.resolve_output_target(
            MediaKind.AUDIO, prefs.target_audio, prefs.compatible_audio
        )
        if prefs.target_audio
        else rules.target_audio
    )
    return {
        "version": 1,
        "blacklist_fingerprint": rules.fingerprint,
        "compatible_video": sorted(set(prefs.compatible_video) | {target_video}),
        "compatible_audio": sorted(set(prefs.compatible_audio) | {target_audio}),
        "compatible_video_codecs": sorted(
            set(prefs.compatible_video_codecs) | set(rules.required_codecs_for(MediaKind.VIDEO))
        ),
        "compatible_audio_codecs": sorted(
            set(prefs.compatible_audio_codecs) | set(rules.required_codecs_for(MediaKind.AUDIO))
        ),
        "audio_only": bool(prefs.audio_only),
        "output_dir": str(prefs.output_dir),
        "target_video": target_video,
        "target_audio": target_audio,
        "max_resolution": prefs.max_resolution,
    }


def load_preferences(
    store: SettingsStore,
    rules: CompatibilityRules,
    fallback_output_dir: Optional[Path] = None,
) -> Preferences:
    return preferences_from_saved(store.load(), rules, fallback_output_dir)


def save_preferences(
    store: SettingsStore, prefs: Preferences, rules: CompatibilityRules
) -> None:
    store.save(preferences_to_saved(prefs, rules))
