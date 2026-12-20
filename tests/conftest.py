"""Shared pytest fixtures and small FFmpeg media factory for tests."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import pytest

from stereofit.compatibility import CompatibilityRules
from stereofit.ffmpeg_backend import FFmpegTools


@pytest.fixture(scope="session")
def rules() -> CompatibilityRules:
    return CompatibilityRules.load()


@pytest.fixture(scope="session")
def tools() -> FFmpegTools:
    return FFmpegTools.discover()


@pytest.fixture(scope="session")
def ffmpeg_tools(tools: FFmpegTools) -> FFmpegTools:
    if not tools.available:
        pytest.skip(f"FFmpeg/ffprobe not available: {tools.error}")
    return tools


@dataclass
class MediaFactory:
    """Create tiny real media files with the system FFmpeg."""

    tools: FFmpegTools

    def _run(self, args: List[str]) -> None:
        completed = subprocess.run(
            [self.tools.ffmpeg or "ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + args,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"Could not generate test media: {completed.stderr.strip() or completed.stdout.strip()}"
            )

    def video(
        self,
        path: Path,
        *,
        duration: float = 0.8,
        width: int = 640,
        height: int = 360,
        fps: int = 30,
        with_audio: bool = True,
        preset: str = "ultrafast",
        crf: Optional[int] = None,
        vcodec: Optional[str] = None,
        acodec: Optional[str] = None,
        channels: Optional[int] = None,
        sample_rate: Optional[int] = None,
        pix_fmt: Optional[str] = None,
    ) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        suffix = path.suffix.lower()
        if vcodec is None:
            vcodec = "mpeg4" if suffix == ".avi" else "libx264"
        if acodec is None:
            acodec = "libmp3lame" if suffix == ".avi" else "aac"
        args: List[str] = [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}",
        ]
        if with_audio:
            args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
        args += ["-c:v", vcodec]
        if vcodec in ("libx264", "libx265"):
            args += ["-preset", preset, "-pix_fmt", pix_fmt or "yuv420p"]
            if crf is not None:
                args += ["-crf", str(crf)]
        elif pix_fmt is not None:
            args += ["-pix_fmt", pix_fmt]
        if with_audio:
            args += ["-c:a", acodec]
            if channels is not None:
                args += ["-ac", str(channels)]
            if sample_rate is not None:
                args += ["-ar", str(sample_rate)]
            args += ["-shortest"]
        args.append(str(path))
        self._run(args)
        return path

    def audio(self, path: Path, *, duration: float = 0.8, frequency: int = 440) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        suffix = path.suffix.lower()
        codecs = {
            ".mp3": "libmp3lame",
            ".flac": "flac",
            ".wav": "pcm_s16le",
            ".ogg": "libvorbis",
            ".m4a": "aac",
            ".aac": "aac",
            ".opus": "libopus",
        }
        args = [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration={duration}",
        ]
        codec = codecs.get(suffix)
        if codec:
            args += ["-c:a", codec]
        args.append(str(path))
        self._run(args)
        return path


@pytest.fixture(scope="session")
def media_factory(ffmpeg_tools: FFmpegTools) -> MediaFactory:
    return MediaFactory(ffmpeg_tools)
