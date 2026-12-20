"""Colour palette, fonts and asset paths for the StereoFit interface."""

from __future__ import annotations

import tkinter.font as tkfont
from pathlib import Path
from typing import Optional

import customtkinter as ctk

# Deep navy surfaces with a teal accent.  Every colour is explicit so the app
# looks the same on Windows, macOS and Linux regardless of the system theme.
BG = "#0A1120"
SURFACE = "#101A2C"
SURFACE_2 = "#16243A"
SURFACE_3 = "#1E304B"
BORDER = "#243651"
BORDER_HOVER = "#3D587F"
TEXT = "#F1F5FA"
TEXT_SOFT = "#C7D3E4"
MUTED = "#8DA1BC"
DIM = "#63758F"
ACCENT = "#2DD4BF"
ACCENT_HOVER = "#5EEAD4"
ACCENT_PRESSED = "#14B8A6"
ACCENT_TEXT = "#042F2E"
ACCENT_SOFT = "#123B3B"

GREEN = "#34D399"
GREEN_BG = "#10382E"
AMBER = "#FBBF24"
AMBER_BG = "#3A2D0D"
PURPLE = "#C4B5FD"
PURPLE_BG = "#2A2450"
RED = "#F87171"
RED_BG = "#3B1A20"
BLUE = "#7DD3FC"
BLUE_BG = "#14324A"

# Pill tone -> (background, text)
TONES = {
    "keep": (GREEN_BG, GREEN),
    "convert": (AMBER_BG, AMBER),
    "audio": (PURPLE_BG, PURPLE),
    "check": (BLUE_BG, BLUE),
    "neutral": (SURFACE_3, TEXT_SOFT),
    "ready": (SURFACE_3, MUTED),
    "running": (BLUE_BG, BLUE),
    "done": (GREEN_BG, GREEN),
    "failed": (RED_BG, RED),
    "cancelled": (AMBER_BG, AMBER),
}

FONT_CANDIDATES = (
    "Inter",
    "Segoe UI",
    "SF Pro Text",
    "Helvetica Neue",
    "Ubuntu",
    "Cantarell",
    "Noto Sans",
    "DejaVu Sans",
    "Liberation Sans",
    "Roboto",
    "Nimbus Sans",
    "Helvetica",
    "helvetica",
)


def assets_dir() -> Path:
    return Path(__file__).resolve().parent / "assets"


def icon_path() -> Path:
    return assets_dir() / "icon.png"


def pick_font_family(root: ctk.CTk) -> str:
    """Choose the best available UI font for the current machine."""
    try:
        available = {name.casefold(): name for name in tkfont.families(root)}
    except Exception:
        available = {}
    for candidate in FONT_CANDIDATES:
        match = available.get(candidate.casefold())
        if match:
            return match
    try:
        from tkinter import font as _font

        return _font.nametofont("TkDefaultFont").actual("family")
    except Exception:
        return "TkDefaultFont"


class Fonts:
    """All CTkFont instances used by the interface."""

    def __init__(self, family: str) -> None:
        self.family = family

        def font(size: int, weight: Optional[str] = "normal") -> ctk.CTkFont:
            return ctk.CTkFont(family=family, size=size, weight=weight)

        self.brand = font(24, "bold")
        self.tagline = font(13)
        self.chip = font(11, "bold")
        self.step = font(12, "bold")
        self.card_title = font(18, "bold")
        self.card_sub = font(12)
        self.section = font(10, "bold")
        self.body = font(13)
        self.body_bold = font(13, "bold")
        self.small = font(11)
        self.small_bold = font(11, "bold")
        self.badge = font(10, "bold")
        self.pill = font(11, "bold")
        self.check = font(12, "bold")
        self.button = font(13, "bold")
        self.button_lg = font(14, "bold")
        self.empty_title = font(15, "bold")
        self.empty_sub = font(12)
        self.empty_icon = font(18, "bold")
        self.path = font(12, "bold")
        self.stat = font(11)
        self.hero = font(21, "bold")
