"""Turn dropped files and folders into a flat list of media inputs."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Set

from .compatibility import CompatibilityRules
from .models import InputFile, MediaKind

# Folders that never contain media we want to convert.
IGNORED_DIR_NAMES = frozenset(
    {
        "$recycle.bin",
        "system volume information",
        "__macosx",
        "@eadir",
        "#recycle",
        "lost+found",
        ".trash",
        ".trashes",
        ".spotlight-v100",
        ".fseventsd",
    }
)


@dataclass
class ScanResult:
    inputs: List[InputFile] = field(default_factory=list)
    ignored: int = 0
    messages: List[str] = field(default_factory=list)

    def extend(self, other: "ScanResult", seen: Optional[Set[str]] = None) -> None:
        """Append *other* while skipping files already in this result."""
        if seen is None:
            seen = {dedupe_key(item.path) for item in self.inputs}
        for item in other.inputs:
            key = dedupe_key(item.path)
            if key not in seen:
                seen.add(key)
                self.inputs.append(item)
        self.ignored += other.ignored
        self.messages.extend(other.messages)


def dedupe_key(path: Path) -> str:
    """Key used to ignore the same file dropped more than once."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    return os.path.normcase(str(resolved))


def extension_of(path: Path) -> str:
    return path.suffix.lower().lstrip(".")


def _is_hidden(name: str) -> bool:
    return name.startswith(".")


def _is_ignored_dir(name: str) -> bool:
    folded = name.casefold()
    return _is_hidden(name) or folded in IGNORED_DIR_NAMES


def _is_within(path: Path, parent: Path) -> bool:
    """True when *path* is *parent* itself or lives underneath it."""
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _origin_for(folder: Path, dirpath: str) -> str:
    base = folder.name
    try:
        rel = os.path.relpath(dirpath, str(folder))
    except ValueError:
        return base or str(folder)
    if rel in (".", ""):
        return base or str(folder)
    rel_display = rel.replace(os.sep, "/")
    if base:
        return base + "/" + rel_display
    # Dropped a drive root or filesystem root: keep the path readable.
    anchor = folder.anchor.replace("\\", "/").rstrip("/")
    return (anchor + "/" + rel_display) if anchor else rel_display


def collect_inputs(
    paths: Iterable[Path],
    rules: CompatibilityRules,
    output_dir: Optional[Path] = None,
) -> ScanResult:
    """Expand dropped paths into supported media files.

    Folders are scanned recursively, following directory symlinks once and
    guarding against cycles.  When *output_dir* is given it is pruned from
    folder scans so previous outputs are never re-imported as inputs.
    """
    result = ScanResult()
    seen: Set[str] = set()
    excluded: Optional[Path] = None
    if output_dir is not None:
        try:
            excluded = Path(output_dir).expanduser().resolve()
        except OSError:
            excluded = Path(output_dir).expanduser().absolute()

    for raw_path in paths:
        try:
            path = Path(raw_path).expanduser()
        except TypeError:
            result.messages.append(f"Ignored an invalid path: {raw_path!r}")
            continue
        if not path.exists():
            result.messages.append(f'Not found: "{path}"')
            continue

        if path.is_dir():
            _collect_folder(path, rules, excluded, result, seen)
        elif path.is_file():
            _collect_single_file(path, rules, excluded, result, seen)
        else:
            result.messages.append(f'Not a regular file or folder: "{path}"')

    return result


def _collect_single_file(
    path: Path,
    rules: CompatibilityRules,
    excluded: Optional[Path],
    result: ScanResult,
    seen: Set[str],
) -> None:
    if _is_hidden(path.name):
        result.ignored += 1
        result.messages.append(f'Skipped hidden file "{path.name}".')
        return

    ext = extension_of(path)
    kind = rules.kind_for(ext)
    if kind is None:
        result.ignored += 1
        result.messages.append(f'"{path.name}" is not a supported media format.')
        return

    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()

    # Explicit files inside the output folder are allowed; the planner makes
    # sure conversions never overwrite a source file.
    key = dedupe_key(resolved)
    if key in seen:
        return
    seen.add(key)
    result.inputs.append(InputFile(path=resolved, kind=kind, origin=None))


def _collect_folder(
    folder: Path,
    rules: CompatibilityRules,
    excluded: Optional[Path],
    result: ScanResult,
    seen: Set[str],
) -> None:
    try:
        resolved_folder = folder.resolve()
    except OSError:
        resolved_folder = folder.absolute()

    if excluded is not None and _is_within(resolved_folder, excluded):
        result.messages.append(
            f'"{folder.name or folder}" is inside the output folder, so it was skipped as an input.'
        )
        return

    def _real_key(path: str) -> str:
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        return os.path.normcase(real)

    excluded_key = _real_key(str(excluded)) if excluded is not None else None
    # Track every directory by its resolved identity.  Symlinked subfolders are
    # followed, but a link back to an already visited folder is not entered
    # again, so cycles (or several links to the same folder) terminate.
    visited_dirs: Set[str] = {_real_key(str(resolved_folder))}

    def on_walk_error(exc: OSError) -> None:
        bad = exc.filename or str(folder)
        result.messages.append(f'Could not read "{bad}": {exc.strerror or exc}')

    found_any = False
    messages_before = len(result.messages)
    for dirpath, dirnames, filenames in os.walk(
        str(resolved_folder), topdown=True, onerror=on_walk_error, followlinks=True
    ):
        kept_dirs = []
        for name in sorted(dirnames, key=str.casefold):
            if _is_ignored_dir(name):
                continue
            candidate = os.path.join(dirpath, name)
            real_key = _real_key(candidate)
            if excluded_key is not None and real_key == excluded_key:
                continue
            if real_key in visited_dirs:
                continue
            visited_dirs.add(real_key)
            kept_dirs.append(name)
        dirnames[:] = kept_dirs

        origin = _origin_for(resolved_folder, dirpath)
        for name in sorted(filenames, key=str.casefold):
            if _is_hidden(name):
                result.ignored += 1
                continue
            file_path = Path(dirpath) / name
            ext = extension_of(file_path)
            kind: Optional[MediaKind] = rules.kind_for(ext)
            if kind is None:
                result.ignored += 1
                continue
            try:
                if not file_path.is_file():
                    continue
                resolved = file_path.resolve()
            except OSError:
                result.messages.append(f'Could not read "{file_path}".')
                continue
            key = dedupe_key(resolved)
            if key in seen:
                continue
            seen.add(key)
            result.inputs.append(InputFile(path=resolved, kind=kind, origin=origin))
            found_any = True

    if not found_any and len(result.messages) == messages_before:
        result.messages.append(
            f'No supported media files were found in "{folder.name or folder}".'
        )
