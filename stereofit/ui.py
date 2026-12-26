"""Reusable CustomTkinter widgets for the StereoFit window.

The file-row widgets are drawn on a single classic ``tk.Canvas`` each instead of
being composed from several CustomTkinter widgets.  A bulk queue can contain
hundreds of rows; avoiding dozens of nested canvases per row keeps adding,
ticking and removing files fast even for very large folders.
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

from . import theme
from .details import (
    container_label,
    detail_streams,
    format_bitrate,
    format_duration,
    format_size,
    stream_detail_text,
    stream_encoding_label,
    stream_type_label,
)
from .models import Action, Job, JobStatus
from .planner import (
    badge_for,
    ellipsize_middle,
    input_subline,
    output_subline,
)
from .theme import Fonts


def ellipsize_end(text: str, limit: int) -> str:
    """Shorten the end of a string, keeping the beginning readable."""
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


class Pill(ctk.CTkLabel):
    """Small rounded status/action badge used in the header chips."""

    def __init__(
        self,
        master,
        text: str,
        fg_color: str,
        text_color: str,
        font: ctk.CTkFont,
        width: int = 76,
        height: int = 24,
        corner_radius: int = 8,
        **kwargs,
    ) -> None:
        super().__init__(
            master,
            text=text,
            fg_color=fg_color,
            text_color=text_color,
            font=font,
            width=width,
            height=height,
            corner_radius=corner_radius,
            **kwargs,
        )

    def set(self, text: str, fg_color: str, text_color: str) -> None:
        self.configure(text=text, fg_color=fg_color, text_color=text_color)


class FormatMenu(ctk.CTkButton):
    """Compact drop-down selector for output formats.

    A classic Tk popup menu anchored to a CTk button avoids CustomTkinter's
    CTkOptionMenu, whose redraw path calls ``update_idletasks`` repeatedly while
    the main window is still being built.  The small API mirrors the useful
    parts of an option menu (``set``, ``get``, ``cget("values")``).
    """

    def __init__(
        self,
        master,
        values,
        command,
        *,
        current: str,
        font: ctk.CTkFont,
        dropdown_font: ctk.CTkFont,
        **kwargs,
    ) -> None:
        self._values = [str(value) for value in values]
        self._select_command = command
        self._current = str(current)
        self._menu = tk.Menu(
            master,
            tearoff=0,
            bg=theme.SURFACE_2,
            fg=theme.TEXT,
            activebackground=theme.SURFACE_3,
            activeforeground=theme.TEXT,
            disabledforeground=theme.DIM,
            font=dropdown_font,
            bd=0,
            relief="flat",
        )
        self._rebuild_menu()
        super().__init__(
            master,
            text=self._current,
            command=self._open_menu,
            font=font,
            fg_color=kwargs.pop("fg_color", theme.SURFACE_3),
            hover_color=kwargs.pop("hover_color", theme.BORDER_HOVER),
            text_color=kwargs.pop("text_color", theme.TEXT),
            text_color_disabled=kwargs.pop("text_color_disabled", theme.DIM),
            corner_radius=kwargs.pop("corner_radius", 8),
            height=kwargs.pop("height", 30),
            width=kwargs.pop("width", 96),
            **kwargs,
        )

    def _rebuild_menu(self) -> None:
        self._menu.delete(0, "end")
        for value in self._values:
            self._menu.add_command(
                label=value,
                command=lambda selected=value: self._select(selected),
            )

    def _select(self, value: str) -> None:
        if value == self._current or self.cget("state") == "disabled":
            return
        self._current = value
        super().configure(text=value)
        if self._select_command is not None:
            self._select_command(value)

    def _open_menu(self, *_args) -> None:
        if self.cget("state") == "disabled" or not self._values:
            return
        try:
            x = self.winfo_rootx()
            y = self.winfo_rooty() + self.winfo_height()
            self._menu.tk_popup(x, y)
        except Exception:
            pass
        finally:
            try:
                self._menu.grab_release()
            except Exception:
                pass

    def set(self, value: str) -> None:
        self._current = str(value)
        super().configure(text=self._current)

    def get(self) -> str:
        return self._current

    @property
    def values(self):
        return list(self._values)

    def configure(self, require_redraw: bool = False, **kwargs):
        if "values" in kwargs:
            self._values = [str(value) for value in kwargs.pop("values")]
            self._rebuild_menu()
        if "text" in kwargs:
            # Keep the text and the current selection in sync.
            self._current = str(kwargs["text"])
        return super().configure(require_redraw=require_redraw, **kwargs)

    config = configure
    configure_menu = configure

    def cget(self, key: str):
        if key == "values":
            return list(self._values)
        if key == "value":
            return self._current
        return super().cget(key)


class RowFonts:
    """Classic Tk fonts (already widget-scaled) for the canvas-drawn rows."""

    def __init__(self, family: str, scale: float = 1.0) -> None:
        self.scale = max(0.5, float(scale))

        def make(size: int, weight: str) -> tkfont.Font:
            pixels = max(1, int(round(size * self.scale)))
            return tkfont.Font(family=family, size=-pixels, weight=weight)

        self.body_bold = make(13, "bold")
        self.small = make(11, "normal")
        self.badge = make(10, "bold")
        self.button = make(13, "bold")


def _round_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    fill: str,
) -> int:
    """Draw a filled rounded rectangle with a thick round-joined outline.

    This is the same trick CustomTkinter's polygon drawing mode uses, but on a
    plain canvas with one polygon per shape.
    """
    radius = max(1.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return canvas.create_polygon(
        x1 + radius,
        y1 + radius,
        x2 - radius,
        y1 + radius,
        x2 - radius,
        y2 - radius,
        x1 + radius,
        y2 - radius,
        fill=fill,
        outline=fill,
        width=2.0 * radius,
        joinstyle=tk.ROUND,
    )


def _fit_px(text: str, font: tkfont.Font, max_pixels: float, *, keep_end: bool = False) -> str:
    """Final pixel-level guard so text cannot reach a neighbouring pill.

    With *keep_end* the middle is shortened instead of the end, keeping the
    final part of long failure messages (such as file and line numbers) visible.
    """
    if max_pixels <= 0:
        return ""
    if font.measure(text) <= max_pixels:
        return text
    ellipsis = "…"
    ellipsis_width = font.measure(ellipsis)
    if ellipsis_width >= max_pixels:
        return ""
    if keep_end:
        def middle_candidate(length: int) -> str:
            if length <= 0:
                return ellipsis
            head = max(1, (length - 1) // 3)
            tail = max(0, length - 1 - head)
            if tail:
                return text[:head].rstrip() + ellipsis + text[-tail:].lstrip()
            return text[:head].rstrip() + ellipsis

        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if font.measure(middle_candidate(middle)) <= max_pixels:
                low = middle
            else:
                high = middle - 1
        return middle_candidate(low)
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = text[:middle].rstrip() + ellipsis
        if font.measure(candidate) <= max_pixels:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + ellipsis


class InputRow(tk.Canvas):
    """One input file: format badge, name, planned action and remove button.

    The row is a single canvas so creating hundreds of rows stays cheap.  It
    redraws itself only when its job/action, text limits or hover state change.
    """

    def __init__(
        self,
        master,
        job: Job,
        fonts: RowFonts,
        on_remove: Callable[[int], None],
        *,
        on_select: Optional[Callable[[int], None]] = None,
        name_limit: int = 36,
        sub_limit: Optional[int] = None,
        scale: float = 1.0,
    ) -> None:
        self._scale = max(0.5, float(scale))
        self._row_height = self._px(62)
        super().__init__(
            master,
            height=self._row_height,
            width=100,
            bg=theme.SURFACE,
            highlightthickness=0,
            bd=0,
            relief="flat",
            takefocus=0,
        )
        self.job = job
        self._fonts = fonts
        self._on_remove = on_remove
        self._on_select = on_select
        self._row_width = 0
        self._busy = False
        self._selected = False
        self._hover_remove = False
        self._fields = self._fields_for(job, name_limit, sub_limit)
        self._drawn_state: Optional[Tuple] = None

        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._draw()

    # --------------------------------------------------------------- helpers
    def _px(self, value: float) -> int:
        return int(round(value * self._scale))

    @staticmethod
    def _fields_for(
        job: Job, name_limit: int, sub_limit: Optional[int]
    ) -> Tuple[str, str, str, str, str]:
        badge_text, tone = badge_for(job)
        return (
            job.input_ext.upper(),
            ellipsize_middle(job.input_name, name_limit),
            input_subline(job, sub_limit),
            badge_text,
            tone,
        )

    def _state(self) -> Tuple:
        return self._fields + (self._hover_remove, self._busy, self._selected)

    def _refresh(self) -> None:
        state = self._state()
        if state != self._drawn_state:
            self._draw()

    # ------------------------------------------------------------- read-only
    @property
    def format_text(self) -> str:
        return self._fields[0]

    @property
    def name_text(self) -> str:
        return self._fields[1]

    @property
    def sub_text(self) -> str:
        return self._fields[2]

    @property
    def action_text(self) -> str:
        return self._fields[3]

    @property
    def remove_enabled(self) -> bool:
        return not self._busy

    @property
    def remove_color(self) -> str:
        """Colour of the red remove cross (dimmed while busy)."""
        return theme.DIM if self._busy else theme.RED

    @property
    def selected(self) -> bool:
        return self._selected

    # ------------------------------------------------------------- mutations
    def update_job(self, job: Job, name_limit: int, sub_limit: int) -> None:
        """Rebind this row in place to a (possibly re-planned) job."""
        self.job = job
        fields = self._fields_for(job, name_limit, sub_limit)
        if fields != self._fields:
            self._fields = fields
            self._refresh()

    def set_busy(self, busy: bool) -> None:
        if self._busy == busy:
            return
        self._busy = busy
        if busy:
            self._hover_remove = False
            self.configure(cursor="")
        self._refresh()

    def apply_text_limits(self, name_limit: int, sub_limit: int) -> None:
        """Re-fit the filename and detail line after the pane is resized."""
        fields = self._fields_for(self.job, name_limit, sub_limit)
        if fields != self._fields:
            self._fields = fields
            self._refresh()

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = bool(selected)
        self._refresh()

    def invoke_remove(self) -> None:
        """Programmatic equivalent of clicking the row's remove button."""
        if not self._busy:
            self._on_remove(self.job.id)

    def invoke_select(self) -> None:
        """Programmatic equivalent of clicking the row to show file details."""
        if self._on_select is not None:
            self._on_select(self.job.id)

    # ----------------------------------------------------------------- events
    def _on_configure(self, event) -> None:
        if event.width != self._row_width:
            self._row_width = event.width
            self._drawn_state = None
            self._refresh()

    def _in_remove_zone(self, x: int) -> bool:
        width = self._row_width or self._px(440)
        return x >= width - self._px(36)

    def _on_motion(self, event) -> None:
        hover = (not self._busy) and self._in_remove_zone(event.x)
        if hover != self._hover_remove:
            self._hover_remove = hover
            self.configure(cursor="hand2" if hover else "")
            self._refresh()

    def _on_leave(self, _event) -> None:
        if self._hover_remove:
            self._hover_remove = False
            self.configure(cursor="")
            self._refresh()

    def _on_click(self, event):
        if not self._busy and self._in_remove_zone(event.x):
            self._hover_remove = False
            self.configure(cursor="")
            self._on_remove(self.job.id)
            return "break"
        if self._on_select is not None:
            self._hover_remove = False
            self.configure(cursor="")
            self._on_select(self.job.id)
            return "break"
        return None

    # --------------------------------------------------------------- drawing
    def _draw(self) -> None:
        self.delete("all")
        px = self._px
        width = self._row_width if self._row_width > 1 else px(440)
        height = self._row_height
        center_y = height / 2.0
        format_text, name_text, sub_text, badge_text, tone = self._fields
        badge_bg, badge_fg = theme.TONES[tone]

        if self._selected:
            _round_rect(self, 0, 0, width, height, px(12), theme.ACCENT)
            inset = max(1, px(1.5))
            _round_rect(
                self,
                inset,
                inset,
                width - inset,
                height - inset,
                px(11),
                theme.SURFACE_2,
            )
        else:
            _round_rect(self, 0, 0, width, height, px(12), theme.SURFACE_2)

        format_left = px(12)
        format_right = format_left + px(46)
        _round_rect(
            self,
            format_left,
            center_y - px(13),
            format_right,
            center_y + px(13),
            px(7),
            theme.SURFACE_3,
        )
        self.create_text(
            (format_left + format_right) / 2.0,
            center_y,
            text=format_text,
            font=self._fonts.badge,
            fill=theme.TEXT_SOFT,
        )

        action_right = width - px(38)
        action_left = action_right - px(76)
        _round_rect(
            self,
            action_left,
            center_y - px(12),
            action_right,
            center_y + px(12),
            px(8),
            badge_bg,
        )
        self.create_text(
            (action_left + action_right) / 2.0,
            center_y,
            text=badge_text,
            font=self._fonts.badge,
            fill=badge_fg,
        )

        text_left = px(68)
        max_text_px = max(20, action_left - px(8) - text_left)
        self.create_text(
            text_left,
            px(21),
            text=_fit_px(name_text, self._fonts.body_bold, max_text_px),
            font=self._fonts.body_bold,
            fill=theme.TEXT,
            anchor="w",
        )
        self.create_text(
            text_left,
            px(42),
            text=_fit_px(sub_text, self._fonts.small, max_text_px),
            font=self._fonts.small,
            fill=theme.MUTED,
            anchor="w",
        )

        remove_center_x = width - px(22)
        if self._hover_remove and not self._busy:
            _round_rect(
                self,
                remove_center_x - px(14),
                center_y - px(14),
                remove_center_x + px(14),
                center_y + px(14),
                px(8),
                theme.RED_BG,
            )
        # Keep the remove cross visibly red on every input row; it is a small
        # destructive affordance, not a passive decoration.  It dims only while
        # a conversion run locks the list.
        self.create_text(
            remove_center_x,
            center_y - px(1),
            text="×",
            font=self._fonts.button,
            fill=self.remove_color,
        )
        self._drawn_state = self._state()


class OutputRow(tk.Canvas):
    """One planned output file with a live status pill, drawn on one canvas."""

    def __init__(
        self,
        master,
        job: Job,
        fonts: RowFonts,
        *,
        name_limit: int = 36,
        sub_limit: Optional[int] = None,
        scale: float = 1.0,
    ) -> None:
        self._scale = max(0.5, float(scale))
        self._row_height = self._px(62)
        super().__init__(
            master,
            height=self._row_height,
            width=100,
            bg=theme.SURFACE,
            highlightthickness=0,
            bd=0,
            relief="flat",
            takefocus=0,
        )
        self.job = job
        self._fonts = fonts
        self._row_width = 0

        self._format_text = job.output_ext.upper()
        self._name_text = ellipsize_middle(job.output_name, name_limit)
        self._default_sub = output_subline(job, sub_limit)
        self._status = JobStatus.PENDING
        self._status_text = "Ready"
        self._status_tone = "ready"
        self._sub_text = self._default_sub
        self._sub_color = theme.MUTED
        self._apply_status(JobStatus.PENDING, 0.0, "")
        self._drawn_state: Optional[Tuple] = None

        self.bind("<Configure>", self._on_configure)
        self._draw()

    # --------------------------------------------------------------- helpers
    def _px(self, value: float) -> int:
        return int(round(value * self._scale))

    def _apply_status(self, status: JobStatus, progress: float, message: str) -> None:
        self._status = status
        if status is JobStatus.PENDING:
            if self.job.action is Action.ANALYZE:
                text, tone = "Checking", "check"
            else:
                text, tone = "Ready", "ready"
        elif status is JobStatus.RUNNING:
            text, tone = f"{max(0, min(100, int(progress * 100)))}%", "running"
        elif status is JobStatus.DONE:
            text, tone = "Done", "done"
        elif status is JobStatus.FAILED:
            text, tone = "Failed", "failed"
        else:
            text, tone = "Cancelled", "cancelled"
        self._status_text = text
        self._status_tone = tone

        if status is JobStatus.FAILED and message:
            self._sub_text = ellipsize_middle(message, 48)
            self._sub_color = theme.RED
        elif status is JobStatus.CANCELLED:
            self._sub_text = "Not finished"
            self._sub_color = theme.AMBER
        else:
            self._sub_text = self._default_sub
            self._sub_color = theme.MUTED

    def _state(self) -> Tuple:
        return (
            self._format_text,
            self._name_text,
            self._sub_text,
            self._sub_color,
            self._status_text,
            self._status_tone,
        )

    def _refresh(self) -> None:
        state = self._state()
        if state != self._drawn_state:
            self._draw()

    # ------------------------------------------------------------- read-only
    @property
    def format_text(self) -> str:
        return self._format_text

    @property
    def name_text(self) -> str:
        return self._name_text

    @property
    def sub_text(self) -> str:
        return self._sub_text

    @property
    def sub_color(self) -> str:
        return self._sub_color

    @property
    def status_text(self) -> str:
        return self._status_text

    # ------------------------------------------------------------- mutations
    def update_job(
        self,
        job: Job,
        status: JobStatus,
        progress: float,
        message: str,
        name_limit: int,
        sub_limit: Optional[int],
    ) -> None:
        """Rebind this row to a re-planned job and refresh its display."""
        self.job = job
        self._format_text = job.output_ext.upper()
        self._name_text = ellipsize_middle(job.output_name, name_limit)
        self._default_sub = output_subline(job, sub_limit)
        self._apply_status(status, progress, message)
        self._refresh()

    def set_status(self, status: JobStatus, progress: float, message: str = "") -> None:
        self._apply_status(status, progress, message)
        self._refresh()

    def apply_text_limits(self, name_limit: int, sub_limit: int) -> None:
        """Re-fit the output name and source line after the pane is resized."""
        self._name_text = ellipsize_middle(self.job.output_name, name_limit)
        self._default_sub = output_subline(self.job, sub_limit)
        # Don't overwrite a failure message or the "Not finished" note, but
        # still redraw the resized name.
        if self._status not in (JobStatus.FAILED, JobStatus.CANCELLED):
            self._sub_text = self._default_sub
            self._sub_color = theme.MUTED
        self._refresh()

    # ---------------------------------------------------------------- events
    def _on_configure(self, event) -> None:
        if event.width != self._row_width:
            self._row_width = event.width
            self._drawn_state = None
            self._refresh()

    # --------------------------------------------------------------- drawing
    def _draw(self) -> None:
        self.delete("all")
        px = self._px
        width = self._row_width if self._row_width > 1 else px(440)
        height = self._row_height
        center_y = height / 2.0
        status_bg, status_fg = theme.TONES[self._status_tone]

        _round_rect(self, 0, 0, width, height, px(12), theme.SURFACE_2)

        format_left = px(12)
        format_right = format_left + px(46)
        _round_rect(
            self,
            format_left,
            center_y - px(13),
            format_right,
            center_y + px(13),
            px(7),
            theme.SURFACE_3,
        )
        self.create_text(
            (format_left + format_right) / 2.0,
            center_y,
            text=self._format_text,
            font=self._fonts.badge,
            fill=theme.TEXT_SOFT,
        )

        status_right = width - px(12)
        status_left = status_right - px(82)
        _round_rect(
            self,
            status_left,
            center_y - px(12),
            status_right,
            center_y + px(12),
            px(8),
            status_bg,
        )
        self.create_text(
            (status_left + status_right) / 2.0,
            center_y,
            text=self._status_text,
            font=self._fonts.badge,
            fill=status_fg,
        )

        text_left = px(68)
        max_text_px = max(20, status_left - px(8) - text_left)
        self.create_text(
            text_left,
            px(21),
            text=_fit_px(self._name_text, self._fonts.body_bold, max_text_px),
            font=self._fonts.body_bold,
            fill=theme.TEXT,
            anchor="w",
        )
        sub_text = _fit_px(
            self._sub_text,
            self._fonts.small,
            max_text_px,
            keep_end=self._status is JobStatus.FAILED,
        )
        self.create_text(
            text_left,
            px(42),
            text=sub_text,
            font=self._fonts.small,
            fill=self._sub_color,
            anchor="w",
        )
        self._drawn_state = self._state()


class FileDetailsWindow(ctk.CTkToplevel):
    """Non-modal window listing bitrate, encodings and tracks of one input."""

    def __init__(
        self,
        master,
        fonts: Fonts,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color=theme.BG)
        self._fonts = fonts
        self._on_close = on_close
        self._closing = False
        self._wrap_labels: list = []
        self._text_fragments: list = []
        self._stream_count = 0
        self.title("File details")
        self.geometry("600x620")
        self.minsize(420, 340)
        try:
            self.transient(master)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.close)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 10))
        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left", fill="x", expand=True)
        self.name_label = ctk.CTkLabel(
            titles,
            text="",
            font=fonts.card_title,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        )
        self.name_label.pack(anchor="w")
        self.path_label = ctk.CTkLabel(
            titles,
            text="",
            font=fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
            wraplength=450,
        )
        self.path_label.pack(anchor="w", pady=(2, 0))
        self.close_button = ctk.CTkButton(
            header,
            text="Close",
            command=self.close,
            width=68,
            height=30,
            corner_radius=9,
            fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=fonts.small_bold,
        )
        self.close_button.pack(side="right", anchor="n", padx=(10, 0))

        self.body = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0,
            border_width=0,
            scrollbar_fg_color="transparent",
            scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER_HOVER,
        )
        self.body.pack(fill="both", expand=True, padx=(20, 12), pady=(0, 18))
        self.bind("<Configure>", self._on_configure)

    # ------------------------------------------------------------- read-only
    @property
    def detail_text(self) -> str:
        """All displayed text, useful for accessibility checks and tests."""
        return "\n".join(self._text_fragments)

    @property
    def stream_count(self) -> int:
        return self._stream_count

    # ------------------------------------------------------------------ update
    def show_file(
        self,
        job: Job,
        info,
        *,
        analyzed: bool,
        probe_error: Optional[str] = None,
    ) -> None:
        """Display *job* and the latest FFprobe *info* (which may be pending)."""
        self.title(f"File details — {job.input_name}")
        self.name_label.configure(text=job.input_name)
        path_text = str(job.input_path)
        self.path_label.configure(text=path_text)
        self._text_fragments = [job.input_name, path_text]
        self._wrap_labels = []
        self._stream_count = 0
        self._clear_body()

        ext = job.input_ext or job.input_path.suffix.lower().lstrip(".")
        if not analyzed:
            self._add_notice(
                "Checking this file…",
                "FFprobe will report its container, bitrate and tracks once inspection finishes.",
            )
        elif info is None:
            detail = "FFprobe could not read this file."
            if probe_error:
                detail += f"\n{probe_error}"
            self._add_notice("Details unavailable", detail)

        if job.status is JobStatus.FAILED and job.message:
            self._add_notice("Last conversion failed", job.message)

        streams = detail_streams(info)
        self._stream_count = len(streams)

        self._add_summary(
            [
                ("Container", container_label(info, ext)),
                ("Overall bitrate", format_bitrate(info.bit_rate if info else None)),
                ("Duration", format_duration(info.duration if info else None)),
                ("Size", format_size(info.size if info else None)),
            ]
        )

        if streams:
            self._add_section_header(f"Streams inside ({len(streams)})")
            for position, stream in enumerate(streams, start=1):
                self._add_stream_card(position, stream)
        elif analyzed and info is not None:
            self._add_notice(
                "No tracks reported",
                "FFprobe did not list any audio, video or subtitle tracks for this file.",
            )

        try:
            self.deiconify()
            self.lift()
        except Exception:
            pass

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        callback = self._on_close
        try:
            self.destroy()
        except Exception:
            pass
        if callback is not None:
            callback()

    # ---------------------------------------------------------------- content
    def _clear_body(self) -> None:
        for child in list(self.body.winfo_children()):
            child.destroy()
        self._wrap_labels = []

    def _remember(self, text: str) -> None:
        if text:
            self._text_fragments.append(text)

    def _add_notice(self, title: str, detail: str) -> None:
        card = ctk.CTkFrame(
            self.body,
            fg_color=theme.SURFACE_2,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
        )
        card.pack(fill="x", pady=(0, 12))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=12)
        self._remember(title)
        self._remember(detail)
        ctk.CTkLabel(
            inner,
            text=title,
            font=self._fonts.body_bold,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        ).pack(fill="x")
        label = ctk.CTkLabel(
            inner,
            text=detail,
            font=self._fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
            wraplength=490,
        )
        label.pack(fill="x", pady=(4, 0))
        self._wrap_labels.append(label)

    def _add_summary(self, rows) -> None:
        card = ctk.CTkFrame(
            self.body,
            fg_color=theme.SURFACE,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
        )
        card.pack(fill="x", pady=(0, 14))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=12)
        inner.grid_columnconfigure(1, weight=1)
        for row_index, (label_text, value_text) in enumerate(rows):
            self._remember(label_text)
            self._remember(value_text)
            ctk.CTkLabel(
                inner,
                text=label_text.upper(),
                font=self._fonts.section,
                text_color=theme.ACCENT,
                anchor="w",
                height=14,
            ).grid(row=row_index * 2, column=0, sticky="w", padx=(0, 16), pady=(4, 0))
            ctk.CTkLabel(
                inner,
                text=value_text,
                font=self._fonts.body,
                text_color=theme.TEXT_SOFT,
                anchor="w",
                justify="left",
                wraplength=360,
            ).grid(row=row_index * 2 + 1, column=0, columnspan=2, sticky="w", pady=(0, 5))

    def _add_section_header(self, text: str) -> None:
        self._remember(text)
        ctk.CTkLabel(
            self.body,
            text=text,
            font=self._fonts.small_bold,
            text_color=theme.MUTED,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

    def _add_stream_card(self, position: int, stream) -> None:
        type_text = stream_type_label(stream)
        encoding_text = stream_encoding_label(stream)
        detail_text = stream_detail_text(stream)
        self._remember(type_text)
        self._remember(encoding_text)
        self._remember(detail_text)

        kind = (stream.kind or "").lower()
        if kind == "video":
            tone = "keep"
        elif kind == "audio":
            tone = "audio"
        elif kind == "subtitle":
            tone = "check"
        else:
            tone = "neutral"
        badge_bg, badge_fg = theme.TONES[tone]

        card = ctk.CTkFrame(
            self.body,
            fg_color=theme.SURFACE_2,
            corner_radius=12,
            border_width=1,
            border_color=theme.BORDER,
        )
        card.pack(fill="x", pady=(0, 8))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=10)

        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(
            head,
            text=type_text.upper(),
            font=self._fonts.badge,
            text_color=badge_fg,
            fg_color=badge_bg,
            corner_radius=7,
            height=22,
            width=max(56, len(type_text) * 8 + 20),
        ).pack(side="left")
        ctk.CTkLabel(
            head,
            text=encoding_text,
            font=self._fonts.body_bold,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        ).pack(side="left", padx=(10, 8), fill="x", expand=True)
        ctk.CTkLabel(
            head,
            text=f"#{position}",
            font=self._fonts.small_bold,
            text_color=theme.DIM,
            anchor="e",
        ).pack(side="right")

        detail = ctk.CTkLabel(
            inner,
            text=detail_text,
            font=self._fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
            wraplength=490,
        )
        detail.pack(fill="x", pady=(6, 0))
        self._wrap_labels.append(detail)

    def _on_configure(self, event) -> None:
        if event.widget is not self:
            return
        wrap = max(180, int(event.width) - 120)
        for index, label in enumerate(self._wrap_labels):
            try:
                label.configure(wraplength=wrap)
            except Exception:
                pass
        try:
            self.path_label.configure(wraplength=max(120, int(event.width) - 150))
        except Exception:
            pass


LICENSE_TEXT = """MIT License

Copyright (c) 2026 Jennifer Gunn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""


class AboutWindow(ctk.CTkToplevel):
    """About window with program/build information and scrollable license."""

    def __init__(
        self,
        master,
        fonts: Fonts,
        summary_text: str,
        license_text: str = LICENSE_TEXT,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color=theme.BG)
        self._fonts = fonts
        self._on_close = on_close
        self._closing = False
        self._summary_text = summary_text
        self._license_text = license_text
        self._wrap_labels: List[ctk.CTkLabel] = []
        self._text_fragments: List[str] = []

        self.title("About StereoFit")
        self.geometry("680x620")
        self.minsize(460, 360)
        try:
            self.transient(master)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.close)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 12))
        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            titles,
            text="About StereoFit",
            font=fonts.card_title,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles,
            text="Program information and open-source license.",
            font=fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
        ).pack(anchor="w", pady=(2, 0))
        self.close_button = ctk.CTkButton(
            header,
            text="Close",
            command=self.close,
            width=68,
            height=30,
            corner_radius=9,
            fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=fonts.small_bold,
        )
        self.close_button.pack(side="right", anchor="n", padx=(10, 0))

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=theme.SURFACE,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
            scrollbar_fg_color="transparent",
            scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER_HOVER,
        )
        self.scroll.pack(fill="both", expand=True, padx=20, pady=(0, 18))
        self.pane = self.scroll

        self.summary_label = ctk.CTkLabel(
            self.scroll,
            text=summary_text,
            font=fonts.body,
            text_color=theme.TEXT_SOFT,
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.summary_label.pack(fill="x", padx=18, pady=(16, 14))
        self._text_fragments.append(summary_text)
        self._wrap_labels.append(self.summary_label)

        ctk.CTkLabel(
            self.scroll,
            text="LICENSE",
            font=fonts.section,
            text_color=theme.ACCENT,
            anchor="w",
            justify="left",
            height=16,
        ).pack(fill="x", padx=18, pady=(0, 6))
        self._text_fragments.append("LICENSE")
        self.license_label = ctk.CTkLabel(
            self.scroll,
            text=license_text,
            font=fonts.small,
            text_color=theme.TEXT_SOFT,
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.license_label.pack(fill="x", padx=18, pady=(0, 18))
        self._text_fragments.append(license_text)
        self._wrap_labels.append(self.license_label)
        self.bind("<Configure>", self._on_configure)

    @property
    def text(self) -> str:
        return "\n".join(self._text_fragments)

    @property
    def detail_text(self) -> str:
        return self.text

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        callback = self._on_close
        try:
            self.destroy()
        except Exception:
            pass
        if callback is not None:
            callback()

    def _on_configure(self, event) -> None:
        if event.widget is not self:
            return
        wrap = max(220, int(event.width) - 100)
        for label in self._wrap_labels:
            try:
                label.configure(wraplength=wrap)
            except Exception:
                pass


HELP_TOPICS: Tuple[Tuple[str, Tuple[Tuple[str, Tuple[str, ...]], ...]], ...] = (
    (
        "Overview",
        (
            (
                "What StereoFit does",
                (
                    "StereoFit prepares video and audio files for a car stereo with "
                    "limited format support. It copies files your stereo can already "
                    "play and converts only the ones it cannot.",
                    "Nothing is written until you press Convert. The Input files and "
                    "Output files panes preview the complete plan first.",
                ),
            ),
            (
                "Safe by design",
                (
                    "Conversions and copies are written atomically. Failed or cancelled "
                    "jobs remove their incomplete temporary file, and existing files in "
                    "the output folder are never overwritten.",
                ),
            ),
        ),
    ),
    (
        "Adding files",
        (
            (
                "Adding media",
                (
                    "Drop files or folders onto the Input files card, or use Add files "
                    "and Add folder. Folders are scanned recursively; hidden folders, "
                    "system folders and the output folder itself are skipped.",
                    "The supported video and audio container extensions come from the "
                    "loaded blacklist. Unsupported files are ignored with a message.",
                ),
            ),
            (
                "Reviewing inputs",
                (
                    "Each row shows the container badge, file name, origin folder, "
                    "planned action (KEEP, CONVERT, AUDIO or CHECK) and a short reason "
                    "such as HEVC unticked or over 1920x1080.",
                    "Click a row to open File details with its container, overall "
                    "bitrate, duration, size and every video, audio, subtitle, data or "
                    "attachment track.",
                    "Use the small red cross on a row to remove one unintended file, "
                    "Remove kept to drop files that will only be copied unchanged, "
                    "or Clear to empty the whole input list.",
                ),
            ),
        ),
    ),
    (
        "Compatibility",
        (
            (
                "Containers and encodings",
                (
                    "Compatibility has two layers: the container extension (MP4, MKV, "
                    "WAV, ...) and the actual encoding families inside it (H.264, HEVC, "
                    "AAC, AC-3, FLAC, ...).",
                    "A file is copied unchanged only when its container and its primary "
                    "video and audio encodings are ticked and it fits the pass-through "
                    "limits: at most the selected MAX RESOLUTION (1920x1080 by "
                    "default, or none), 30 fps, 8-bit 4:2:0 video and stereo audio "
                    "up to 48 kHz.",
                    "Use the Video/Audio and Containers/Encodings selectors to tick "
                    "what your stereo plays. Unticked containers and encodings are "
                    "converted; the reason is shown under each input file name.",
                ),
            ),
            (
                "Locked items and Reset ticks",
                (
                    "The selected output container and the required output encodings "
                    "(H.264, AAC and MP3) are locked ticked. Reset ticks restores all "
                    "four lists to the loaded blacklist defaults.",
                ),
            ),
        ),
    ),
    (
        "Output and conversion",
        (
            (
                "Output formats",
                (
                    "Choose a video output container and an audio output container under "
                    "OUTPUT FORMAT in the Output files card. Each drop-down lists the "
                    "containers currently ticked in that kind's compatible list.",
                    "Defaults are MP4 for video and MP3 for audio. Tick another "
                    "compatible container such as MKV or FLAC and it immediately joins "
                    "the corresponding output format list.",
                    "Output files are placed flat in the output folder. Name collisions "
                    "get a suffix such as name (1).mp4 so nothing is overwritten.",
                ),
            ),
            (
                "Maximum resolution",
                (
                    "The MAX RESOLUTION menu under OUTPUT FORMAT caps converted and "
                    "passed-through video at 1080p (the default), 720p or 480p. No "
                    "limit disables the resolution check and keeps source dimensions "
                    "when converting. Files above a chosen limit are converted and "
                    "scaled down with their aspect ratio preserved; smaller videos are "
                    "never upscaled.",
                    "Choosing 720p or 480p forces larger compatible videos to be "
                    "re-encoded and scaled. Scaling can cause playback issues on some "
                    "stereos, so test a converted file before running a large batch. "
                    "A warning stays visible in the Output files card while a lower "
                    "limit is selected.",
                ),
            ),
            (
                "Audio only",
                (
                    "Tick Audio only to strip the video track from every video input "
                    "and save its audio in the selected audio output format. Compatible "
                    "audio inputs still pass through unchanged.",
                ),
            ),
            (
                "Destination folder",
                (
                    "The SAVE TO box shows the current output folder. Change picks "
                    "another folder or drive, and Open opens it in your file manager. "
                    "The folder is created when conversion starts if it does not exist.",
                ),
            ),
            (
                "Running a batch",
                (
                    "Added files are inspected with FFprobe in the background; Convert "
                    "stays disabled until every file has been checked. Press Convert "
                    "(or Ctrl+Enter) to run the batch.",
                    "Output rows show Checking, Ready, progress percentage, Done, Failed "
                    "or Cancelled. The footer shows overall progress and the final "
                    "summary.",
                ),
            ),
            (
                "Cancel and failures",
                (
                    "Cancel (or Esc) stops the current FFmpeg process, deletes its "
                    "incomplete temporary file and marks remaining jobs cancelled. "
                    "Completed outputs are kept.",
                    "A single failure does not stop the rest of the batch. When the "
                    "batch finishes with errors, a dialog lists them and each failed row "
                    "keeps its error message.",
                ),
            ),
        ),
    ),
    (
        "Menus and shortcuts",
        (
            (
                "File menu",
                (
                    "Save writes the current blacklist rules, compatibility ticks and "
                    "selected output formats to the blacklist file in use. Save As "
                    "writes them to a new JSON file and makes that file the current "
                    "blacklist. Load validates and loads another blacklist JSON file.",
                    "Loading a blacklist restores the compatibility ticks and output "
                    "formats saved in that file while keeping the output folder, "
                    "maximum resolution and Audio only preference.",
                ),
            ),
            (
                "Info menu",
                (
                    "About shows the program name, version, build information and the "
                    "project license in a scrollable pane. Help opens this categorized "
                    "guide.",
                ),
            ),
            (
                "Keyboard shortcuts",
                (
                    "Ctrl+O opens Add files. Ctrl+Enter starts a conversion when idle. "
                    "Esc cancels a running conversion.",
                ),
            ),
        ),
    ),
    (
        "Troubleshooting",
        (
            (
                "FFmpeg",
                (
                    "StereoFit needs FFmpeg and FFprobe on PATH. The header shows the "
                    "detected version. If they are missing, conversion is disabled and "
                    "the footer explains what to install.",
                ),
            ),
            (
                "Drag and drop",
                (
                    "If TkDND cannot load, the header shows Drag & drop unavailable. Add "
                    "files and Add folder still work. On Linux, TkDND needs the standard "
                    "X11 client libraries.",
                ),
            ),
            (
                "Problems with a file",
                (
                    "If FFprobe cannot inspect a file, its row shows inspection failed "
                    "and it is still converted. If conversion fails, the error appears "
                    "on the output row and in the completion dialog. Corrupt or "
                    "unsupported files cannot be converted.",
                ),
            ),
            (
                "Saved settings",
                (
                    "Compatibility ticks, output formats, maximum resolution, Audio "
                    "only and the output folder are saved per user. Saved ticks apply "
                    "only while the blacklist fingerprint matches, so loading another "
                    "blacklist starts from the ticks and output formats saved in that "
                    "file.",
                ),
            ),
        ),
    ),
)


class HelpWindow(ctk.CTkToplevel):
    """Categorized in-app help window with a topic sidebar and scrollable guide."""

    def __init__(
        self,
        master,
        fonts: Fonts,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color=theme.BG)
        self._fonts = fonts
        self._on_close = on_close
        self._closing = False
        self._wrap_labels: List[ctk.CTkLabel] = []
        self._text_fragments: List[str] = []
        self.category_buttons: Dict[str, ctk.CTkButton] = {}
        self.current_category: Optional[str] = None
        self.categories = [name for name, _sections in HELP_TOPICS]
        self._sections_by_category = dict(HELP_TOPICS)

        self.title("StereoFit Help")
        self.geometry("860x650")
        self.minsize(640, 440)
        try:
            self.transient(master)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.close)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 12))
        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            titles,
            text="StereoFit Help",
            font=fonts.card_title,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        ).pack(anchor="w")
        ctk.CTkLabel(
            titles,
            text="Choose a category to read about StereoFit's features.",
            font=fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            justify="left",
        ).pack(anchor="w", pady=(2, 0))
        self.close_button = ctk.CTkButton(
            header,
            text="Close",
            command=self.close,
            width=68,
            height=30,
            corner_radius=9,
            fg_color=theme.SURFACE_2,
            hover_color=theme.SURFACE_3,
            border_width=1,
            border_color=theme.BORDER,
            text_color=theme.TEXT,
            font=fonts.small_bold,
        )
        self.close_button.pack(side="right", anchor="n", padx=(10, 0))

        main = ctk.CTkFrame(self, fg_color="transparent")
        main.pack(fill="both", expand=True, padx=20, pady=(0, 18))
        main.grid_columnconfigure(1, weight=1)
        main.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(
            main,
            width=176,
            fg_color=theme.SURFACE,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
        )
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        sidebar.grid_propagate(False)
        ctk.CTkLabel(
            sidebar,
            text="CATEGORIES",
            font=fonts.section,
            text_color=theme.ACCENT,
            height=14,
            anchor="w",
        ).pack(fill="x", padx=14, pady=(14, 6))
        for name in self.categories:
            button = ctk.CTkButton(
                sidebar,
                text=name,
                command=lambda topic=name: self.select_category(topic),
                height=34,
                corner_radius=9,
                anchor="w",
                fg_color="transparent",
                hover_color=theme.SURFACE_3,
                text_color=theme.TEXT_SOFT,
                text_color_disabled=theme.DIM,
                font=fonts.small_bold,
            )
            button.pack(fill="x", padx=10, pady=(0, 4))
            self.category_buttons[name] = button

        self.body = ctk.CTkScrollableFrame(
            main,
            fg_color=theme.SURFACE,
            corner_radius=14,
            border_width=1,
            border_color=theme.BORDER,
            scrollbar_fg_color="transparent",
            scrollbar_button_color=theme.SURFACE_3,
            scrollbar_button_hover_color=theme.BORDER_HOVER,
        )
        self.body.grid(row=0, column=1, sticky="nsew")
        self.bind("<Configure>", self._on_configure)
        self.select_category(self.categories[0])

    # ------------------------------------------------------------- read-only
    @property
    def text(self) -> str:
        """All text in the currently selected help category."""
        return "\n".join(self._text_fragments)

    @property
    def content_text(self) -> str:
        return self.text

    # -------------------------------------------------------------- mutations
    def select_category(self, name: str) -> None:
        if name not in self._sections_by_category:
            return
        self.current_category = name
        for category, button in self.category_buttons.items():
            active = category == name
            button.configure(
                fg_color=theme.ACCENT if active else "transparent",
                hover_color=theme.ACCENT_HOVER if active else theme.SURFACE_3,
                text_color=theme.ACCENT_TEXT if active else theme.TEXT_SOFT,
            )
        self._render_category(name)
        try:
            self.body._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        callback = self._on_close
        try:
            self.destroy()
        except Exception:
            pass
        if callback is not None:
            callback()

    # --------------------------------------------------------------- drawing
    def _remember(self, text: str) -> None:
        if text:
            self._text_fragments.append(text)

    def _render_category(self, name: str) -> None:
        for child in list(self.body.winfo_children()):
            child.destroy()
        self._wrap_labels = []
        self._text_fragments = []

        self._remember(name)
        ctk.CTkLabel(
            self.body,
            text=name,
            font=self._fonts.card_title,
            text_color=theme.TEXT,
            anchor="w",
            justify="left",
        ).pack(fill="x", padx=18, pady=(16, 10))

        for heading, paragraphs in self._sections_by_category[name]:
            self._remember(heading)
            ctk.CTkLabel(
                self.body,
                text=heading,
                font=self._fonts.body_bold,
                text_color=theme.ACCENT,
                anchor="w",
                justify="left",
            ).pack(fill="x", padx=18, pady=(8, 4))
            for paragraph in paragraphs:
                self._remember(paragraph)
                label = ctk.CTkLabel(
                    self.body,
                    text=paragraph,
                    font=self._fonts.body,
                    text_color=theme.TEXT_SOFT,
                    anchor="w",
                    justify="left",
                    wraplength=520,
                )
                label.pack(fill="x", padx=18, pady=(0, 8))
                self._wrap_labels.append(label)

    def _on_configure(self, event) -> None:
        if event.widget is not self:
            return
        wrap = max(220, int(event.width) - 306)
        for label in self._wrap_labels:
            try:
                label.configure(wraplength=wrap)
            except Exception:
                pass


class EmptyState(ctk.CTkFrame):
    """Centered empty-state illustration for an empty list pane."""

    def __init__(
        self,
        master,
        fonts: Fonts,
        icon_text: str,
        title: str,
        subtitle: str,
        wrap: int = 330,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._fonts = fonts
        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.place(relx=0.5, rely=0.46, anchor="center")

        self.icon_box = ctk.CTkFrame(
            inner,
            width=64,
            height=64,
            corner_radius=18,
            fg_color=theme.ACCENT_SOFT,
            border_width=1,
            border_color=theme.ACCENT,
        )
        self.icon_box.pack(pady=(0, 16))
        self.icon_box.pack_propagate(False)
        self.icon_label = ctk.CTkLabel(
            self.icon_box,
            text=icon_text,
            font=fonts.empty_icon,
            text_color=theme.ACCENT,
        )
        self.icon_label.place(relx=0.5, rely=0.5, anchor="center")

        self.title_label = ctk.CTkLabel(
            inner,
            text=title,
            font=fonts.empty_title,
            text_color=theme.TEXT,
        )
        self.title_label.pack()

        self.subtitle_label = ctk.CTkLabel(
            inner,
            text=subtitle,
            font=fonts.empty_sub,
            text_color=theme.MUTED,
            justify="center",
            wraplength=wrap,
        )
        self.subtitle_label.pack(pady=(8, 0))


def make_scroll_list(master) -> ctk.CTkScrollableFrame:
    """A borderless, transparent scroll area used for the file lists."""
    return ctk.CTkScrollableFrame(
        master,
        fg_color="transparent",
        corner_radius=0,
        border_width=0,
        width=100,
        height=100,
        scrollbar_fg_color="transparent",
        scrollbar_button_color=theme.SURFACE_3,
        scrollbar_button_hover_color=theme.BORDER_HOVER,
    )


def make_card(master) -> ctk.CTkFrame:
    """Standard rounded card surface."""
    return ctk.CTkFrame(
        master,
        fg_color=theme.SURFACE,
        corner_radius=18,
        border_width=1,
        border_color=theme.BORDER,
    )


def step_header(master, fonts: Fonts, step: str, title: str) -> ctk.CTkFrame:
    """Numbered badge + card title, packed left-to-right."""
    row = ctk.CTkFrame(master, fg_color="transparent", height=30)
    badge = ctk.CTkLabel(
        row,
        text=step,
        width=26,
        height=26,
        corner_radius=8,
        fg_color=theme.ACCENT_SOFT,
        text_color=theme.ACCENT,
        font=fonts.step,
    )
    badge.pack(side="left", padx=(0, 10))
    label = ctk.CTkLabel(
        row,
        text=title,
        font=fonts.card_title,
        text_color=theme.TEXT,
        height=28,
    )
    label.pack(side="left")
    return row
