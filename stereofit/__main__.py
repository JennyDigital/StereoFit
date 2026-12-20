"""Command line entry point: ``python -m stereofit``."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional, Sequence

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stereofit",
        description=(
            "Bulk convert only the video and audio formats your car stereo cannot play. "
            "Compatible files are copied unchanged."
        ),
    )
    parser.add_argument(
        "--blacklist",
        type=Path,
        metavar="FILE",
        help="use a custom blacklist JSON file instead of the bundled one",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"StereoFit {__version__}",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    from .app import run_app

    return run_app(blacklist_path=args.blacklist)


if __name__ == "__main__":
    raise SystemExit(main())
