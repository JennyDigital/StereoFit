"""StereoFit main window (CustomTkinter)."""

from __future__ import annotations

import json
import logging
import os
import platform
import queue
import subprocess
import sys
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import customtkinter as ctk
from PIL import Image

# CustomTkinter's "font_shapes" drawing method produces speckled rounded
# corners on X11/Tk 8.6.  Polygon shapes are clean on every platform.
try:
    from customtkinter.windows.widgets.core_rendering import DrawEngine

    DrawEngine.preferred_drawing_method = "polygon_shapes"
except Exception:  # pragma: no cover - future CustomTkinter layout change
    pass

try:
    from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
except Exception:  # pragma: no cover - future CustomTkinter layout change
    ScalingTracker = None  # type: ignore[assignment]

from . import __version__, theme
from .codecs import codec_short
from .compatibility import BlacklistError, CompatibilityRules, default_blacklist_path
from .ffmpeg_backend import (
    ConversionEngine,
    ConversionSetupError,
    FFmpegTools,
)
from .media import MediaInfo, probe_media_file
from .models import (
    RESOLUTION_LIMITS,
    Action,
    InputFile,
    Job,
    JobStatus,
    MediaKind,
    RunSummary,
    find_resolution_limit,
    resolution_limit,
)
from .planner import (
    analysis_count,
    convert_button_text,
    ellipsize_middle,
    plan_counts,
    plan_jobs,
)
from .scanner import ScanResult, collect_inputs, dedupe_key
from .settings import (
    Preferences,
    SettingsStore,
    load_preferences,
    save_preferences,
)
from .theme import Fonts
from .ui import (
    LICENSE_TEXT,
    AboutWindow,
    EmptyState,
    FileDetailsWindow,
    FormatMenu,
    HelpWindow,
    InputRow,
    OutputRow,
    Pill,
    RowFonts,
    ellipsize_end,
    make_card,
    make_scroll_list,
    step_header,
)

LOGGER = logging.getLogger(__name__)

try:  # Drag and drop is optional at import time so the app still opens without it.
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _HAS_TKINTERDND = True
except Exception:  # pragma: no cover - depends on the installed packages
    DND_FILES = None  # type: ignore[assignment]
    TkinterDnD = None  # type: ignore[assignment]
    _HAS_TKINTERDND = False

WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 900
MIN_WIDTH = 1180
MIN_HEIGHT = 720
POLL_MS = 50
PROBE_POLL_MS = 40
COMPAT_ACCENT = "#0F766E"
COMPAT_ACCENT_HOVER = "#115E59"


if _HAS_TKINTERDND:

    class _AppRoot(ctk.CTk, TkinterDnD.DnDWrapper):  # type: ignore[misc]
        """CTk root extended with TkDND drop targets."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._dnd_ready = False
            try:
                self.TkdndVersion = TkinterDnD._require(self)
                self._dnd_ready = bool(self.TkdndVersion)
            except Exception as exc:  # pragma: no cover - platform specific
                LOGGER.warning("Drag and drop could not be initialised: %s", exc)
                self.TkdndVersion = None
                self._dnd_ready = False

else:

    class _AppRoot(ctk.CTk):  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._dnd_ready = False


def _chip_width(text: str, per_char: float = 6.6, padding: int = 26) -> int:
    return max(64, int(len(text) * per_char) + padding)


def _display_path(path: Path, limit: int = 44) -> str:
    """Show the home folder as ~ and shorten long paths in the middle."""
    try:
        relative = path.relative_to(Path.home())
        text = "~" if str(relative) == "." else "~/" + str(relative)
    except (ValueError, OSError):
        text = str(path)
    return ellipsize_middle(text, limit)


def _join_messages(messages: Sequence[str], limit: int = 150) -> str:
    text = " ".join(message.strip() for message in messages if message.strip())
    return ellipsize_end(text, limit)


def parse_drop_data(
    data: Any, splitlist: Optional[Callable[[str], Sequence[str]]] = None
) -> List[Path]:
    """Turn the Tcl-list payload of a ``<<Drop>>`` event into paths.

    TkDND normally sends a Tcl list (paths with spaces are wrapped in braces).
    A raw single path that exists is accepted as-is too, which makes synthetic
    events and a few file managers behave correctly.
    """
    if not isinstance(data, str) or not data.strip():
        return []
    raw = data.strip()
    try:
        if Path(raw).exists():
            return [Path(raw)]
    except (OSError, ValueError):
        pass
    try:
        if splitlist is not None:
            parts = list(splitlist(data))
        else:
            parts = list(tk.Tcl().splitlist(data))
    except Exception:
        parts = [raw]
    return [Path(part) for part in parts if isinstance(part, str) and part]


def _summary_text(summary: RunSummary) -> str:
    parts: List[str] = []
    if summary.converted:
        parts.append(f"{summary.converted} converted")
    if summary.copied:
        parts.append(f"{summary.copied} copied")
    if summary.already_present:
        parts.append(f"{summary.already_present} already in output")
    if summary.failed:
        parts.append(f"{summary.failed} failed")
    if not parts:
        return "Nothing to do."
    elapsed = f"{summary.elapsed:.1f} s"
    if summary.failed:
        return f"Finished with errors in {elapsed} — " + ", ".join(parts) + "."
    if summary.converted == 0 and summary.copied == 0 and summary.already_present:
        noun = "file is" if summary.already_present == 1 else "files are"
        return (
            f"Nothing to copy — {summary.already_present} {noun} already in the output folder."
        )
    return f"Finished in {elapsed} — " + ", ".join(parts) + "."


class StereoFitApp(_AppRoot):
    """Bulk converter window for a single car stereo's format preferences."""

    def __init__(
        self,
        blacklist_path: Optional[Path] = None,
        settings_path: Optional[Path] = None,
        tools: Optional[FFmpegTools] = None,
        probe_media: Optional[Callable[[Path], MediaInfo]] = None,
    ) -> None:
        # Validate the blacklist before creating any Tk windows so a bad custom
        # file produces a clean error instead of a half-built application.
        self._rules: CompatibilityRules = CompatibilityRules.load(blacklist_path)
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=theme.BG)

        self._settings_path = Path(settings_path) if settings_path is not None else None
        self._store = SettingsStore(self._settings_path)
        self._prefs: Preferences = load_preferences(self._store, self._rules)
        self._tools: FFmpegTools = tools if tools is not None else FFmpegTools.discover()
        # ``probe_media`` is an injection point for tests; production code uses
        # FFprobe from the discovered tools unless the caller provides one.
        self._probe_media_fn = probe_media
        self._analysis_available = probe_media is not None or self._tools.available

        self._inputs: List[InputFile] = []
        self._jobs: List[Job] = []
        self._job_by_id: Dict[int, Job] = {}
        self._output_rows: Dict[int, OutputRow] = {}
        self._input_rows: List[InputRow] = []
        self._compat_vars: Dict[str, tk.BooleanVar] = {}
        self._compat_checks: Dict[str, ctk.CTkCheckBox] = {}
        self._compat_codec_vars: Dict[str, tk.BooleanVar] = {}
        self._compat_codec_checks: Dict[str, ctk.CTkCheckBox] = {}
        self._compat_tab = "audio" if self._prefs.audio_only else "video"
        self._compat_view = "containers"
        self._details_window: Optional[FileDetailsWindow] = None
        self._details_job_id: Optional[int] = None
        self._help_window: Optional[HelpWindow] = None
        self._about_window: Optional[AboutWindow] = None
        self._menu_bar: Optional[tk.Menu] = None
        self._file_menu: Optional[tk.Menu] = None
        self._info_menu: Optional[tk.Menu] = None

        # Background FFprobe analysis of newly added files.
        self._probe_pending_keys: Set[str] = set()
        self._probe_results: "queue.Queue[Tuple[str, MediaInfo]]" = queue.Queue()
        self._probe_executor: Optional[ThreadPoolExecutor] = None
        self._probe_poll_after_id: Optional[str] = None
        self._probe_workers = min(8, max(2, os.cpu_count() or 2))

        self._busy = False
        self._cancel_requested = False
        self._closing = False
        self._engine: Optional[ConversionEngine] = None
        self._worker: Optional[threading.Thread] = None
        self._events: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self._poll_after_id: Optional[str] = None
        self._active_job_id: Optional[int] = None
        self._run_total = 0
        self._row_resize_after_id: Optional[str] = None
        self._last_text_limits: Tuple[int, int, int, int] = (0, 0, 0, 0)

        self.title(f"StereoFit {__version__} — Car Stereo Converter")
        self.configure(fg_color=theme.BG)
        self._set_window_icon()
        self._configure_geometry()

        self.fonts = Fonts(theme.pick_font_family(self))
        # Canvas-drawn rows scale themselves to match CustomTkinter's widget
        # scaling (for example 1.25 on a 125% Windows display).
        self._ui_scale = 1.0
        if ScalingTracker is not None:
            try:
                self._ui_scale = max(0.5, float(ScalingTracker.get_widget_scaling(self)))
            except Exception:
                self._ui_scale = 1.0
        self.row_fonts = RowFonts(self.fonts.family, self._ui_scale)
        self._logo_source: Optional[Image.Image] = None
        self._logo_image: Optional[ctk.CTkImage] = None
        self._window_icon: Any = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_main()
        self._build_footer()
        self._build_menu_bar()
        self._build_bindings()

        # Populate the initial (empty) lists, compatibility checkboxes and status.
        self._rebuild_compat_list()
        self._refresh_plan(reset_status=True)
        self._refresh_controls_busy(False)

        # The whole input card is the drop target.  TkDND walks up the widget
        # hierarchy from the window under the pointer, so registering the card
        # covers its labels, buttons, scroll area and dynamically rebuilt rows.
        self._register_drop_target(self.input_card)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ setup
    def _build_menu_bar(self) -> None:
        style = dict(
            tearoff=0,
            bg=theme.SURFACE_2,
            fg=theme.TEXT,
            activebackground=theme.ACCENT,
            activeforeground=theme.ACCENT_TEXT,
            disabledforeground=theme.DIM,
            bd=0,
            relief="flat",
            font=(self.fonts.family, 10),
        )
        menubar = tk.Menu(self, **style)
        file_menu = tk.Menu(menubar, **style)
        file_menu.add_command(label="Save", command=self._save_blacklist)
        file_menu.add_command(label="Save As", command=self._save_blacklist_as)
        file_menu.add_command(label="Load", command=self._load_blacklist)
        menubar.add_cascade(label="File", menu=file_menu)

        info_menu = tk.Menu(menubar, **style)
        info_menu.add_command(label="About", command=self._show_about)
        info_menu.add_command(label="Help", command=self._show_help)
        menubar.add_cascade(label="Info", menu=info_menu)

        self.configure(menu=menubar)
        self._menu_bar = menubar
        self._file_menu = file_menu
        self._info_menu = info_menu

    def _set_blacklist_menu_state(self, state: str) -> None:
        if self._file_menu is not None:
            for index in range(3):
                try:
                    self._file_menu.entryconfigure(index, state=state)
                except Exception:
                    pass

    def _set_window_icon(self) -> None:
        try:
            icon = tk.PhotoImage(file=str(theme.icon_path()))
            self.iconphoto(True, icon)
            self._window_icon = icon
        except Exception:
            pass

    def _configure_geometry(self) -> None:
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(WINDOW_WIDTH, max(MIN_WIDTH, screen_w - 60))
        height = min(WINDOW_HEIGHT, max(MIN_HEIGHT, screen_h - 100))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 10)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(MIN_WIDTH, MIN_HEIGHT)

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent", height=56)
        header.grid(row=0, column=0, sticky="ew", padx=26, pady=(18, 12))
        header.grid_columnconfigure(1, weight=1)

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w")

        try:
            with Image.open(theme.icon_path()) as source:
                logo = source.convert("RGBA").copy()
            self._logo_source = logo
            self._logo_image = ctk.CTkImage(light_image=logo, dark_image=logo, size=(44, 44))
            logo_widget = ctk.CTkLabel(brand, text="", image=self._logo_image, width=44, height=44)
        except Exception:
            logo_widget = ctk.CTkLabel(
                brand,
                text="SF",
                width=44,
                height=44,
                corner_radius=12,
                fg_color=theme.ACCENT,
                text_color=theme.ACCENT_TEXT,
                font=self.fonts.body_bold,
            )
        logo_widget.pack(side="left", padx=(0, 12))

        titles = ctk.CTkFrame(brand, fg_color="transparent")
        titles.pack(side="left")
        ctk.CTkLabel(
            titles,
            text="StereoFit",
            font=self.fonts.brand,
            text_color=theme.TEXT,
            height=28,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles,
            text="Bulk converter for fussy car stereos",
            font=self.fonts.tagline,
            text_color=theme.MUTED,
            height=18,
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))

        chips = ctk.CTkFrame(header, fg_color="transparent")
        chips.grid(row=0, column=2, sticky="e")

        ffmpeg_text = self._tools.label
        ff_bg, ff_fg = (
            (theme.GREEN_BG, theme.GREEN)
            if self._tools.available
            else (theme.RED_BG, theme.RED)
        )
        self.ffmpeg_chip = Pill(
            chips,
            ffmpeg_text,
            ff_bg,
            ff_fg,
            self.fonts.chip,
            width=_chip_width(ffmpeg_text),
            height=28,
            corner_radius=9,
        )
        self.ffmpeg_chip.pack(side="left", padx=(0, 8))

        blacklist_text = self._blacklist_chip_text()
        self.blacklist_chip = Pill(
            chips,
            blacklist_text,
            theme.SURFACE_2,
            theme.TEXT_SOFT,
            self.fonts.chip,
            width=_chip_width(blacklist_text),
            height=28,
            corner_radius=9,
        )
        self.blacklist_chip.pack(side="left", padx=(0, 8))

        if not self._dnd_ready:
            dnd_text = "Drag & drop unavailable"
            self.dnd_chip = Pill(
                chips,
                dnd_text,
                theme.AMBER_BG,
                theme.AMBER,
                self.fonts.chip,
                width=_chip_width(dnd_text),
                height=28,
                corner_radius=9,
            )
            self.dnd_chip.pack(side="left")
        else:
            self.dnd_chip = None

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=1, column=0, sticky="nsew", padx=26)
        main.grid_rowconfigure(0, weight=1)
        main.grid_columnconfigure(0, weight=5, uniform="pane")
        main.grid_columnconfigure(1, weight=5, uniform="pane")
        main.grid_columnconfigure(2, weight=0, minsize=344)

        self._build_input_card(main)
        self._build_output_card(main)
        self._build_compat_card(main)
        # Re-fit row text (ellipsis lengths) shortly after either pane resizes.
        self.input_card.bind("<Configure>", self._on_card_resize)
        self.output_card.bind("<Configure>", self._on_card_resize)

    def _small_button(
        self,
        master,
        text: str,
        command,
        width: int = 84,
        *,
        ghost: bool = False,
    ) -> ctk.CTkButton:
        return ctk.CTkButton(
            master,
            text=text,
            command=command,
            width=width,
            height=32,
            corner_radius=9,
            fg_color="transparent" if ghost else theme.SURFACE_2,
            hover_color=theme.SURFACE_3,
            border_width=0 if ghost else 1,
            border_color=theme.BORDER,
            text_color=theme.MUTED if ghost else theme.TEXT,
            text_color_disabled=theme.DIM,
            font=self.fonts.small_bold,
        )

    def _build_input_card(self, main: ctk.CTkFrame) -> None:
        card = make_card(main)
        card.grid(row=0, column=0, sticky="nsew")
        self.input_card = card

        wrap = ctk.CTkFrame(card, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=18, pady=(16, 10))
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(3, weight=1)

        top = ctk.CTkFrame(wrap, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        step_header(top, self.fonts, "1", "Input files").pack(side="left")
        self.clear_button = self._small_button(
            top, "Clear", self._clear_inputs, width=58, ghost=True
        )
        self.clear_button.pack(side="right")
        self.remove_kept_button = self._small_button(
            top, "Remove kept", self._remove_kept_inputs, width=94, ghost=True
        )
        self.remove_kept_button.pack(side="right", padx=(0, 6))

        ctk.CTkLabel(
            wrap,
            text="Drop files or folders here. Subfolders are scanned too.",
            font=self.fonts.card_sub,
            text_color=theme.MUTED,
            justify="left",
            anchor="w",
            wraplength=320,
        ).grid(row=1, column=0, sticky="ew", pady=(6, 10))

        toolbar = ctk.CTkFrame(wrap, fg_color="transparent")
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self.add_files_button = self._small_button(
            toolbar, "Add files", self._browse_files, width=88
        )
        self.add_files_button.pack(side="left")
        self.add_folder_button = self._small_button(
            toolbar, "Add folder", self._browse_folder, width=92
        )
        self.add_folder_button.pack(side="left", padx=(8, 0))

        body = ctk.CTkFrame(wrap, fg_color="transparent")
        body.grid(row=3, column=0, sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.input_body = body

        self.input_empty = EmptyState(
            body,
            self.fonts,
            "IN",
            "Drop files or folders here",
            "Videos and audio are picked up automatically. Drop a folder to scan it "
            "recursively, or use Add files / Add folder above.",
            wrap=292,
        )
        self.input_empty.grid(row=0, column=0, sticky="nsew")

        self.input_scroll = make_scroll_list(body)
        self.input_scroll.grid(row=0, column=0, sticky="nsew")
        self.input_scroll.grid_remove()

    def _build_output_card(self, main: ctk.CTkFrame) -> None:
        card = make_card(main)
        card.grid(row=0, column=1, sticky="nsew", padx=(16, 0))
        self.output_card = card

        wrap = ctk.CTkFrame(card, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=18, pady=(16, 10))
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(3, weight=1)

        top = ctk.CTkFrame(wrap, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        step_header(top, self.fonts, "2", "Output files").pack(side="left")
        actions = ctk.CTkFrame(top, fg_color="transparent")
        actions.pack(side="right")
        self.open_button = self._small_button(
            actions, "Open", self._open_output_folder, width=58
        )
        self.open_button.pack(side="right")
        self.change_output_button = self._small_button(
            actions, "Change…", self._choose_output_folder, width=80
        )
        self.change_output_button.pack(side="right", padx=(0, 8))

        path_box = ctk.CTkFrame(
            wrap,
            fg_color=theme.SURFACE_2,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER,
        )
        path_box.grid(row=1, column=0, sticky="ew", pady=(8, 10))
        path_inner = ctk.CTkFrame(path_box, fg_color="transparent")
        path_inner.pack(fill="x", padx=12, pady=(7, 8))
        ctk.CTkLabel(
            path_inner,
            text="SAVE TO",
            font=self.fonts.section,
            text_color=theme.ACCENT,
            height=12,
            anchor="w",
        ).pack(anchor="w")
        self.output_path_label = ctk.CTkLabel(
            path_inner,
            text=_display_path(self._prefs.output_dir),
            font=self.fonts.path,
            text_color=theme.TEXT_SOFT,
            height=18,
            anchor="w",
        )
        self.output_path_label.pack(anchor="w", pady=(1, 0))

        format_box = ctk.CTkFrame(
            wrap,
            fg_color=theme.SURFACE_2,
            corner_radius=10,
            border_width=1,
            border_color=theme.BORDER,
        )
        format_box.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        format_inner = ctk.CTkFrame(format_box, fg_color="transparent")
        format_inner.pack(fill="x", padx=12, pady=(7, 8))
        ctk.CTkLabel(
            format_inner,
            text="OUTPUT FORMAT",
            font=self.fonts.section,
            text_color=theme.ACCENT,
            height=12,
            anchor="w",
        ).pack(anchor="w")
        format_row = ctk.CTkFrame(format_inner, fg_color="transparent")
        format_row.pack(fill="x", pady=(4, 0))
        format_row.grid_columnconfigure(0, weight=1, uniform="format")
        format_row.grid_columnconfigure(1, weight=1, uniform="format")

        def make_format_menu(
            parent,
            kind: MediaKind,
            label: str,
            command,
        ) -> FormatMenu:
            column = ctk.CTkFrame(parent, fg_color="transparent")
            if kind is MediaKind.VIDEO:
                column.grid(row=0, column=0, sticky="ew", padx=(0, 6))
            else:
                column.grid(row=0, column=1, sticky="ew", padx=(6, 0))
            ctk.CTkLabel(
                column,
                text=label,
                font=self.fonts.small_bold,
                text_color=theme.MUTED,
                height=14,
                anchor="w",
            ).pack(anchor="w")
            values = [
                fmt.upper() for fmt in self._compatible_formats(kind)
            ]
            menu = FormatMenu(
                column,
                values=values,
                command=command,
                current=self._target_for(kind).upper(),
                font=self.fonts.small_bold,
                dropdown_font=self.fonts.small,
                width=96,
                height=30,
                corner_radius=8,
                fg_color=theme.SURFACE_3,
                hover_color=theme.BORDER_HOVER,
                text_color=theme.TEXT,
                text_color_disabled=theme.DIM,
            )
            menu.pack(fill="x", pady=(2, 0))
            return menu

        self.video_output_menu = make_format_menu(
            format_row,
            MediaKind.VIDEO,
            "Video",
            self._on_video_output_format,
        )
        self.audio_output_menu = make_format_menu(
            format_row,
            MediaKind.AUDIO,
            "Audio",
            self._on_audio_output_format,
        )
        # Convenient aliases for callers/tests that call them format selectors.
        self.video_format_menu = self.video_output_menu
        self.audio_format_menu = self.audio_output_menu

        resolution_row = ctk.CTkFrame(format_inner, fg_color="transparent")
        resolution_row.pack(fill="x", pady=(8, 0))
        resolution_col = ctk.CTkFrame(resolution_row, fg_color="transparent")
        resolution_col.pack(side="left")
        ctk.CTkLabel(
            resolution_col,
            text="MAX RESOLUTION",
            font=self.fonts.section,
            text_color=theme.ACCENT,
            height=12,
            anchor="w",
        ).pack(anchor="w")
        current_resolution = resolution_limit(self._prefs.max_resolution).label
        self.max_resolution_menu = FormatMenu(
            resolution_col,
            values=[limit.label for limit in RESOLUTION_LIMITS],
            command=self._on_max_resolution,
            current=current_resolution,
            font=self.fonts.small_bold,
            dropdown_font=self.fonts.small,
            width=104,
            height=30,
            corner_radius=8,
            fg_color=theme.SURFACE_3,
            hover_color=theme.BORDER_HOVER,
            text_color=theme.TEXT,
            text_color_disabled=theme.DIM,
        )
        self.max_resolution_menu.pack(anchor="w", pady=(2, 0))
        self.resolution_menu = self.max_resolution_menu
        self.resolution_warning = ctk.CTkLabel(
            format_inner,
            text="",
            font=self.fonts.small,
            text_color=theme.AMBER,
            anchor="w",
            justify="left",
            wraplength=390,
        )
        self._update_resolution_warning()

        body = ctk.CTkFrame(wrap, fg_color="transparent")
        body.grid(row=3, column=0, sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.output_body = body

        self.output_empty = EmptyState(
            body,
            self.fonts,
            "OUT",
            "Nothing to output yet",
            "Add media on the left. Files to convert and compatible files to copy "
            "will appear here, ready in your output folder.",
            wrap=292,
        )
        self.output_empty.grid(row=0, column=0, sticky="nsew")

        self.output_scroll = make_scroll_list(body)
        self.output_scroll.grid(row=0, column=0, sticky="nsew")
        self.output_scroll.grid_remove()

    def _build_compat_card(self, main: ctk.CTkFrame) -> None:
        card = make_card(main)
        card.grid(row=0, column=2, sticky="nsew", padx=(16, 0))
        card.configure(width=344)
        card.grid_propagate(False)
        self.compat_card = card

        wrap = ctk.CTkFrame(card, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=18, pady=(16, 12))

        top = ctk.CTkFrame(wrap, fg_color="transparent")
        top.pack(fill="x")
        step_header(top, self.fonts, "3", "Compatibility").pack(side="left")
        self.reset_button = self._small_button(
            top, "Reset ticks", self._reset_ticks, width=82, ghost=True
        )
        self.reset_button.pack(side="right")

        ctk.CTkLabel(
            wrap,
            text="Tick the containers and encodings your stereo plays. Unticked "
            "ones are converted; ticked ones are copied unchanged.",
            font=self.fonts.card_sub,
            text_color=theme.MUTED,
            justify="left",
            anchor="w",
            wraplength=292,
        ).pack(fill="x", pady=(6, 10))

        segmented_style = dict(
            corner_radius=10,
            border_width=2,
            fg_color=theme.BORDER,
            selected_color=COMPAT_ACCENT,
            selected_hover_color=COMPAT_ACCENT_HOVER,
            unselected_color=theme.SURFACE_2,
            unselected_hover_color=theme.SURFACE_3,
            text_color=theme.TEXT,
            text_color_disabled=theme.DIM,
        )
        self.compat_tab = ctk.CTkSegmentedButton(
            wrap,
            values=["Video", "Audio"],
            command=self._on_compat_tab,
            font=self.fonts.body_bold,
            height=34,
            **segmented_style,
        )
        self.compat_tab.pack(fill="x")
        self.compat_tab.set("Audio" if self._compat_tab == "audio" else "Video")

        self.compat_view = ctk.CTkSegmentedButton(
            wrap,
            values=["Containers", "Encodings"],
            command=self._on_compat_view,
            font=self.fonts.check,
            height=30,
            **segmented_style,
        )
        self.compat_view.pack(fill="x", pady=(8, 0))
        self.compat_view.set("Encodings" if self._compat_view == "encodings" else "Containers")

        counter = ctk.CTkFrame(wrap, fg_color="transparent")
        counter.pack(fill="x", pady=(8, 4))
        self.compat_count_label = ctk.CTkLabel(
            counter,
            text="",
            font=self.fonts.small_bold,
            text_color=theme.MUTED,
            height=18,
            anchor="w",
        )
        self.compat_count_label.pack(side="left")
        self.compat_target_label = ctk.CTkLabel(
            counter,
            text="",
            font=self.fonts.small_bold,
            text_color=theme.ACCENT,
            height=18,
            anchor="e",
        )
        self.compat_target_label.pack(side="right")

        self.compat_list = make_scroll_list(wrap)
        self.compat_list.pack(fill="both", expand=True, pady=(2, 0))

    def _build_footer(self) -> None:
        footer = make_card(self)
        footer.grid(row=2, column=0, sticky="ew", padx=26, pady=(12, 20))
        self.footer_card = footer

        inner = ctk.CTkFrame(footer, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=(14, 14))

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x")

        audio_block = ctk.CTkFrame(top, fg_color="transparent")
        audio_block.pack(side="left")
        self.audio_var = tk.BooleanVar(master=self, value=bool(self._prefs.audio_only))
        self.audio_check = ctk.CTkCheckBox(
            audio_block,
            text="Audio only",
            variable=self.audio_var,
            onvalue=True,
            offvalue=False,
            command=self._on_audio_only,
            checkbox_width=24,
            checkbox_height=24,
            corner_radius=7,
            border_width=2,
            fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            checkmark_color=theme.ACCENT_TEXT,
            border_color=theme.BORDER_HOVER,
            text_color=theme.TEXT,
            text_color_disabled=theme.MUTED,
            font=self.fonts.body_bold,
        )
        self.audio_check.pack(anchor="w")
        self.audio_only_hint = ctk.CTkLabel(
            audio_block,
            text=f"Strip the video track and save audio as {self._target_for(MediaKind.AUDIO).upper()}",
            font=self.fonts.small,
            text_color=theme.MUTED,
            height=16,
            anchor="w",
        )
        self.audio_only_hint.pack(anchor="w", padx=(34, 0), pady=(2, 0))

        buttons = ctk.CTkFrame(top, fg_color="transparent")
        buttons.pack(side="right")
        self.convert_button = ctk.CTkButton(
            buttons,
            text="Convert files",
            command=self._start_conversion,
            width=204,
            height=46,
            corner_radius=13,
            font=self.fonts.button_lg,
        )
        self.convert_button.pack(side="right")
        self.cancel_button = ctk.CTkButton(
            buttons,
            text="Cancel",
            command=self._cancel_conversion,
            width=88,
            height=46,
            corner_radius=13,
            fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            text_color_disabled=theme.DIM,
            font=self.fonts.button,
            state="disabled",
        )
        self.cancel_button.pack(side="right", padx=(0, 10))

        status_row = ctk.CTkFrame(inner, fg_color="transparent")
        status_row.pack(fill="x", pady=(12, 6))
        self.status_label = ctk.CTkLabel(
            status_row,
            text="",
            font=self.fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
            height=18,
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        self.percent_label = ctk.CTkLabel(
            status_row,
            text="",
            font=self.fonts.small_bold,
            text_color=theme.MUTED,
            width=44,
            height=18,
            anchor="e",
        )
        self.percent_label.pack(side="right")

        self.progress_bar = ctk.CTkProgressBar(
            inner,
            height=8,
            corner_radius=4,
            fg_color=theme.SURFACE_2,
            progress_color=theme.ACCENT,
        )
        self.progress_bar.pack(fill="x")
        self.progress_bar.set(0)

    def _build_bindings(self) -> None:
        self.bind("<Control-Return>", self._shortcut_start)
        self.bind("<Control-o>", self._shortcut_add_files)
        self.bind("<Escape>", self._shortcut_cancel)

    def _shortcut_start(self, _event: Any = None) -> str:
        if not self._busy:
            self._start_conversion()
        return "break"

    def _shortcut_add_files(self, _event: Any = None) -> str:
        if not self._busy:
            self._browse_files()
        return "break"

    def _shortcut_cancel(self, _event: Any = None) -> str:
        if self._busy:
            self._cancel_conversion()
        return "break"

    # ------------------------------------------------------- drag and drop
    def _register_drop_target(self, widget: Any) -> None:
        """Make *widget* (and, via ancestor lookup, everything inside it) a drop target."""
        if not self._dnd_ready:
            return
        try:
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._on_drop)
            widget.dnd_bind("<<DropEnter>>", self._on_drop_enter)
            widget.dnd_bind("<<DropLeave>>", self._on_drop_leave)
        except Exception as exc:  # pragma: no cover - platform specific
            LOGGER.warning("Could not register drag-and-drop target: %s", exc)

    def _on_drop_enter(self, event: Any) -> str:
        if not self._busy:
            self._set_drop_active(True)
        return getattr(event, "action", "copy")

    def _on_drop_leave(self, _event: Any) -> str:
        self._set_drop_active(False)
        return "copy"

    def _on_drop(self, event: Any) -> str:
        self._set_drop_active(False)
        if self._busy:
            return getattr(event, "action", "copy")
        data = getattr(event, "data", "")
        paths = parse_drop_data(data, self.tk.splitlist)
        if paths:
            self.add_paths(paths)
        return getattr(event, "action", "copy")

    def _set_drop_active(self, active: bool) -> None:
        if not hasattr(self, "input_card"):
            return
        try:
            self.input_card.configure(
                border_color=theme.ACCENT if active else theme.BORDER
            )
        except Exception:
            pass

    # ------------------------------------------------------------- planning
    def _compatible_containers(self, kind: MediaKind) -> Set[str]:
        return (
            self._prefs.compatible_audio
            if kind is MediaKind.AUDIO
            else self._prefs.compatible_video
        )

    def _compatible_formats(self, kind: MediaKind) -> Tuple[str, ...]:
        """Container formats currently ticked in the compatible list."""
        return self._rules.output_formats_for(
            kind, self._compatible_containers(kind)
        )

    def _target_for(self, kind: MediaKind) -> str:
        """Selected output container for *kind* from the compatible ticks."""
        if kind is MediaKind.AUDIO:
            return self._rules.resolve_output_target(
                MediaKind.AUDIO,
                self._prefs.target_audio,
                self._prefs.compatible_audio,
            )
        return self._rules.resolve_output_target(
            MediaKind.VIDEO,
            self._prefs.target_video,
            self._prefs.compatible_video,
        )

    def _refresh_plan(self, *, reset_status: bool = True) -> None:
        self._jobs = plan_jobs(
            self._inputs,
            self._rules,
            self._prefs.compatible_video,
            self._prefs.compatible_audio,
            self._prefs.audio_only,
            self._prefs.output_dir,
            compatible_video_codecs=self._prefs.compatible_video_codecs,
            compatible_audio_codecs=self._prefs.compatible_audio_codecs,
            target_video=self._target_for(MediaKind.VIDEO),
            target_audio=self._target_for(MediaKind.AUDIO),
            max_resolution=self._prefs.max_resolution,
        )
        self._job_by_id = {job.id: job for job in self._jobs}
        self._rebuild_rows()
        self._update_output_path_label()
        self._reset_progress_bar()
        self._refresh_convert_button()
        self._update_clear_state()
        self._refresh_details()
        if reset_status:
            self._set_idle_status()

    def _row_text_limits(self) -> Tuple[int, int, int, int]:
        """Pick name/subtitle lengths that fit the current card widths.

        Called when rows are (re)built, which happens after files are added to
        an already-sized window.  The fallback is the default full-HD layout.
        """
        scale = self._ui_scale
        input_width = self.input_card.winfo_width()
        output_width = self.output_card.winfo_width()
        if input_width <= 1:
            input_width = int(506 * scale)
        if output_width <= 1:
            output_width = int(506 * scale)
        # Reserve room for the format badge, action/status pill, remove button,
        # scrollbar and paddings before measuring the text column.
        input_px = max(int(112 * scale), int(input_width) - int(250 * scale))
        output_px = max(int(112 * scale), int(output_width) - int(228 * scale))
        return (
            max(16, int(input_px / (7.0 * scale))),
            max(22, int(input_px / (5.2 * scale))),
            max(16, int(output_px / (7.0 * scale))),
            max(22, int(output_px / (5.2 * scale))),
        )

    def _on_card_resize(self, _event: Any = None) -> None:
        if self._closing or not self._jobs:
            return
        if self._row_resize_after_id is not None:
            try:
                self.after_cancel(self._row_resize_after_id)
            except Exception:
                pass
        self._row_resize_after_id = self.after(120, self._apply_row_text_limits)

    def _apply_row_text_limits(self) -> None:
        self._row_resize_after_id = None
        if self._closing or not self._jobs:
            return
        limits = self._row_text_limits()
        if limits == self._last_text_limits:
            return
        self._last_text_limits = limits
        in_name, in_sub, out_name, out_sub = limits
        for row in self._input_rows:
            try:
                row.apply_text_limits(in_name, in_sub)
            except Exception:
                pass
        for row in self._output_rows.values():
            try:
                row.apply_text_limits(out_name, out_sub)
            except Exception:
                pass

    def _rebuild_rows(self) -> None:
        """Bring the two row lists in sync with ``self._jobs`` in place.

        Existing rows are rebound to the new plan and only redrawn when their
        displayed content changes.  Rows are created only for newly added
        files and destroyed only when files leave the queue.  This keeps
        ticking a compatibility box, toggling Audio only or removing one file
        instant even with hundreds of rows.
        """
        in_name, in_sub, out_name, out_sub = self._row_text_limits()
        self._last_text_limits = (in_name, in_sub, out_name, out_sub)
        jobs = self._jobs
        has_jobs = bool(jobs)

        # Show the scroll lists before creating rows so new canvases lay out
        # once instead of being drawn hidden and then re-drawn when shown.
        if has_jobs:
            self.input_empty.grid_remove()
            self.input_scroll.grid()
            self.output_empty.grid_remove()
            self.output_scroll.grid()
        else:
            self.input_scroll.grid_remove()
            self.input_empty.grid()
            self.output_scroll.grid_remove()
            self.output_empty.grid()

        # ---- input rows (reused by position) ----
        for index, job in enumerate(jobs):
            if index < len(self._input_rows):
                row = self._input_rows[index]
                row.update_job(job, in_name, in_sub)
            else:
                row = InputRow(
                    self.input_scroll,
                    job,
                    self.row_fonts,
                    on_remove=self._remove_input,
                    on_select=self._show_details,
                    name_limit=in_name,
                    sub_limit=in_sub,
                    scale=self._ui_scale,
                )
                row.pack(fill="x", padx=(2, 6), pady=(0, 6))
                self._input_rows.append(row)
            row.set_selected(job.id == self._details_job_id)
        if len(self._input_rows) > len(jobs):
            for row in self._input_rows[len(jobs):]:
                row.destroy()
            del self._input_rows[len(jobs):]

        # ---- output rows (reused by position, re-keyed by new job id) ----
        existing_output_rows = list(self._output_rows.values())
        new_output_rows: Dict[int, OutputRow] = {}
        for index, job in enumerate(jobs):
            if index < len(existing_output_rows):
                row = existing_output_rows[index]
                row.update_job(
                    job,
                    JobStatus.PENDING,
                    0.0,
                    "",
                    out_name,
                    out_sub,
                )
            else:
                row = OutputRow(
                    self.output_scroll,
                    job,
                    self.row_fonts,
                    name_limit=out_name,
                    sub_limit=out_sub,
                    scale=self._ui_scale,
                )
                row.pack(fill="x", padx=(2, 6), pady=(0, 6))
            new_output_rows[job.id] = row
        for row in existing_output_rows[len(jobs):]:
            row.destroy()
        self._output_rows = new_output_rows

        if self._busy:
            for row in self._input_rows:
                row.set_busy(True)

    @staticmethod
    def _scroll_to_top(scroll_frame: ctk.CTkScrollableFrame) -> None:
        try:
            scroll_frame._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

    def _reset_progress_bar(self) -> None:
        try:
            # Match the empty track so no accent dot shows at zero progress.
            self.progress_bar.configure(progress_color=theme.SURFACE_2)
            self.progress_bar.set(0)
            self.percent_label.configure(text="", text_color=theme.MUTED)
        except Exception:
            pass

    def _update_output_path_label(self) -> None:
        self.output_path_label.configure(text=_display_path(self._prefs.output_dir))

    def _refresh_convert_button(self) -> None:
        if self._busy:
            text = "Converting…"
            enabled = False
        else:
            text = convert_button_text(self._jobs)
            pending = analysis_count(self._jobs)
            enabled = bool(self._jobs) and self._tools.available and pending == 0
        self.convert_button.configure(
            text=text,
            state="normal" if enabled else "disabled",
            fg_color=theme.ACCENT if enabled else theme.SURFACE_2,
            hover_color=theme.ACCENT_HOVER if enabled else theme.SURFACE_2,
            text_color=theme.ACCENT_TEXT if enabled else theme.MUTED,
            text_color_disabled=theme.MUTED,
        )

    def _update_clear_state(self) -> None:
        enabled = bool(self._inputs) and not self._busy
        self.clear_button.configure(
            state="normal" if enabled else "disabled",
            text_color=theme.MUTED if enabled else theme.DIM,
        )
        has_kept = any(job.action is Action.COPY for job in self._jobs)
        remove_enabled = not self._busy and has_kept
        self.remove_kept_button.configure(
            state="normal" if remove_enabled else "disabled",
            text_color=theme.MUTED if remove_enabled else theme.DIM,
        )

    def _set_status(self, text: str, color: str) -> None:
        self.status_label.configure(text=text, text_color=color)

    def _set_idle_status(self) -> None:
        if not self._tools.available:
            message = self._tools.error or (
                "FFmpeg was not found. Install FFmpeg and add it to PATH, then "
                "restart StereoFit."
            )
            self._set_status(ellipsize_end(message, 210), theme.RED)
            return
        if not self._jobs:
            self._set_status(
                "Add video or audio files on the left to get started.", theme.MUTED
            )
            return
        pending = analysis_count(self._jobs)
        if pending:
            total = len(self._jobs)
            checked = total - pending
            self._set_status(
                f"Analyzing encodings… {checked} of {total} file"
                f"{'s' if total != 1 else ''} checked.",
                theme.BLUE,
            )
            return
        convert, copy = plan_counts(self._jobs)
        parts = []
        if convert:
            parts.append(f"{convert} to convert")
        if copy:
            parts.append(f"{copy} to copy")
        lead = " · ".join(parts)
        if convert:
            tail = "unticked containers and encodings are converted."
        else:
            tail = "every file passed its container and encoding checks and is copied unchanged."
        self._set_status(f"{lead} — {tail}", theme.MUTED)

    def _save_prefs(self) -> bool:
        try:
            save_preferences(self._store, self._prefs, self._rules)
            return True
        except OSError as exc:
            self._set_status(
                f"Could not save settings to {self._store.path}: {exc.strerror or exc}",
                theme.RED,
            )
            return False

    # ------------------------------------------------------ blacklist / info
    def _current_blacklist_path(self) -> Path:
        source = (self._rules.source or "").strip()
        if source and not source.startswith("<"):
            try:
                return Path(source).expanduser()
            except (OSError, ValueError):
                pass
        return default_blacklist_path()

    def save_blacklist_file(self, path: Path) -> bool:
        """Write the current blacklist rules and ticks to *path* atomically."""
        if self._busy:
            return False
        target = Path(path).expanduser()
        payload = self._rules.with_compatible(
            compatible_video=self._prefs.compatible_video,
            compatible_audio=self._prefs.compatible_audio,
            compatible_video_codecs=self._prefs.compatible_video_codecs,
            compatible_audio_codecs=self._prefs.compatible_audio_codecs,
            target_video=self._prefs.target_video or self._rules.target_video,
            target_audio=self._prefs.target_audio or self._rules.target_audio,
        ).to_dict()
        temp_path = target.with_name(f".{target.name}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_path.write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(temp_path, target)
        except (OSError, ValueError) as exc:
            try:
                temp_path.unlink()
            except OSError:
                pass
            detail = getattr(exc, "strerror", None) or str(exc)
            self._set_status(f"Could not save blacklist: {detail}", theme.RED)
            if not self._closing:
                try:
                    messagebox.showerror(
                        "Could not save blacklist",
                        f"Could not write {target}:\n{detail}",
                        parent=self,
                    )
                except Exception:
                    pass
            return False
        try:
            self._rules = CompatibilityRules.from_dict(payload, source=str(target))
        except BlacklistError:
            pass
        self._save_prefs()
        self._set_status(
            f"Blacklist saved to {_display_path(target, 54)}.", theme.TEXT_SOFT
        )
        return True

    def _save_blacklist(self) -> None:
        if self._busy:
            return
        self.save_blacklist_file(self._current_blacklist_path())

    def _save_blacklist_as(self) -> None:
        if self._busy:
            return
        current = self._current_blacklist_path()
        try:
            selected = filedialog.asksaveasfilename(
                parent=self,
                title="Save blacklist as",
                initialdir=str(current.parent),
                initialfile=current.name or "blacklist.json",
                defaultextension=".json",
                filetypes=[("Blacklist JSON", "*.json"), ("All files", "*.*")],
            )
        except Exception as exc:  # pragma: no cover - native dialog failure
            self._set_status(f"Could not open the save dialog: {exc}", theme.RED)
            return
        if not selected:
            return
        target = Path(selected).expanduser()
        if not target.suffix:
            target = target.with_suffix(".json")
        self.save_blacklist_file(target)

    def load_blacklist_file(self, path: Path) -> bool:
        """Validate and apply a blacklist JSON file at runtime."""
        if self._busy:
            return False
        source = Path(path).expanduser()
        try:
            loaded = CompatibilityRules.load(source)
        except BlacklistError as exc:
            self._set_status(
                f"Could not load blacklist: {ellipsize_end(str(exc), 200)}", theme.RED
            )
            if not self._closing:
                try:
                    messagebox.showerror(
                        "Could not load blacklist", str(exc), parent=self
                    )
                except Exception:
                    pass
            return False

        self._rules = loaded
        # A blacklist's defaults carry its saved ticks: File -> Save writes the
        # current ticks into the incompatible lists.  Always restore them when
        # loading, keeping the output folder and Audio only preference.
        self._prefs.compatible_video = set(loaded.default_video_compatible)
        self._prefs.compatible_audio = set(loaded.default_audio_compatible)
        self._prefs.compatible_video_codecs = set(
            loaded.default_video_codecs_compatible
        )
        self._prefs.compatible_audio_codecs = set(
            loaded.default_audio_codecs_compatible
        )
        self._prefs.target_video = loaded.target_video
        self._prefs.target_audio = loaded.target_audio
        self._normalise_output_targets()
        self._sync_output_format_controls()
        self._rebuild_compat_list()
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            self._set_status(
                f"Blacklist loaded from {_display_path(source, 48)} — "
                f"{self._blacklist_chip_text()}.",
                theme.TEXT_SOFT,
            )
        return True

    def _load_blacklist(self) -> None:
        if self._busy:
            return
        current = self._current_blacklist_path()
        initial = current.parent if current.parent.is_dir() else Path.home()
        try:
            selected = filedialog.askopenfilename(
                parent=self,
                title="Load blacklist",
                initialdir=str(initial),
                filetypes=[("Blacklist JSON", "*.json"), ("All files", "*.*")],
            )
        except Exception as exc:  # pragma: no cover - native dialog failure
            self._set_status(f"Could not open the load dialog: {exc}", theme.RED)
            return
        if selected:
            self.load_blacklist_file(Path(selected))

    def about_summary_text(self) -> str:
        try:
            tk_version = str(self.tk.call("info", "patchlevel"))
        except Exception:
            tk_version = "unknown"
        try:
            ctk_version = str(ctk.__version__)
        except Exception:
            ctk_version = "unknown"
        ffmpeg = (
            f"FFmpeg {self._tools.version}"
            if self._tools.available and self._tools.version
            else ("FFmpeg available" if self._tools.available else "FFmpeg not found")
        )
        return "\n".join(
            [
                "StereoFit",
                f"Build {__version__}",
                "",
                "A bulk converter that copies media your car stereo supports and converts only the rest.",
                "",
                f"Version: {__version__}",
                f"Python: {platform.python_version()}",
                f"Tk: {tk_version}",
                f"CustomTkinter: {ctk_version}",
                ffmpeg,
            ]
        )

    def about_text(self) -> str:
        return f"{self.about_summary_text()}\n\nLICENSE\n{LICENSE_TEXT}"

    def _show_about(self) -> None:
        if self._about_window is not None:
            try:
                if self._about_window.winfo_exists():
                    self._about_window.deiconify()
                    self._about_window.lift()
                    return
            except Exception:
                self._about_window = None
        try:
            self._about_window = AboutWindow(
                self,
                self.fonts,
                self.about_summary_text(),
                LICENSE_TEXT,
                on_close=self._on_about_closed,
            )
        except Exception as exc:  # pragma: no cover - window failure
            LOGGER.exception("Could not open the about window")
            self._about_window = None
            self._set_status(f"Could not open About: {exc}", theme.RED)

    def _on_about_closed(self) -> None:
        self._about_window = None

    def _dismiss_about(self) -> None:
        window = self._about_window
        self._about_window = None
        if window is not None:
            try:
                window.close()
            except Exception:
                pass

    def _show_help(self) -> None:
        if self._help_window is not None:
            try:
                if self._help_window.winfo_exists():
                    self._help_window.deiconify()
                    self._help_window.lift()
                    return
            except Exception:
                self._help_window = None
        try:
            self._help_window = HelpWindow(
                self, self.fonts, on_close=self._on_help_closed
            )
        except Exception as exc:  # pragma: no cover - window failure
            LOGGER.exception("Could not open the help window")
            self._help_window = None
            self._set_status(f"Could not open help: {exc}", theme.RED)

    def _on_help_closed(self) -> None:
        self._help_window = None

    def _dismiss_help(self) -> None:
        window = self._help_window
        self._help_window = None
        if window is not None:
            try:
                window.close()
            except Exception:
                pass

    # --------------------------------------------------------- file picking
    def _browse_files(self) -> None:
        if self._busy:
            return
        patterns = " ".join(f"*.{ext}" for ext in sorted(self._rules.all_formats()))
        try:
            selected = filedialog.askopenfilenames(
                parent=self,
                title="Add media files",
                filetypes=[("Supported media", patterns), ("All files", "*.*")],
            )
        except Exception as exc:  # pragma: no cover - native dialog failure
            self._set_status(f"Could not open the file picker: {exc}", theme.RED)
            return
        if selected:
            self.add_paths([Path(item) for item in selected])

    def _browse_folder(self) -> None:
        if self._busy:
            return
        try:
            folder = filedialog.askdirectory(
                parent=self, title="Add a folder of media", mustexist=True
            )
        except Exception as exc:  # pragma: no cover - native dialog failure
            self._set_status(f"Could not open the folder picker: {exc}", theme.RED)
            return
        if folder:
            self.add_paths([Path(folder)])

    def add_paths(self, paths: Sequence[Path]) -> None:
        """Scan dropped or picked paths and append new media files to the queue."""
        if self._busy or not paths:
            return
        result: ScanResult = collect_inputs(
            paths, self._rules, output_dir=self._prefs.output_dir
        )
        self._merge_scan_result(result)

    def _merge_scan_result(self, result: ScanResult) -> None:
        existing = {dedupe_key(item.path) for item in self._inputs}
        new_items = [
            item for item in result.inputs if dedupe_key(item.path) not in existing
        ]
        if not new_items:
            if result.messages:
                message = _join_messages(result.messages)
            elif result.ignored:
                message = "Those files are not supported media, or are already in the list."
            else:
                message = "Those files are already in the list."
            self._set_status(message, theme.AMBER if result.messages else theme.MUTED)
            return

        had_jobs = bool(self._jobs)
        if not self._analysis_available:
            # No FFprobe: container ticks alone cannot be verified, so mark the
            # inputs settled (ticked containers then show "inspection failed").
            for item in new_items:
                item.analyzed = True
        self._inputs.extend(new_items)
        if self._analysis_available:
            self._schedule_probes(new_items)
        self._refresh_plan(reset_status=True)
        if not had_jobs:
            # Rows are reused in place on later changes, so only jump to the
            # top when the lists appear for the first time.
            self._scroll_to_top(self.input_scroll)
            self._scroll_to_top(self.output_scroll)

        added = len(new_items)
        parts = [f"Added {added} media file{'s' if added != 1 else ''}."]
        if result.ignored:
            parts.append(
                f"Ignored {result.ignored} unsupported file{'s' if result.ignored != 1 else ''}."
            )
        if result.messages:
            parts.append(_join_messages(result.messages, limit=110))
        if not self._tools.available:
            # Keep the install hint visible instead of hiding it behind an
            # "added" message; the new rows in the list are feedback enough.
            self._set_idle_status()
        else:
            self._set_status(" ".join(parts), theme.TEXT_SOFT)

    # --------------------------------------------------------- file details
    def _show_details(self, job_id: int) -> None:
        """Open (or retarget) the details window for an input row."""
        index = job_id - 1
        if not (0 <= index < len(self._inputs)):
            return
        self._details_job_id = job_id
        for row in self._input_rows:
            row.set_selected(row.job.id == job_id)
        if self._details_window is None:
            try:
                self._details_window = FileDetailsWindow(
                    self, self.fonts, on_close=self._on_details_closed
                )
            except Exception as exc:  # pragma: no cover - window failure
                LOGGER.exception("Could not open the file details window")
                self._details_job_id = None
                self._set_status(f"Could not open file details: {exc}", theme.RED)
                return
        self._refresh_details()

    def _refresh_details(self) -> None:
        window = self._details_window
        job_id = self._details_job_id
        if window is None or job_id is None:
            return
        index = job_id - 1
        if not (0 <= index < len(self._inputs)):
            self._dismiss_details()
            return
        job = self._job_by_id.get(job_id)
        if job is None:
            self._dismiss_details()
            return
        item = self._inputs[index]
        try:
            window.show_file(
                job,
                item.info,
                analyzed=item.analyzed,
                probe_error=item.probe_error,
            )
        except Exception:  # pragma: no cover - defensive
            LOGGER.exception("Could not update the file details window")

    def _on_details_closed(self) -> None:
        self._details_window = None
        self._details_job_id = None
        for row in self._input_rows:
            try:
                row.set_selected(False)
            except Exception:
                pass

    def _dismiss_details(self) -> None:
        window = self._details_window
        self._details_window = None
        self._details_job_id = None
        if window is not None:
            try:
                window.close()
            except Exception:
                pass
        for row in self._input_rows:
            try:
                row.set_selected(False)
            except Exception:
                pass

    # --------------------------------------------------- background analysis
    def _schedule_probes(self, items: Sequence[InputFile]) -> None:
        """Queue newly added files for background FFprobe inspection."""
        if not self._analysis_available or not items:
            return
        if self._probe_executor is None:
            self._probe_executor = ThreadPoolExecutor(
                max_workers=self._probe_workers,
                thread_name_prefix="stereofit-probe",
            )
        submitted = False
        for item in items:
            if not item.needs_analysis:
                continue
            key = dedupe_key(item.path)
            if key in self._probe_pending_keys:
                continue
            self._probe_pending_keys.add(key)
            self._probe_executor.submit(self._probe_one, key, item.path)
            submitted = True
        if (
            submitted
            and self._probe_poll_after_id is None
            and not self._closing
        ):
            self._probe_poll_after_id = self.after(PROBE_POLL_MS, self._poll_probe_results)

    def _probe_one(self, key: str, path: Path) -> None:
        """Worker-thread body: never touches Tk, only puts a result on a queue."""
        try:
            if self._probe_media_fn is not None:
                info = self._probe_media_fn(path)
            else:
                info = probe_media_file(self._tools.ffprobe, path)
            if not isinstance(info, MediaInfo):
                info = MediaInfo(probe_error="The media probe returned an unexpected result.")
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.exception("Probe worker failed for %s", path)
            info = MediaInfo(probe_error=f"{type(exc).__name__}: {exc}")
        self._probe_results.put((key, info))

    def _poll_probe_results(self) -> None:
        self._probe_poll_after_id = None
        if self._closing:
            return
        by_key = {dedupe_key(item.path): item for item in self._inputs}
        changed = False
        processed = 0
        while processed < 500:
            try:
                key, info = self._probe_results.get_nowait()
            except queue.Empty:
                break
            processed += 1
            self._probe_pending_keys.discard(key)
            item = by_key.get(key)
            if item is not None and not item.analyzed:
                item.info = info if info.readable else None
                item.probe_error = None if info.readable else info.probe_error
                item.analyzed = True
                changed = True

        if changed:
            self._refresh_details()
        if self._probe_pending_keys:
            if changed:
                self._update_probe_progress_status()
            if not self._closing:
                self._probe_poll_after_id = self.after(
                    PROBE_POLL_MS, self._poll_probe_results
                )
        elif changed:
            # All queued files are inspected: replace CHECK placeholders with
            # the real, codec-aware plan in place.
            self._refresh_plan(reset_status=True)

    def _update_probe_progress_status(self) -> None:
        if self._closing or self._busy:
            return
        total = len(self._inputs)
        if not total:
            return
        checked = sum(1 for item in self._inputs if item.analyzed)
        self._set_status(
            f"Analyzing encodings… {checked} of {total} file"
            f"{'s' if total != 1 else ''} checked.",
            theme.BLUE,
        )

    def _shutdown_probes(self) -> None:
        if self._probe_poll_after_id is not None:
            try:
                self.after_cancel(self._probe_poll_after_id)
            except Exception:
                pass
            self._probe_poll_after_id = None
        if self._probe_executor is not None:
            try:
                self._probe_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self._probe_executor = None

    def _remove_input(self, job_id: int) -> None:
        if self._busy:
            return
        index = job_id - 1
        if 0 <= index < len(self._inputs):
            self._dismiss_details()
            removed = self._inputs.pop(index)
            self._refresh_plan(reset_status=True)
            self._set_status(f"Removed {removed.path.name}.", theme.TEXT_SOFT)

    def _remove_kept_inputs(self) -> None:
        """Drop files whose planned action is to be copied unchanged."""
        if self._busy:
            return
        kept_ids = {job.id for job in self._jobs if job.action is Action.COPY}
        if not kept_ids:
            return
        self._dismiss_details()
        self._inputs = [
            item
            for index, item in enumerate(self._inputs, start=1)
            if index not in kept_ids
        ]
        count = len(kept_ids)
        self._refresh_plan(reset_status=True)
        self._set_status(
            f"Removed {count} kept file{'s' if count != 1 else ''}.",
            theme.TEXT_SOFT,
        )

    def _clear_inputs(self) -> None:
        if self._busy or not self._inputs:
            return
        self._dismiss_details()
        self._inputs = []
        self._refresh_plan(reset_status=True)
        self._set_status("Input list cleared. Add media or drop files to start again.", theme.MUTED)

    def _choose_output_folder(self) -> None:
        if self._busy:
            return
        current = self._prefs.output_dir
        initial = str(current if current.is_dir() else Path.home())
        try:
            folder = filedialog.askdirectory(
                parent=self,
                title="Choose output folder",
                initialdir=initial,
                mustexist=False,
            )
        except Exception as exc:  # pragma: no cover - native dialog failure
            self._set_status(f"Could not open the folder picker: {exc}", theme.RED)
            return
        if not folder:
            return
        try:
            chosen = Path(folder).expanduser().resolve()
        except OSError:
            chosen = Path(folder).expanduser().absolute()
        if chosen == self._prefs.output_dir:
            return
        self._prefs.output_dir = chosen
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            self._set_status(f"Output folder set to {_display_path(chosen, 70)}.", theme.TEXT_SOFT)

    def _open_output_folder(self) -> None:
        path = self._prefs.output_dir
        if not path.is_dir():
            self._set_status(
                "The output folder does not exist yet — it will be created when you start.",
                theme.MUTED,
            )
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(
                    ["xdg-open", str(path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception as exc:
            self._set_status(f"Could not open the output folder: {exc}", theme.RED)

    # ------------------------------------------------------- compatibility UI
    def _current_kind(self) -> MediaKind:
        return MediaKind.AUDIO if self._compat_tab == "audio" else MediaKind.VIDEO

    def _current_locked_ids(self) -> Set[str]:
        kind = self._current_kind()
        if self._compat_view == "containers":
            return {self._target_for(kind)}
        return set(self._rules.required_codecs_for(kind))

    def _compat_items(self) -> Tuple[List[Tuple[str, str]], Set[str], Set[str], str]:
        """Return ``(items, selected_ids, locked_ids, right_label)`` for the active view.

        ``items`` is a list of ``(id, checkbox_label)``.  The selected set is the
        live preference set, so ticking a checkbox mutates it directly.
        """
        kind = self._current_kind()
        if self._compat_view == "containers":
            ids = self._rules.formats_for(kind)
            selected = (
                self._prefs.compatible_audio
                if kind is MediaKind.AUDIO
                else self._prefs.compatible_video
            )
            target = self._target_for(kind)
            items = [(ext, ext.upper()) for ext in ids]
            return items, selected, {target}, f"Output · {target.upper()}"

        selected = (
            self._prefs.compatible_audio_codecs
            if kind is MediaKind.AUDIO
            else self._prefs.compatible_video_codecs
        )
        ids = self._rules.codecs_for(kind)
        locked = set(self._rules.required_codecs_for(kind))
        specs = self._rules.codec_specs(kind)
        items = [(spec.id, spec.label) for spec in specs]
        locked_names = [codec_short(kind, codec_id) for codec_id in ids if codec_id in locked]
        return items, selected, locked, "Locked · " + " + ".join(locked_names)

    def _rebuild_compat_list(self) -> None:
        for child in list(self.compat_list.winfo_children()):
            child.destroy()
        self._compat_vars = {}
        self._compat_checks = {}
        self._compat_codec_vars = {}
        self._compat_codec_checks = {}
        items, compatible, locked, _right_label = self._compat_items()
        containers = self._compat_view == "containers"

        for column in (0, 1):
            try:
                self.compat_list.grid_columnconfigure(column, weight=1, uniform="format")
            except Exception:
                pass

        busy = self._busy
        for index, (item_id, label) in enumerate(items):
            is_locked = item_id in locked
            selected = is_locked or item_id in compatible
            variable = tk.BooleanVar(master=self, value=selected)
            if containers:
                command = lambda ext=item_id: self._on_tick(ext)
            else:
                command = lambda codec_id=item_id: self._on_codec_tick(codec_id)
            checkbox = ctk.CTkCheckBox(
                self.compat_list,
                text=label,
                variable=variable,
                onvalue=True,
                offvalue=False,
                command=command,
                checkbox_width=20,
                checkbox_height=20,
                corner_radius=6,
                border_width=2,
                fg_color=theme.ACCENT,
                hover_color=theme.ACCENT_HOVER,
                checkmark_color=theme.ACCENT_TEXT,
                border_color=theme.ACCENT if is_locked else theme.BORDER_HOVER,
                text_color=theme.ACCENT if is_locked else theme.TEXT,
                text_color_disabled=theme.ACCENT if is_locked else theme.TEXT_SOFT,
                font=self.fonts.check,
                state="disabled" if (busy or is_locked) else "normal",
            )
            checkbox.grid(
                row=index // 2,
                column=index % 2,
                sticky="w",
                padx=(8, 2),
                pady=4,
            )
            if containers:
                self._compat_vars[item_id] = variable
                self._compat_checks[item_id] = checkbox
            else:
                self._compat_codec_vars[item_id] = variable
                self._compat_codec_checks[item_id] = checkbox

        self._update_compat_labels()
        self._scroll_to_top(self.compat_list)

    def _blacklist_chip_text(self) -> str:
        unticked = self._rules.unticked_count(
            self._prefs.compatible_video,
            self._prefs.compatible_audio,
            self._prefs.compatible_video_codecs,
            self._prefs.compatible_audio_codecs,
            target_video=self._target_for(MediaKind.VIDEO),
            target_audio=self._target_for(MediaKind.AUDIO),
        )
        return f"Blacklist loaded · {unticked} unticked"

    def _update_blacklist_chip(self) -> None:
        text = self._blacklist_chip_text()
        self.blacklist_chip.configure(text=text, width=_chip_width(text))

    def _update_compat_labels(self) -> None:
        items, compatible, locked, right_label = self._compat_items()
        ticked = sum(
            1 for item_id, _label in items if item_id in locked or item_id in compatible
        )
        self.compat_count_label.configure(text=f"{ticked} of {len(items)} ticked")
        self.compat_target_label.configure(text=right_label)
        self._update_blacklist_chip()

    # ------------------------------------------------------ output format UI
    def _sync_output_format_controls(self) -> None:
        video_target = self._target_for(MediaKind.VIDEO)
        audio_target = self._target_for(MediaKind.AUDIO)
        try:
            for menu, kind in (
                (self.video_output_menu, MediaKind.VIDEO),
                (self.audio_output_menu, MediaKind.AUDIO),
            ):
                values = [fmt.upper() for fmt in self._compatible_formats(kind)]
                if list(menu.cget("values")) != values:
                    menu.configure(values=values)
                menu.set(self._target_for(kind).upper())
            self.audio_only_hint.configure(
                text=f"Strip the video track and save audio as {audio_target.upper()}"
            )
            self.max_resolution_menu.set(
                resolution_limit(self._prefs.max_resolution).label
            )
            self._update_resolution_warning()
        except Exception:
            pass

    def _update_resolution_warning(self) -> None:
        limit = resolution_limit(self._prefs.max_resolution)
        if limit.scales:
            self.resolution_warning.configure(
                text=(
                    f"Scaling to {limit.label} can cause playback issues on some "
                    "stereos. Test a converted file before running a large batch."
                )
            )
            if not self.resolution_warning.winfo_manager():
                self.resolution_warning.pack(fill="x", pady=(6, 0))
        else:
            self.resolution_warning.pack_forget()

    def _normalise_output_targets(self) -> None:
        """Keep each selected target inside its ticked compatible formats."""
        for kind, attr in (
            (MediaKind.VIDEO, "target_video"),
            (MediaKind.AUDIO, "target_audio"),
        ):
            compatible = self._compatible_containers(kind)
            current = getattr(self._prefs, attr)
            target = self._rules.resolve_output_target(kind, current, compatible)
            setattr(self._prefs, attr, target)
            compatible.add(target)

    def _on_video_output_format(self, value: str) -> None:
        self._set_output_target(MediaKind.VIDEO, value)

    def _on_audio_output_format(self, value: str) -> None:
        self._set_output_target(MediaKind.AUDIO, value)

    def set_output_format(self, kind: MediaKind, value: str) -> None:
        """Programmatic output format selection (same path as the menus)."""
        self._set_output_target(kind, value)

    def _on_max_resolution(self, value: str) -> None:
        self._set_max_resolution(value)

    def set_max_resolution(self, value: str) -> None:
        """Programmatic maximum-resolution selection (same path as the menu)."""
        self._set_max_resolution(value)

    def _set_max_resolution(self, value: str) -> None:
        if self._busy:
            self._sync_output_format_controls()
            return
        selected = find_resolution_limit(value)
        if selected is None:
            self._sync_output_format_controls()
            self._set_status(
                f"{value} is not a supported maximum resolution.", theme.AMBER
            )
            return
        current = resolution_limit(self._prefs.max_resolution).value
        if selected.value == current:
            self._sync_output_format_controls()
            return
        self._prefs.max_resolution = selected.value
        self._sync_output_format_controls()
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            limit = selected
            if limit.scales:
                self._set_status(
                    f"Maximum resolution set to {limit.label}. Scaling can cause "
                    "playback issues on some stereos.",
                    theme.AMBER,
                )
            else:
                self._set_status(
                    f"Maximum resolution set to {limit.label}.", theme.TEXT_SOFT
                )

    def _set_output_target(self, kind: MediaKind, value: str) -> None:
        if self._busy:
            self._sync_output_format_controls()
            return
        ext = str(value).strip().lower().lstrip(".")
        options = self._compatible_formats(kind)
        if ext not in options:
            self._sync_output_format_controls()
            self._set_status(
                f"{ext.upper() or 'That format'} is not selected in the compatible "
                "list, so it cannot be used as an output format.",
                theme.AMBER,
            )
            return
        current = self._target_for(kind)
        if ext == current:
            self._sync_output_format_controls()
            return
        if kind is MediaKind.AUDIO:
            self._prefs.target_audio = ext
        else:
            self._prefs.target_video = ext
        compatible = (
            self._prefs.compatible_audio
            if kind is MediaKind.AUDIO
            else self._prefs.compatible_video
        )
        # The output target is always locked ticked in the container list.
        compatible.add(ext)
        self._sync_output_format_controls()
        self._rebuild_compat_list()
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            label = "video" if kind is MediaKind.VIDEO else "audio"
            self._set_status(
                f"Output format for {label} set to {ext.upper()}.", theme.TEXT_SOFT
            )

    def _on_compat_tab(self, value: str) -> None:
        if self._busy:
            return
        self._compat_tab = "audio" if value.lower() == "audio" else "video"
        self._rebuild_compat_list()

    def _on_compat_view(self, value: str) -> None:
        if self._busy:
            return
        self._compat_view = "encodings" if value.lower().startswith("enc") else "containers"
        self._rebuild_compat_list()

    def _on_tick(self, ext: str) -> None:
        """Handle a container-format checkbox."""
        if self._busy or self._compat_view != "containers":
            return
        kind = self._current_kind()
        formats = self._rules.formats_for(kind)
        target = self._target_for(kind)
        if ext == target or ext not in formats:
            return
        variable = self._compat_vars.get(ext)
        if variable is None:
            return
        selected = bool(variable.get())
        compatible = (
            self._prefs.compatible_audio if kind is MediaKind.AUDIO else self._prefs.compatible_video
        )
        if selected:
            compatible.add(ext)
        else:
            compatible.discard(ext)
        compatible.add(target)
        self._sync_output_format_controls()
        self._update_compat_labels()
        self._refresh_plan(reset_status=True)
        self._save_prefs()

    def _on_codec_tick(self, codec_id: str) -> None:
        """Handle a video/audio encoding-family checkbox."""
        if self._busy or self._compat_view != "encodings":
            return
        kind = self._current_kind()
        if codec_id not in self._rules.codecs_for(kind):
            return
        if self._rules.is_required_codec(kind, codec_id):
            return
        variable = self._compat_codec_vars.get(codec_id)
        if variable is None:
            return
        selected = bool(variable.get())
        compatible = (
            self._prefs.compatible_audio_codecs
            if kind is MediaKind.AUDIO
            else self._prefs.compatible_video_codecs
        )
        if selected:
            compatible.add(codec_id)
        else:
            compatible.discard(codec_id)
        compatible.update(self._rules.required_codecs_for(kind))
        self._update_compat_labels()
        self._refresh_plan(reset_status=True)
        self._save_prefs()

    def _reset_ticks(self) -> None:
        if self._busy:
            return
        self._prefs.compatible_video = set(self._rules.default_video_compatible)
        self._prefs.compatible_audio = set(self._rules.default_audio_compatible)
        self._prefs.compatible_video_codecs = set(self._rules.default_video_codecs_compatible)
        self._prefs.compatible_audio_codecs = set(self._rules.default_audio_codecs_compatible)
        self._normalise_output_targets()
        self._sync_output_format_controls()
        self._rebuild_compat_list()
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            self._set_status(
                "Compatibility ticks reset to the blacklist defaults.", theme.TEXT_SOFT
            )

    def _on_audio_only(self) -> None:
        if self._busy:
            return
        self._prefs.audio_only = bool(self.audio_var.get())
        self._compat_tab = "audio" if self._prefs.audio_only else "video"
        self.compat_tab.set("Audio" if self._compat_tab == "audio" else "Video")
        self._rebuild_compat_list()
        self._refresh_plan(reset_status=True)
        if self._save_prefs():
            if self._prefs.audio_only:
                self._set_status(
                    "Audio only is on — video files are stripped to "
                    f"{self._target_for(MediaKind.AUDIO).upper()}; ticked audio containers and "
                    "encodings are copied.",
                    theme.TEXT_SOFT,
                )
            else:
                self._set_status(
                    "Audio only is off — ticked video containers and encodings are "
                    "copied unchanged.",
                    theme.TEXT_SOFT,
                )

    # ------------------------------------------------------ busy and controls
    def _refresh_controls_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.add_files_button,
            self.add_folder_button,
            self.change_output_button,
            self.reset_button,
            self.open_button,
        ):
            button.configure(state=state)
        self.compat_tab.configure(state=state)
        self.compat_view.configure(state=state)
        self.audio_check.configure(state=state)
        self.video_output_menu.configure(state=state)
        self.audio_output_menu.configure(state=state)
        self.max_resolution_menu.configure(state=state)
        self._set_blacklist_menu_state(state)
        locked = self._current_locked_ids()
        for item_id, checkbox in self._compat_checks.items():
            checkbox.configure(state="disabled" if (busy or item_id in locked) else "normal")
        for codec_id, checkbox in self._compat_codec_checks.items():
            checkbox.configure(state="disabled" if (busy or codec_id in locked) else "normal")
        for row in self._input_rows:
            row.set_busy(busy)
        self._update_clear_state()
        if self._busy:
            self.cancel_button.configure(
                state="disabled" if self._cancel_requested else "normal"
            )
        else:
            self.cancel_button.configure(state="disabled", text="Cancel")
        self._refresh_convert_button()

    # -------------------------------------------------------------- conversion
    def _start_conversion(self) -> None:
        if self._busy:
            return
        if not self._tools.available:
            self._set_status(
                self._tools.error or "FFmpeg is required to convert files.", theme.RED
            )
            return
        if not self._jobs:
            return
        if analysis_count(self._jobs) > 0:
            self._set_idle_status()
            return

        # The plan is refreshed whenever inputs, ticks, Audio only or the
        # output folder change, so the existing rows already match it.  Reset
        # each job and status in place instead of rebuilding the lists.
        for job in self._jobs:
            job.reset()
            row = self._output_rows.get(job.id)
            if row is not None:
                row.set_status(JobStatus.PENDING, 0.0, "")
        self._scroll_to_top(self.input_scroll)
        self._scroll_to_top(self.output_scroll)

        self._cancel_requested = False
        self._active_job_id = None
        self._run_total = len(self._jobs)
        self._engine = ConversionEngine(self._tools)
        run_events: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self._events = run_events
        jobs_snapshot = list(self._jobs)
        engine = self._engine

        self._refresh_controls_busy(True)
        self.cancel_button.configure(state="normal", text="Cancel")
        self.progress_bar.configure(progress_color=theme.ACCENT)
        self.progress_bar.set(0)
        self.percent_label.configure(text="0%", text_color=theme.MUTED)
        self._set_status("Preparing conversion…", theme.TEXT_SOFT)
        self._refresh_convert_button()
        self._set_drop_active(False)

        self._worker = threading.Thread(
            target=self._run_worker,
            args=(jobs_snapshot, engine, run_events),
            name="stereofit-worker",
            daemon=True,
        )
        self._worker.start()
        if self._poll_after_id is None:
            self._poll_after_id = self.after(POLL_MS, self._poll_events)

    def _run_worker(
        self,
        jobs: Sequence[Job],
        engine: ConversionEngine,
        events: "queue.Queue[Tuple[Any, ...]]",
    ) -> None:
        def emit(job_id: int, status: JobStatus, progress: float, message: str) -> None:
            events.put(("job", job_id, status, progress, message))

        try:
            summary = engine.run(jobs, on_job=emit)
            events.put(("finished", summary))
        except ConversionSetupError as exc:
            events.put(("setup_error", str(exc)))
        except Exception as exc:  # pragma: no cover - defensive
            LOGGER.exception("Conversion worker crashed")
            events.put(("error", f"{type(exc).__name__}: {exc}"))

    def _poll_events(self) -> None:
        self._poll_after_id = None
        if self._closing:
            return
        try:
            while True:
                event = self._events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        if self._busy and not self._closing:
            self._poll_after_id = self.after(POLL_MS, self._poll_events)

    def _handle_event(self, event: Tuple[Any, ...]) -> None:
        kind = event[0]
        if kind == "job":
            _, job_id, status, progress, message = event
            job = self._job_by_id.get(job_id)
            row = self._output_rows.get(job_id)
            if job is not None:
                job.status = status
                job.progress = max(0.0, min(1.0, float(progress)))
                job.message = message
            if row is not None:
                row.set_status(status, float(progress), message)
            self._update_overall_progress()
            if job is not None:
                self._update_running_status(job, status, message)
        elif kind == "finished":
            self._finish_run(event[1])
        elif kind == "setup_error":
            self._finish_with_error(event[1], setup=True)
        elif kind == "error":
            self._finish_with_error(event[1], setup=False)

    def _update_overall_progress(self) -> None:
        total = max(1, len(self._jobs))
        fraction = sum(max(0.0, min(1.0, job.progress)) for job in self._jobs) / total
        self.progress_bar.set(fraction)
        self.percent_label.configure(text=f"{int(fraction * 100)}%", text_color=theme.TEXT_SOFT)

    def _update_running_status(self, job: Job, status: JobStatus, message: str) -> None:
        if status is JobStatus.RUNNING:
            if self._active_job_id != job.id:
                self._active_job_id = job.id
                try:
                    position = self._jobs.index(job) + 1
                except ValueError:
                    position = 1
                verb = "Copying" if job.action is Action.COPY else "Converting"
                self._set_status(
                    f"{verb} {position} of {self._run_total} — {ellipsize_middle(job.input_name, 48)}",
                    theme.TEXT_SOFT,
                )
        elif status is JobStatus.DONE:
            self._active_job_id = None
        elif status is JobStatus.FAILED:
            self._active_job_id = None
            self._set_status(
                f"Could not process {ellipsize_middle(job.input_name, 42)} — continuing with the rest.",
                theme.RED,
            )
        elif status is JobStatus.CANCELLED:
            self._active_job_id = None

    def _cancel_conversion(self) -> None:
        if not self._busy or self._cancel_requested:
            return
        self._cancel_requested = True
        self.cancel_button.configure(state="disabled", text="Cancelling…")
        self._set_status("Cancelling — stopping the current file…", theme.AMBER)
        if self._engine is not None:
            try:
                self._engine.cancel()
            except Exception:
                LOGGER.exception("Could not cancel conversion cleanly")

    def _finish_run(self, summary: RunSummary) -> None:
        self._busy = False
        self._engine = None
        self._worker = None
        self._active_job_id = None

        if summary.cancelled:
            for job in self._jobs:
                if job.status in (JobStatus.PENDING, JobStatus.RUNNING):
                    job.status = JobStatus.CANCELLED
                    job.message = "Cancelled"
                    row = self._output_rows.get(job.id)
                    if row is not None:
                        row.set_status(JobStatus.CANCELLED, 0.0, "Cancelled")
            self.progress_bar.configure(progress_color=theme.AMBER)
            self.percent_label.configure(text_color=theme.AMBER)
            self._set_status(
                f"Cancelled — {summary.completed} of {summary.total} file"
                f"{'s' if summary.total != 1 else ''} finished. Incomplete files were removed.",
                theme.AMBER,
            )
        else:
            self.progress_bar.configure(progress_color=theme.RED if summary.failed else theme.GREEN)
            self.progress_bar.set(1.0)
            self.percent_label.configure(
                text="100%", text_color=theme.RED if summary.failed else theme.GREEN
            )
            self._set_status(
                _summary_text(summary), theme.RED if summary.failed else theme.GREEN
            )

        self._refresh_controls_busy(False)
        if summary.failed and not summary.cancelled and not self._closing:
            self._show_failures(summary)

    def _finish_with_error(self, message: str, *, setup: bool) -> None:
        self._busy = False
        self._engine = None
        self._worker = None
        self._active_job_id = None
        self._refresh_controls_busy(False)
        for job in self._jobs:
            if job.status is JobStatus.RUNNING:
                job.reset()
                row = self._output_rows.get(job.id)
                if row is not None:
                    row.set_status(JobStatus.PENDING, 0.0, "")
        self._reset_progress_bar()
        self._set_status(ellipsize_end(message, 220), theme.RED)
        if setup and not self._closing:
            messagebox.showerror("Could not start conversion", message, parent=self)
        elif not self._closing:  # pragma: no cover - defensive
            messagebox.showerror(
                "Conversion stopped unexpectedly",
                f"Something went wrong and the run was stopped.\n\n{message}",
                parent=self,
            )

    def _show_failures(self, summary: RunSummary) -> None:
        lines = [
            "Some files could not be processed. The rest of the batch continued.",
            "",
        ]
        for name, error in summary.failures[:3]:
            lines.append(f"• {name}: {error}")
        remaining = len(summary.failures) - 3
        if remaining > 0:
            lines.append(f"…and {remaining} more.")
        lines.append("")
        lines.append("See the output list for details, or check the files and try again.")
        messagebox.showwarning("Finished with errors", "\n".join(lines), parent=self)

    # ------------------------------------------------------------------ close
    def _on_close(self) -> None:
        if self._busy:
            try:
                should_quit = messagebox.askyesno(
                    "Quit StereoFit?",
                    "A conversion is still running. Quit anyway and stop it?",
                    parent=self,
                )
            except Exception:
                should_quit = False
            if not should_quit:
                return
            self._closing = True
            if self._engine is not None:
                try:
                    self._engine.cancel()
                except Exception:
                    pass
        else:
            self._closing = True
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        self._shutdown_probes()
        self._dismiss_details()
        self._dismiss_help()
        self._dismiss_about()
        try:
            self.destroy()
        except Exception:
            pass


def run_app(blacklist_path: Optional[Path] = None) -> int:
    """Create and run the GUI; returns a process exit code."""
    try:
        app = StereoFitApp(blacklist_path=blacklist_path)
    except BlacklistError as exc:
        print(f"StereoFit: {exc}", file=sys.stderr)
        # In a terminal the printed error is enough.  When launched from a
        # desktop icon (no console) show a dialog so the failure isn't silent.
        try:
            has_console = bool(sys.stdin and sys.stdin.isatty())
        except Exception:
            has_console = False
        if not has_console:
            try:
                messagebox.showerror(
                    "StereoFit could not load the blacklist", str(exc)
                )
            except Exception:
                pass
        return 2
    app.mainloop()
    return 0
