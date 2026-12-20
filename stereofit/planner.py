"""Decide what happens to each input file and where its output goes.

Only files whose format is unticked (or that must lose their video track in
audio-only mode) are converted.  Everything else is copied unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

from .compatibility import CompatibilityRules
from .models import Action, InputFile, Job, MediaKind
from .scanner import extension_of

_ACTION_BADGE = {
    Action.COPY: "KEEP",
    Action.CONVERT_VIDEO: "CONVERT",
    Action.CONVERT_AUDIO: "CONVERT",
}


def decide_action(
    ext: str,
    kind: MediaKind,
    compatible_video: Iterable[str],
    compatible_audio: Iterable[str],
    audio_only: bool,
) -> Action:
    """Return the action for one file.

    *ext* may be given with or without a leading dot and in any case.
    """
    ext = ext.lower().lstrip(".")
    video_set = set(compatible_video)
    audio_set = set(compatible_audio)

    if audio_only:
        # Output must never contain a video track.  Compatible audio-only files
        # can pass through; every video file is stripped to the target audio
        # format, even if its container is normally ticked.
        if kind is MediaKind.AUDIO and ext in audio_set:
            return Action.COPY
        return Action.CONVERT_AUDIO

    if kind is MediaKind.VIDEO:
        return Action.COPY if ext in video_set else Action.CONVERT_VIDEO
    return Action.COPY if ext in audio_set else Action.CONVERT_AUDIO


def _same_folder(path: Path, folder: Path) -> bool:
    try:
        return path.parent.resolve() == folder
    except OSError:
        return path.parent.absolute() == folder


def _key(name: str) -> str:
    # FAT-formatted USB sticks and SD cards are case-insensitive, so treat
    # "Movie.mp4" and "movie.mp4" as the same output name on every platform.
    return name.casefold()


def _unique_name(desired: str, taken: Set[str]) -> str:
    if _key(desired) not in taken:
        taken.add(_key(desired))
        return desired
    stem = Path(desired).stem
    suffix = Path(desired).suffix
    counter = 1
    while True:
        candidate = f"{stem} ({counter}){suffix}"
        if _key(candidate) not in taken:
            taken.add(_key(candidate))
            return candidate
        counter += 1


def plan_jobs(
    inputs: Iterable[InputFile],
    rules: CompatibilityRules,
    compatible_video: Iterable[str],
    compatible_audio: Iterable[str],
    audio_only: bool,
    output_dir: Path,
) -> List[Job]:
    """Build the complete, collision-free output plan.

    Compatible files are copied unchanged.  Incompatible video files become
    ``target_video`` (MP4) and incompatible audio files become ``target_audio``
    (MP3).  In audio-only mode every video input is stripped to MP3.

    Output files are written flat into *output_dir*.  Existing names are never
    overwritten with a different source: a ``name (1).ext`` suffix is added
    instead.  A compatible file that already lives in the output folder is
    left in place and no copy is made.
    """
    output_dir = Path(output_dir).expanduser()
    try:
        output_dir = output_dir.resolve()
    except OSError:
        output_dir = output_dir.absolute()

    items = list(inputs)
    compatible_video = set(compatible_video) | {rules.target_video}
    compatible_audio = set(compatible_audio) | {rules.target_audio}

    # Names of all source files sitting in the output folder are reserved so a
    # conversion can never clobber one of its own inputs.
    taken: Set[str] = set()
    for item in items:
        if _same_folder(item.path, output_dir):
            taken.add(_key(item.path.name))

    jobs: List[Job] = []
    for index, item in enumerate(items, start=1):
        ext = extension_of(item.path)
        action = decide_action(
            ext, item.kind, compatible_video, compatible_audio, audio_only
        )
        if action is Action.COPY:
            output_ext = ext
        elif action is Action.CONVERT_VIDEO:
            output_ext = rules.target_video
        else:
            output_ext = rules.target_audio

        in_place = False
        if action is Action.COPY:
            if _same_folder(item.path, output_dir):
                # Already in the destination folder: nothing to copy.
                in_place = True
                output_path = item.path
            else:
                final_name = _unique_name(item.path.name, taken)
                output_path = output_dir / final_name
        else:
            desired = f"{item.path.stem}.{output_ext}"
            final_name = _unique_name(desired, taken)
            output_path = output_dir / final_name

        jobs.append(
            Job(
                id=index,
                input_path=item.path,
                output_path=output_path,
                action=action,
                media_kind=item.kind,
                input_ext=ext,
                output_ext=output_ext,
                origin=item.origin,
                in_place=in_place,
            )
        )
    return jobs


def badge_for(job: Job) -> Tuple[str, str]:
    """Return ``(label, tone)`` for the action pill shown on an input row.

    Tones are ``"keep"``, ``"convert"`` and ``"audio"``; the GUI maps them to
    colours.  Audio-only extraction gets its own label so it is obvious that
    the video track is being removed.
    """
    if job.action is Action.COPY:
        return _ACTION_BADGE[Action.COPY], "keep"
    if job.action is Action.CONVERT_AUDIO and job.media_kind is MediaKind.VIDEO:
        return "AUDIO", "audio"
    return _ACTION_BADGE[job.action], "convert"


def plan_counts(jobs: Iterable[Job]) -> Tuple[int, int]:
    """Return ``(files_to_convert, files_to_copy)`` for the current plan."""
    convert = 0
    copy = 0
    for job in jobs:
        if job.action is Action.COPY:
            copy += 1
        else:
            convert += 1
    return convert, copy


def convert_button_text(jobs: Iterable[Job]) -> str:
    jobs = list(jobs)
    convert, copy = plan_counts(jobs)
    if not jobs:
        return "Convert files"
    if convert and copy:
        return f"Convert {convert} · Copy {copy}"
    if convert:
        return f"Convert {convert} file{'s' if convert != 1 else ''}"
    return f"Copy {copy} file{'s' if copy != 1 else ''}"


def input_subline(job: Job, limit: Optional[int] = None) -> str:
    """Small second line under a filename in the input list.

    When *limit* is given the text is fitted to that many characters.  The
    output name and the "video removed" note take priority over the origin
    folder, so the useful part stays visible in a narrow window.
    """
    if limit is None:
        output_name = _shorten(job.output_name, 30)
        if job.action is Action.COPY:
            detail = "stays in output folder" if job.in_place else "copied unchanged"
            if job.origin:
                return f"{_shorten(job.origin, 24)}  ·  {detail}"
            return detail.capitalize()
        arrow = f"→ {output_name}"
        if job.origin:
            arrow = f"{_shorten(job.origin, 24)}  {arrow}"
        if job.removes_video:
            arrow += "  ·  video removed"
        return arrow

    limit = max(12, int(limit))
    if job.action is Action.COPY:
        detail = "stays in output folder" if job.in_place else "copied unchanged"
        fallback = "Stays in output folder" if job.in_place else "Copied unchanged"
        if not job.origin:
            return _shorten(fallback, limit)
        separator = "  ·  "
        room = limit - len(detail) - len(separator)
        # A heavily truncated origin (for example "de…ay") is less useful than
        # simply showing the action, so drop the origin unless ~8 chars fit.
        if room < 10:
            return _shorten(fallback, limit)
        return f"{_shorten_path_tail(job.origin, room)}{separator}{detail}"

    tail = "  ·  video removed" if job.removes_video else ""
    # At very narrow widths use a shorter note instead of losing the filename.
    if job.removes_video and limit < len("→ ") + 8 + len(tail) + 2:
        tail = " · no video"
    core = f"→ {job.output_name}{tail}"
    if len(core) > limit:
        available = max(4, limit - len("→ ") - len(tail))
        core = f"→ {_shorten(job.output_name, available)}{tail}"
        if len(core) > limit:
            return _shorten(core, limit)
    if job.origin:
        room = limit - len(core) - 2
        if room >= 8:
            core = f"{_shorten_path_tail(job.origin, room)}  {core}"
    return core


def output_subline(job: Job, limit: Optional[int] = None) -> str:
    """Small second line under an output filename before processing starts."""
    if limit is None:
        if job.in_place:
            return "Already in the output folder"
        if job.origin:
            return f"From {_shorten(job.origin + '/' + job.input_name, 46)}"
        return f"From {_shorten(job.input_name, 46)}"

    limit = max(12, int(limit))
    if job.in_place:
        full = "Already in the output folder"
        if len(full) <= limit:
            return full
        return _shorten("Already in output folder", limit)
    source = f"{job.origin}/{job.input_name}" if job.origin else job.input_name
    prefix = "From "
    if len(prefix) + len(source) > limit:
        source = _shorten_path_tail(source, max(4, limit - len(prefix)))
    text = prefix + source
    if len(text) > limit:
        text = _shorten(text, limit)
    return text


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    # Keep the tail so file extensions and final folder names remain visible.
    head = max(2, (limit - 1) // 3)
    tail = limit - 1 - head
    return text[:head].rstrip() + "…" + text[-tail:].lstrip()


def _shorten_path_tail(path_text: str, limit: int) -> str:
    """Shorten a slash-separated path by keeping whole trailing segments.

    ``demo_in/Holiday/Day 1`` with a budget of 15 becomes ``…/Holiday/Day 1``
    rather than cutting folder names in the middle.  A single over-long
    segment falls back to a middle ellipsis so its extension stays visible.
    """
    if len(path_text) <= limit:
        return path_text
    normalised = path_text.replace("\\", "/")
    parts = [part for part in normalised.split("/") if part]
    if len(parts) > 1 and limit >= 4:
        kept: List[str] = []
        used = 2  # leading "…/"
        for part in reversed(parts):
            extra = len(part) + (1 if kept else 0)
            if used + extra <= limit:
                kept.insert(0, part)
                used += extra
            else:
                break
        if kept:
            return "…/" + "/".join(kept)
    return _shorten(parts[-1] if parts else path_text, limit)


def ellipsize_middle(text: str, limit: int) -> str:
    """Public helper used by the GUI for filenames and paths."""
    return _shorten(text, limit)
