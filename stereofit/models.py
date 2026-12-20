"""Small data models shared by the converter core and the GUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import List, Optional, Tuple


class MediaKind(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"


class Action(str, Enum):
    COPY = "copy"
    CONVERT_VIDEO = "convert_video"
    CONVERT_AUDIO = "convert_audio"


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class InputFile:
    """A media file discovered from a drop or a file dialog."""

    path: Path
    kind: MediaKind
    # Folder context shown in the UI, e.g. "Holiday/Day 1".  Loose files have None.
    origin: Optional[str] = None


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
    # True when a compatible file already sits in the output folder.
    in_place: bool = False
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
