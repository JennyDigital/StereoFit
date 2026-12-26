"""Compatibility rules loaded from the shipped blacklist file.

Compatibility has two layers: the container extension (MP4, MKV, ...) and the
actual encodings inside (H.264, HEVC, AAC, AC-3, ...).  The blacklist lists
known containers and codec families; anything not blacklisted starts ticked
("compatible") and can be copied unchanged.  Blacklisted entries start unticked
and cause a file to be converted.  Output-required codecs (H.264, AAC and MP3)
are always ticked.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional, Tuple

from .codecs import (
    codec_specs_for,
    known_codec_ids,
    required_codecs,
)
from .models import MediaKind

_EXT_RE = re.compile(r"^[a-z0-9][a-z0-9+_-]*$")
_REQUIRED_KEYS = (
    "target_video",
    "target_audio",
    "video_formats",
    "incompatible_video",
    "audio_formats",
    "incompatible_audio",
    "video_codecs",
    "incompatible_video_codecs",
    "audio_codecs",
    "incompatible_audio_codecs",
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
        ext = _normalise_extension(item, key, source)
        if ext not in seen:
            seen.add(ext)
            values.append(ext)
    if not allow_empty and not values:
        raise BlacklistError(f'{source}: "{key}" must contain at least one extension.')
    return tuple(values)


def _normalise_codec_list(
    data: Mapping[str, Any],
    key: str,
    source: str,
    kind: MediaKind,
    *,
    allow_empty: bool = True,
) -> Tuple[str, ...]:
    if key not in data:
        raise BlacklistError(f'{source}: missing required key "{key}".')
    raw = data[key]
    if not isinstance(raw, list):
        raise BlacklistError(f'{source}: "{key}" must be a JSON list of codec ids.')
    known = known_codec_ids(kind)
    known_set = set(known)
    values = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            raise BlacklistError(
                f'{source}: "{key}" must contain only codec id strings, got {item!r}.'
            )
        codec_id = item.strip().lower()
        if codec_id not in known_set:
            sample = ", ".join(known)
            raise BlacklistError(
                f'{source}: "{item}" in "{key}" is not a known {kind.value} codec '
                f"(known: {sample})."
            )
        if codec_id not in seen:
            seen.add(codec_id)
            values.append(codec_id)
    if not allow_empty and not values:
        raise BlacklistError(f'{source}: "{key}" must contain at least one codec id.')
    return tuple(values)


def _normalise_target(data: Mapping[str, Any], key: str, source: str) -> str:
    if key not in data:
        raise BlacklistError(f'{source}: missing required key "{key}".')
    return _normalise_extension(data[key], key, source)


@dataclass(frozen=True)
class CompatibilityRules:
    """Known containers and codec families, their defaults and output targets."""

    video_formats: Tuple[str, ...]
    incompatible_video: FrozenSet[str]
    audio_formats: Tuple[str, ...]
    incompatible_audio: FrozenSet[str]
    target_video: str = "mp4"
    target_audio: str = "mp3"
    video_codecs: Tuple[str, ...] = ()
    incompatible_video_codecs: FrozenSet[str] = frozenset()
    audio_codecs: Tuple[str, ...] = ()
    incompatible_audio_codecs: FrozenSet[str] = frozenset()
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

        # Direct construction without codec lists defaults to all known codecs.
        if not self.video_codecs:
            object.__setattr__(self, "video_codecs", known_codec_ids(MediaKind.VIDEO))
        if not self.audio_codecs:
            object.__setattr__(self, "audio_codecs", known_codec_ids(MediaKind.AUDIO))
        object.__setattr__(
            self,
            "incompatible_video_codecs",
            frozenset(self.incompatible_video_codecs)
            - set(required_codecs(MediaKind.VIDEO)),
        )
        object.__setattr__(
            self,
            "incompatible_audio_codecs",
            frozenset(self.incompatible_audio_codecs)
            - set(required_codecs(MediaKind.AUDIO)),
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
            "video_codecs": list(self.video_codecs),
            "incompatible_video_codecs": sorted(self.incompatible_video_codecs),
            "audio_codecs": list(self.audio_codecs),
            "incompatible_audio_codecs": sorted(self.incompatible_audio_codecs),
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

        # ---- codec families ----
        video_codecs = _normalise_codec_list(
            data, "video_codecs", source, MediaKind.VIDEO, allow_empty=False
        )
        incompatible_video_codecs = set(
            _normalise_codec_list(
                data, "incompatible_video_codecs", source, MediaKind.VIDEO
            )
        )
        audio_codecs = _normalise_codec_list(
            data, "audio_codecs", source, MediaKind.AUDIO, allow_empty=False
        )
        incompatible_audio_codecs = set(
            _normalise_codec_list(
                data, "incompatible_audio_codecs", source, MediaKind.AUDIO
            )
        )

        # Keep blacklisted codec ids and required output codecs in the known
        # lists even if the author forgot to repeat them there.
        video_codecs = tuple(
            dict.fromkeys(
                video_codecs
                + tuple(sorted(incompatible_video_codecs))
                + required_codecs(MediaKind.VIDEO)
            )
        )
        audio_codecs = tuple(
            dict.fromkeys(
                audio_codecs
                + tuple(sorted(incompatible_audio_codecs))
                + required_codecs(MediaKind.AUDIO)
            )
        )

        return cls(
            video_formats=video_formats,
            incompatible_video=frozenset(incompatible_video),
            audio_formats=audio_formats,
            incompatible_audio=frozenset(incompatible_audio),
            target_video=target_video,
            target_audio=target_audio,
            video_codecs=video_codecs,
            incompatible_video_codecs=frozenset(incompatible_video_codecs),
            audio_codecs=audio_codecs,
            incompatible_audio_codecs=frozenset(incompatible_audio_codecs),
            source=source,
        )

    # ------------------------------------------------------------------ queries
    def formats_for(self, kind: MediaKind) -> Tuple[str, ...]:
        return self.video_formats if kind is MediaKind.VIDEO else self.audio_formats

    def codecs_for(self, kind: MediaKind) -> Tuple[str, ...]:
        return self.video_codecs if kind is MediaKind.VIDEO else self.audio_codecs

    def target_for(self, kind: MediaKind) -> str:
        return self.target_video if kind is MediaKind.VIDEO else self.target_audio

    def output_formats_for(
        self, kind: MediaKind, compatible: Optional[Iterable[str]] = None
    ) -> Tuple[str, ...]:
        """Output container choices for *kind*.

        When *compatible* is given, the choices are exactly the container
        formats currently ticked in the compatibility list (in catalog order).
        Without it, the blacklist defaults (formats not blacklisted, plus the
        default target) are returned.
        """
        if compatible is None:
            chosen = set(self.default_compatible(kind))
        else:
            chosen = set(compatible)
        return tuple(ext for ext in self.formats_for(kind) if ext in chosen)

    def resolve_output_target(
        self,
        kind: MediaKind,
        requested: Optional[str] = None,
        compatible: Optional[Iterable[str]] = None,
    ) -> str:
        """Return *requested* when it is a selectable output format for *kind*.

        With *compatible*, only formats ticked in that compatible set are
        selectable; invalid or unticked values fall back to the default target
        if ticked, otherwise the first ticked format.  Without *compatible*,
        the blacklist default choices are used.
        """
        options = self.output_formats_for(kind, compatible)
        if isinstance(requested, str):
            ext = requested.strip().lower().lstrip(".")
            if ext in options:
                return ext
        if compatible is not None:
            default = self.target_for(kind)
            if default in options:
                return default
            if options:
                return options[0]
        return self.target_for(kind)

    def required_codecs_for(self, kind: MediaKind) -> FrozenSet[str]:
        return frozenset(required_codecs(kind))

    def is_required_codec(self, kind: MediaKind, codec_id: str) -> bool:
        return codec_id in required_codecs(kind)

    def default_compatible(self, kind: MediaKind) -> FrozenSet[str]:
        """Container formats ticked by default (not blacklisted, plus target)."""
        if kind is MediaKind.VIDEO:
            return frozenset(
                (set(self.video_formats) - set(self.incompatible_video))
                | {self.target_video}
            )
        return frozenset(
            (set(self.audio_formats) - set(self.incompatible_audio))
            | {self.target_audio}
        )

    def default_compatible_codecs(self, kind: MediaKind) -> FrozenSet[str]:
        """Codec families ticked by default (not blacklisted, plus required)."""
        ids = set(self.codecs_for(kind))
        blacklist = (
            self.incompatible_video_codecs
            if kind is MediaKind.VIDEO
            else self.incompatible_audio_codecs
        )
        return frozenset((ids - set(blacklist)) | set(required_codecs(kind)))

    @property
    def default_video_compatible(self) -> FrozenSet[str]:
        return self.default_compatible(MediaKind.VIDEO)

    @property
    def default_audio_compatible(self) -> FrozenSet[str]:
        return self.default_compatible(MediaKind.AUDIO)

    @property
    def default_video_codecs_compatible(self) -> FrozenSet[str]:
        return self.default_compatible_codecs(MediaKind.VIDEO)

    @property
    def default_audio_codecs_compatible(self) -> FrozenSet[str]:
        return self.default_compatible_codecs(MediaKind.AUDIO)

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

    def codec_specs(self, kind: MediaKind):
        """Codec specs in display/blacklist order for *kind*."""
        by_id = {spec.id: spec for spec in codec_specs_for(kind)}
        return tuple(by_id[codec_id] for codec_id in self.codecs_for(kind))

    def blacklisted_count(self) -> int:
        return (
            len(self.incompatible_video)
            + len(self.incompatible_audio)
            + len(self.incompatible_video_codecs)
            + len(self.incompatible_audio_codecs)
        )

    def unticked_count(
        self,
        compatible_video: Iterable[str],
        compatible_audio: Iterable[str],
        compatible_video_codecs: Iterable[str] = (),
        compatible_audio_codecs: Iterable[str] = (),
        *,
        target_video: Optional[str] = None,
        target_audio: Optional[str] = None,
    ) -> int:
        """Return how many compatibility boxes the current ticks leave unticked.

        Locked output targets and required encodings always count as ticked,
        even if a caller passes incomplete preference sets.
        """
        video_target = self.resolve_output_target(MediaKind.VIDEO, target_video)
        audio_target = self.resolve_output_target(MediaKind.AUDIO, target_audio)
        video_ticks = set(compatible_video) | {video_target}
        audio_ticks = set(compatible_audio) | {audio_target}
        video_codec_ticks = set(compatible_video_codecs) | set(
            required_codecs(MediaKind.VIDEO)
        )
        audio_codec_ticks = set(compatible_audio_codecs) | set(
            required_codecs(MediaKind.AUDIO)
        )
        return (
            len(set(self.video_formats) - video_ticks)
            + len(set(self.audio_formats) - audio_ticks)
            + len(set(self.video_codecs) - video_codec_ticks)
            + len(set(self.audio_codecs) - audio_codec_ticks)
        )

    def summary(self) -> str:
        return (
            f"{len(self.video_formats)} video and {len(self.audio_formats)} audio containers, "
            f"{len(self.video_codecs)} video and {len(self.audio_codecs)} audio codec families known; "
            f"{self.blacklisted_count()} tick boxes start unticked."
        )

    def with_compatible(
        self,
        *,
        compatible_video: Iterable[str],
        compatible_audio: Iterable[str],
        compatible_video_codecs: Iterable[str] = (),
        compatible_audio_codecs: Iterable[str] = (),
        target_video: Optional[str] = None,
        target_audio: Optional[str] = None,
    ) -> "CompatibilityRules":
        """Return rules whose blacklist defaults match the given ticks.

        Saving these rules produces a blacklist JSON that restores the current
        compatibility ticks and output targets when loaded again.
        """
        video_target = self.resolve_output_target(
            MediaKind.VIDEO,
            target_video if target_video is not None else self.target_video,
            compatible_video,
        )
        audio_target = self.resolve_output_target(
            MediaKind.AUDIO,
            target_audio if target_audio is not None else self.target_audio,
            compatible_audio,
        )
        video_ticks = set(compatible_video) | {video_target}
        audio_ticks = set(compatible_audio) | {audio_target}
        video_codec_ticks = set(compatible_video_codecs) | set(
            required_codecs(MediaKind.VIDEO)
        )
        audio_codec_ticks = set(compatible_audio_codecs) | set(
            required_codecs(MediaKind.AUDIO)
        )
        return CompatibilityRules(
            video_formats=self.video_formats,
            incompatible_video=frozenset(set(self.video_formats) - video_ticks),
            audio_formats=self.audio_formats,
            incompatible_audio=frozenset(set(self.audio_formats) - audio_ticks),
            target_video=video_target,
            target_audio=audio_target,
            video_codecs=self.video_codecs,
            incompatible_video_codecs=frozenset(
                set(self.video_codecs) - video_codec_ticks
            ),
            audio_codecs=self.audio_codecs,
            incompatible_audio_codecs=frozenset(
                set(self.audio_codecs) - audio_codec_ticks
            ),
            source=self.source,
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
            "video_codecs": list(self.video_codecs),
            "incompatible_video_codecs": sorted(self.incompatible_video_codecs),
            "audio_codecs": list(self.audio_codecs),
            "incompatible_audio_codecs": sorted(self.incompatible_audio_codecs),
        }
