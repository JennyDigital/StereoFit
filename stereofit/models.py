"""Small data models shared by the converter core and the GUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Tuple

if TYPE_CHECKING:  # pragma: no cover - avoids a runtime import cycle
    from .media import MediaInfo


class MediaKind(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"


@dataclass(frozen=True)
class ResolutionLimit:
    """A selectable maximum output resolution preset."""

    value: str
    label: str
    width: Optional[int]
    height: Optional[int]
    # True when choosing this preset adds scaling below the default 1080p cap.
    scales: bool = False


# The 1080p cap matches the original conversion profile.  Lower presets are
# optional scaling limits that also make larger compatible files convert;
# "none" disables the resolution cap entirely.
RESOLUTION_LIMITS: Tuple[ResolutionLimit, ...] = (
    ResolutionLimit("1080p", "1080p", 1920, 1080),
    ResolutionLimit("720p", "720p", 1280, 720, scales=True),
    ResolutionLimit("480p", "480p", 854, 480, scales=True),
    ResolutionLimit("none", "No limit", None, None),
)
DEFAULT_MAX_RESOLUTION = RESOLUTION_LIMITS[0].value


def find_resolution_limit(value: object) -> Optional[ResolutionLimit]:
    """Return the matching preset by value or label, or ``None``."""
    if value is None:
        return RESOLUTION_LIMITS[0]
    key = str(value).strip().lower()
    for limit in RESOLUTION_LIMITS:
        if key in (limit.value, limit.label.lower()):
            return limit
    return None


def resolution_limit(value: Optional[str] = None) -> ResolutionLimit:
    """Return the preset for *value*, falling back to the default 1080p cap."""
    return find_resolution_limit(value) or RESOLUTION_LIMITS[0]


def is_resolution_limit(value: object) -> bool:
    """True when *value* names one of the selectable resolution presets."""
    return isinstance(value, str) and find_resolution_limit(value) is not None


class Action(str, Enum):
    COPY = "copy"
    CONVERT_VIDEO = "convert_video"
    CONVERT_AUDIO = "convert_audio"
    # Temporary action while FFprobe checks a file's container and encodings.
    ANALYZE = "analyze"


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class InputFile:
    """A media file discovered from a drop or a file dialog."""

    path: Path
    kind: MediaKind
    # Folder context shown in the UI, e.g. "Holiday/Day 1".  Loose files have None.
    origin: Optional[str] = None
    # FFprobe result; None until analysis finishes (or when analysis failed).
    info: Optional["MediaInfo"] = None
    # True once probing was attempted, so a missing ``info`` means unreadable
    # rather than still waiting for FFprobe.
    analyzed: bool = False
    # FFprobe's failure message when analysis could not read the file.
    probe_error: Optional[str] = None

    @property
    def needs_analysis(self) -> bool:
        return self.info is None and not self.analyzed


@dataclass
class Job:
    """One input file and the planned action for it."""

    id: int
    input_path: Path
    output_path: Path
    action: Action
    media_kind: MediaKind
    input_ext: str
    output_ext: str
    origin: Optional[str] = None
    # Short explanation shown for conversions, e.g. "HEVC unticked".
    reason: str = ""
    # Duration from the add-time probe, reused for conversion progress.
    media_duration: Optional[float] = None
    # True when a compatible file already sits in the output folder.
    in_place: bool = False
    # Maximum resolution selected when this job was planned.
    max_resolution: str = DEFAULT_MAX_RESOLUTION
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    message: str = ""

    @property
    def input_name(self) -> str:
        return self.input_path.name

    @property
    def output_name(self) -> str:
        return self.output_path.name

    @property
    def needs_conversion(self) -> bool:
        return self.action is not Action.COPY

    @property
    def removes_video(self) -> bool:
        """True when this job produces an audio-only file from a video input."""
        return self.action is Action.CONVERT_AUDIO and self.media_kind is MediaKind.VIDEO

    def reset(self) -> None:
        self.status = JobStatus.PENDING
        self.progress = 0.0
        self.message = ""


@dataclass
class RunSummary:
    """Outcome of a conversion run returned by the engine."""

    total: int
    converted: int = 0
    copied: int = 0
    already_present: int = 0
    failed: int = 0
    cancelled: bool = False
    elapsed: float = 0.0
    failures: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def completed(self) -> int:
        return self.converted + self.copied + self.already_present
