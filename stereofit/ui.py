"""Reusable CustomTkinter widgets for the StereoFit window."""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from . import theme
from .models import Job, JobStatus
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
    """Small rounded status/action badge."""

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


class InputRow(ctk.CTkFrame):
    """One input file: format badge, name, planned action and remove button."""

    def __init__(
        self,
        master,
        job: Job,
        fonts: Fonts,
        on_remove: Callable[[int], None],
        *,
        name_limit: int = 36,
        sub_limit: Optional[int] = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=theme.SURFACE_2,
            corner_radius=12,
            border_width=1,
            border_color=theme.SURFACE_2,
            height=62,
        )
        self.job = job
        self._fonts = fonts
        self.grid_columnconfigure(1, weight=1)
        self.grid_propagate(False)
        self.pack_propagate(False)

        self.format_pill = Pill(
            self,
            job.input_ext.upper(),
            theme.SURFACE_3,
            theme.TEXT_SOFT,
            fonts.badge,
            width=46,
            height=26,
            corner_radius=7,
        )
        self.format_pill.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=12, sticky="w")

        self.name_label = ctk.CTkLabel(
            self,
            text=ellipsize_middle(job.input_name, name_limit),
            font=fonts.body_bold,
            text_color=theme.TEXT,
            anchor="w",
            height=20,
        )
        self.name_label.grid(row=0, column=1, sticky="sw", pady=(10, 0))

        self.sub_label = ctk.CTkLabel(
            self,
            text=input_subline(job, sub_limit),
            font=fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            height=16,
        )
        self.sub_label.grid(row=1, column=1, sticky="nw", pady=(1, 10))

        badge_text, tone = badge_for(job)
        badge_bg, badge_fg = theme.TONES[tone]
        self.action_pill = Pill(
            self,
            badge_text,
            badge_bg,
            badge_fg,
            fonts.badge,
            width=76,
            height=24,
        )
        self.action_pill.grid(row=0, column=2, rowspan=2, padx=(6, 4), pady=18, sticky="e")

        self.remove_button = ctk.CTkButton(
            self,
            text="×",
            width=28,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.RED_BG,
            text_color=theme.MUTED,
            text_color_disabled=theme.DIM,
            font=fonts.body_bold,
            command=lambda: on_remove(job.id),
        )
        self.remove_button.grid(row=0, column=3, rowspan=2, padx=(0, 8), pady=16, sticky="e")

    def set_busy(self, busy: bool) -> None:
        self.remove_button.configure(state="disabled" if busy else "normal")

    def apply_text_limits(self, name_limit: int, sub_limit: int) -> None:
        """Re-fit the filename and detail line after the pane is resized."""
        self.name_label.configure(text=ellipsize_middle(self.job.input_name, name_limit))
        self.sub_label.configure(text=input_subline(self.job, sub_limit))


class OutputRow(ctk.CTkFrame):
    """One planned output file with a live status pill."""

    def __init__(
        self,
        master,
        job: Job,
        fonts: Fonts,
        *,
        name_limit: int = 36,
        sub_limit: Optional[int] = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=theme.SURFACE_2,
            corner_radius=12,
            border_width=1,
            border_color=theme.SURFACE_2,
            height=62,
        )
        self.job = job
        self._fonts = fonts
        self._sub_limit = sub_limit
        self._default_sub = output_subline(job, sub_limit)
        self.grid_columnconfigure(1, weight=1)
        self.grid_propagate(False)
        self.pack_propagate(False)

        self.format_pill = Pill(
            self,
            job.output_ext.upper(),
            theme.SURFACE_3,
            theme.TEXT_SOFT,
            fonts.badge,
            width=46,
            height=26,
            corner_radius=7,
        )
        self.format_pill.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=12, sticky="w")

        self.name_label = ctk.CTkLabel(
            self,
            text=ellipsize_middle(job.output_name, name_limit),
            font=fonts.body_bold,
            text_color=theme.TEXT,
            anchor="w",
            height=20,
        )
        self.name_label.grid(row=0, column=1, sticky="sw", pady=(10, 0))

        self.sub_label = ctk.CTkLabel(
            self,
            text=self._default_sub,
            font=fonts.small,
            text_color=theme.MUTED,
            anchor="w",
            height=16,
        )
        self.sub_label.grid(row=1, column=1, sticky="nw", pady=(1, 10))

        bg, fg = theme.TONES["ready"]
        self.status_pill = Pill(
            self,
            "Ready",
            bg,
            fg,
            fonts.badge,
            width=82,
            height=24,
        )
        self.status_pill.grid(row=0, column=2, rowspan=2, padx=(6, 12), pady=18, sticky="e")

    def set_status(self, status: JobStatus, progress: float, message: str = "") -> None:
        if status is JobStatus.PENDING:
            text, tone = "Ready", "ready"
        elif status is JobStatus.RUNNING:
            text, tone = f"{max(0, min(100, int(progress * 100)))}%", "running"
        elif status is JobStatus.DONE:
            text, tone = "Done", "done"
        elif status is JobStatus.FAILED:
            text, tone = "Failed", "failed"
        else:
            text, tone = "Cancelled", "cancelled"
        bg, fg = theme.TONES[tone]
        self.status_pill.set(text, bg, fg)

        if status is JobStatus.FAILED and message:
            self.sub_label.configure(
                text=ellipsize_end(message, 48), text_color=theme.RED
            )
        elif status is JobStatus.CANCELLED:
            self.sub_label.configure(text="Not finished", text_color=theme.AMBER)
        else:
            self.sub_label.configure(text=self._default_sub, text_color=theme.MUTED)

    def apply_text_limits(self, name_limit: int, sub_limit: int) -> None:
        """Re-fit the output name and source line after the pane is resized."""
        self._sub_limit = sub_limit
        self.name_label.configure(text=ellipsize_middle(self.job.output_name, name_limit))
        self._default_sub = output_subline(self.job, sub_limit)
        # Don't overwrite a failure message or the "Not finished" note.
        if self.job.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
            self.sub_label.configure(text=self._default_sub)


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
