"""Reusable CustomTkinter widgets for the StereoFit window.

The file-row widgets are drawn on a single classic ``tk.Canvas`` each instead of
being composed from several CustomTkinter widgets.  A bulk queue can contain
hundreds of rows; avoiding dozens of nested canvases per row keeps adding,
ticking and removing files fast even for very large folders.
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional, Tuple

import customtkinter as ctk

from . import theme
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


def _fit_px(text: str, font: tkfont.Font, max_pixels: float) -> str:
    """Final pixel-level guard so text cannot reach a neighbouring pill."""
    if max_pixels <= 0:
        return ""
    if font.measure(text) <= max_pixels:
        return text
    ellipsis = "…"
    ellipsis_width = font.measure(ellipsis)
    if ellipsis_width >= max_pixels:
        return ""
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
        self._row_width = 0
        self._busy = False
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
        return self._fields + (self._hover_remove, self._busy)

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

    def invoke_remove(self) -> None:
        """Programmatic equivalent of clicking the row's remove button."""
        if not self._busy:
            self._on_remove(self.job.id)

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
        remove_color = theme.DIM if self._busy else (
            theme.RED if self._hover_remove else theme.MUTED
        )
        self.create_text(
            remove_center_x,
            center_y - px(1),
            text="×",
            font=self._fonts.button,
            fill=remove_color,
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
            self._sub_text = ellipsize_end(message, 48)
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
        self.create_text(
            text_left,
            px(42),
            text=_fit_px(self._sub_text, self._fonts.small, max_text_px),
            font=self._fonts.small,
            fill=self._sub_color,
            anchor="w",
        )
        self._drawn_state = self._state()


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
