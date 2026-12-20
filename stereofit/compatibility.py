"""Compatibility rules loaded from the shipped blacklist file.

The blacklist describes which media extensions are known to be incompatible
with the target stereo.  Extensions that are not blacklisted start out ticked
("compatible") and are copied unchanged; blacklisted extensions start unticked
and are converted.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

from .models import MediaKind

_EXT_RE = re.compile(r"^[a-z0-9][a-z0-9+_-]*$")
_REQUIRED_KEYS = (
    "target_video",
    "target_audio",
    "video_formats",
    "incompatible_video",
    "audio_formats",
    "incompatible_audio",
)


class BlacklistError(ValueError):
    """Raised when a blacklist file cannot be read or fails validation."""


def default_blacklist_path() -> Path:
    """Return the path of the blacklist bundled with the package."""
    return Path(__file__).resolve().parent / "data" / "blacklist.json"


def _normalise_extension(value: Any, label: str, source: str) -> str:
    if not isinstance(value, str):
        raise BlacklistError(
            f'{source}: "{label}" must contain only extension strings, got {value!r}.'
        )
    ext = value.strip().lower().lstrip(".")
    if not ext or not _EXT_RE.match(ext):
        raise BlacklistError(
            f'{source}: "{value}" in "{label}" is not a valid extension '
            "(use lowercase letters and digits, for example \"mkv\")."
        )
    return ext


def _normalise_list(
    data: Mapping[str, Any], key: str, source: str, *, allow_empty: bool = True
) -> Tuple[str, ...]:
    if key not in data:
        raise BlacklistError(f'{source}: missing required key "{key}".')
    raw = data[key]
    if not isinstance(raw, list):
        raise BlacklistError(f'{source}: "{key}" must be a JSON list of extensions.')
    values = []
    seen = set()
    for item in raw:
        try:
            ext = _normalise_extension(item, key, source)
        except BlacklistError:
            raise
        if ext not in seen:
            seen.add(ext)
            values.append(ext)
    if not allow_empty and not values:
        raise BlacklistError(f'{source}: "{key}" must contain at least one extension.')
    return tuple(values)


def _normalise_target(data: Mapping[str, Any], key: str, source: str) -> str:
    if key not in data:
        raise BlacklistError(f'{source}: missing required key "{key}".')
    return _normalise_extension(data[key], key, source)


@dataclass(frozen=True)
class CompatibilityRules:
    """Known media formats, their default compatibility and output targets."""

    video_formats: Tuple[str, ...]
    incompatible_video: FrozenSet[str]
    audio_formats: Tuple[str, ...]
    incompatible_audio: FrozenSet[str]
    target_video: str = "mp4"
    target_audio: str = "mp3"
    source: str = field(default="", compare=False)
    fingerprint: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        # Targets are always valid output formats and can never be blacklisted.
        object.__setattr__(
            self, "incompatible_video", frozenset(self.incompatible_video) - {self.target_video}
        )
        object.__setattr__(
            self, "incompatible_audio", frozenset(self.incompatible_audio) - {self.target_audio}
        )
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", self._compute_fingerprint())

    def _compute_fingerprint(self) -> str:
        payload = {
            "target_video": self.target_video,
            "target_audio": self.target_audio,
            "video_formats": list(self.video_formats),
            "incompatible_video": sorted(self.incompatible_video),
            "audio_formats": list(self.audio_formats),
            "incompatible_audio": sorted(self.incompatible_audio),
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, path: Optional[Path] = None) -> "CompatibilityRules":
        """Load and validate a blacklist JSON file.

        If *path* is omitted the bundled blacklist is used.
        """
        blacklist_path = Path(path) if path is not None else default_blacklist_path()
        try:
            text = blacklist_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise BlacklistError(
                f"Could not read blacklist file {blacklist_path}: {exc.strerror or exc}"
            ) from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BlacklistError(
                f"Blacklist file {blacklist_path} is not valid JSON "
                f"(line {exc.lineno}, column {exc.colno}: {exc.msg})."
            ) from exc
        return cls.from_dict(data, source=str(blacklist_path))

    @classmethod
    def from_dict(
        cls, data: Any, source: str = "<blacklist>"
    ) -> "CompatibilityRules":
        """Build rules from an already-parsed blacklist mapping."""
        if not isinstance(data, dict):
            raise BlacklistError(f"{source}: the blacklist must be a JSON object.")
        schema = data.get("schema", 1)
        if schema != 1:
            raise BlacklistError(
                f"{source}: unsupported blacklist schema {schema!r}; expected 1."
            )
        missing = [key for key in _REQUIRED_KEYS if key not in data]
        if missing:
            keys = ", ".join(f'"{key}"' for key in missing)
            raise BlacklistError(f"{source}: missing required key(s): {keys}.")

        target_video = _normalise_target(data, "target_video", source)
        target_audio = _normalise_target(data, "target_audio", source)
        video_formats = _normalise_list(
            data, "video_formats", source, allow_empty=False
        )
        audio_formats = _normalise_list(
            data, "audio_formats", source, allow_empty=False
        )
        incompatible_video = set(
            _normalise_list(data, "incompatible_video", source)
        )
        incompatible_audio = set(
            _normalise_list(data, "incompatible_audio", source)
        )

        # A sensible extension is kept usable: targets and blacklisted entries
        # are added to the format lists if the author forgot to list them there.
        video_formats = tuple(
            dict.fromkeys((target_video,) + video_formats + tuple(sorted(incompatible_video)))
        )
        audio_formats = tuple(
            dict.fromkeys((target_audio,) + audio_formats + tuple(sorted(incompatible_audio)))
        )

        if target_video == target_audio:
            raise BlacklistError(
                f"{source}: target_video and target_audio must be different extensions."
            )
        overlap = set(video_formats) & set(audio_formats)
        if overlap:
            sample = ", ".join(sorted(overlap))
            raise BlacklistError(
                f"{source}: these extensions appear in both video and audio lists: {sample}."
            )

        return cls(
            video_formats=video_formats,
            incompatible_video=frozenset(incompatible_video),
            audio_formats=audio_formats,
            incompatible_audio=frozenset(incompatible_audio),
            target_video=target_video,
            target_audio=target_audio,
            source=source,
        )

    # ------------------------------------------------------------------ queries
    def formats_for(self, kind: MediaKind) -> Tuple[str, ...]:
        return self.video_formats if kind is MediaKind.VIDEO else self.audio_formats

    def default_compatible(self, kind: MediaKind) -> FrozenSet[str]:
        """Formats ticked by default (everything not blacklisted, plus target)."""
        if kind is MediaKind.VIDEO:
            return frozenset(
                (set(self.video_formats) - set(self.incompatible_video))
                | {self.target_video}
            )
        return frozenset(
            (set(self.audio_formats) - set(self.incompatible_audio))
            | {self.target_audio}
        )

    @property
    def default_video_compatible(self) -> FrozenSet[str]:
        return self.default_compatible(MediaKind.VIDEO)

    @property
    def default_audio_compatible(self) -> FrozenSet[str]:
        return self.default_compatible(MediaKind.AUDIO)

    def all_formats(self) -> FrozenSet[str]:
        return frozenset(self.video_formats) | frozenset(self.audio_formats)

    def kind_for(self, ext: str) -> Optional[MediaKind]:
        """Return VIDEO or AUDIO for a normalised extension, or None."""
        normalised = ext.lower().lstrip(".")
        if normalised in self.video_formats:
            return MediaKind.VIDEO
        if normalised in self.audio_formats:
            return MediaKind.AUDIO
        return None

    def target_for(self, kind: MediaKind) -> str:
        return self.target_video if kind is MediaKind.VIDEO else self.target_audio

    def blacklisted_count(self) -> int:
        return len(self.incompatible_video) + len(self.incompatible_audio)

    def summary(self) -> str:
        return (
            f"{len(self.video_formats)} video and {len(self.audio_formats)} audio formats known; "
            f"{self.blacklisted_count()} start unticked."
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": 1,
            "target_video": self.target_video,
            "target_audio": self.target_audio,
            "video_formats": list(self.video_formats),
            "incompatible_video": sorted(self.incompatible_video),
            "audio_formats": list(self.audio_formats),
            "incompatible_audio": sorted(self.incompatible_audio),
        }
