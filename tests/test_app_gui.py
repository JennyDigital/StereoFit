from __future__ import annotations

import _tkinter
import hashlib
import json
import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, List, Optional

import pytest

pytest.importorskip("customtkinter")
pytest.importorskip("tkinterdnd2")

from stereofit import __version__
from stereofit.compatibility import CompatibilityRules
from stereofit.ffmpeg_backend import FFmpegTools
from stereofit.media import AudioEncoding, MediaInfo, MediaStream, VideoEncoding
from stereofit.planner import analysis_count
from stereofit.settings import Preferences, SettingsStore, save_preferences


# Do not probe the display by creating a throwaway tk.Tk() root here:
# CustomTkinter 6 keeps global state tied to the first Tk root, and creating
# another root afterwards can make CTkScrollableFrame construction loop forever.
HAS_DISPLAY = True
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    HAS_DISPLAY = False
pytestmark = pytest.mark.skipif(not HAS_DISPLAY, reason="a graphical display is required for GUI tests")

if HAS_DISPLAY:
    from stereofit.app import StereoFitApp, parse_drop_data
    from stereofit.models import Action, JobStatus, MediaKind, RunSummary
    from stereofit.ui import InputRow, OutputRow


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def fake_tools_available() -> FFmpegTools:
    """Tools that look available so buttons enable, without ever being run."""
    return FFmpegTools(ffmpeg="fake-ffmpeg", ffprobe="fake-ffprobe", version="test")


AUDIO_EXTENSIONS = {
    "mp3", "wav", "flac", "m4a", "aac", "ogg", "oga", "opus", "wma", "aiff",
    "aif", "alac", "ac3", "amr", "ape", "mpc", "wv", "mka", "dts", "caf",
}
FAKE_VIDEO_INFO = MediaInfo(
    video=VideoEncoding(
        codec_name="h264",
        codec_group="h264",
        profile="High",
        pix_fmt="yuv420p",
        width=640,
        height=360,
        fps=30.0,
        bit_rate=900_000,
    ),
    audio=AudioEncoding(
        codec_name="aac",
        codec_group="aac",
        profile="LC",
        channels=2,
        sample_rate=48000,
        bit_rate=128_000,
    ),
    duration=1.0,
    container="QuickTime / MOV",
    format_name="mov,mp4,m4a,3gp,3g2,mj2",
    bit_rate=1_500_000,
    size=187_500,
    streams=(
        MediaStream(
            index=0,
            kind="video",
            codec_name="h264",
            codec_group="h264",
            profile="High",
            pix_fmt="yuv420p",
            width=640,
            height=360,
            fps=30.0,
            bit_rate=900_000,
        ),
        MediaStream(
            index=1,
            kind="audio",
            codec_name="aac",
            codec_group="aac",
            profile="LC",
            channels=2,
            channel_layout="stereo",
            sample_rate=48000,
            bit_rate=128_000,
            language="eng",
        ),
    ),
)
FAKE_AUDIO_INFO = MediaInfo(
    audio=AudioEncoding(
        codec_name="mp3",
        codec_group="mp3",
        channels=2,
        sample_rate=44100,
        bit_rate=128_000,
    ),
    duration=1.0,
    container="MP3 (MPEG audio layer 3)",
    format_name="mp3",
    bit_rate=128_000,
    size=16_000,
    streams=(
        MediaStream(
            index=0,
            kind="audio",
            codec_name="mp3",
            codec_group="mp3",
            channels=2,
            channel_layout="stereo",
            sample_rate=44100,
            bit_rate=128_000,
        ),
    ),
)


def fake_probe(path: Path) -> MediaInfo:
    """Fast deterministic replacement for FFprobe in GUI tests."""
    ext = path.suffix.lower().lstrip(".")
    return FAKE_AUDIO_INFO if ext in AUDIO_EXTENSIONS else FAKE_VIDEO_INFO


def wait_analyzed(app: StereoFitApp, timeout: float = 10.0) -> None:
    """Pump Tk events until background FFprobe analysis has finished."""
    pump_until(
        app,
        lambda: analysis_count(app._jobs) == 0 and not app._probe_pending_keys,
        timeout=timeout,
    )


def pump_events(app: StereoFitApp, limit: int = 200) -> None:
    """Process currently-due Tk events without blocking for future timers.

    ``app.update()`` can keep spinning if a rescheduled ``after()`` callback
    becomes due while it is still processing, which would prevent a test from
    pressing Cancel mid-conversion.
    """
    app.update_idletasks()
    for _ in range(limit):
        if not app.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
            break


def pump_until(app: StereoFitApp, predicate: Callable[[], bool], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for the GUI to reach the expected state")
        pump_events(app)
        time.sleep(0.01)
    pump_events(app)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def widget_state(widget) -> Optional[str]:
    """Read state from widgets whose cget() doesn't expose it (CTk 5.2 segmented button)."""
    try:
        return widget.cget("state")
    except ValueError:
        return getattr(widget, "_state", None)


_AUTO_PROBE = object()


@pytest.fixture
def app_factory(tmp_path: Path):
    created: List[StereoFitApp] = []
    counter = {"n": 0}

    def make(
        *,
        tools: Optional[FFmpegTools] = None,
        settings_path: Optional[Path] = None,
        probe_media=_AUTO_PROBE,
        **kwargs,
    ) -> StereoFitApp:
        counter["n"] += 1
        path = settings_path or (tmp_path / f"settings-{counter['n']}.json")
        if tools is None:
            tools = FFmpegTools(error="FFmpeg disabled in this test")
        if probe_media is _AUTO_PROBE:
            # Fake tools get the deterministic fake probe.  Tests that pass
            # real ffmpeg_tools must pass probe_media=None for real FFprobe.
            probe_media = fake_probe if tools.available else None
        app = StereoFitApp(
            settings_path=path,
            tools=tools,
            probe_media=probe_media,
            **kwargs,
        )
        # NOTE: do not withdraw the window.  CustomTkinter 6.0's scrollbar
        # redraw calls update_idletasks() and can loop forever on a withdrawn
        # root while CTkScrollableFrames are being built.
        app.update_idletasks()
        created.append(app)
        return app

    yield make

    for app in created:
        try:
            if app._busy:
                if app._engine is not None:
                    app._engine.cancel()
                deadline = time.monotonic() + 5
                while app._busy and time.monotonic() < deadline:
                    pump_events(app)
                    time.sleep(0.01)
            app._closing = True
            if app._poll_after_id is not None:
                try:
                    app.after_cancel(app._poll_after_id)
                except Exception:
                    pass
            try:
                app._shutdown_probes()
            except Exception:
                pass
            app.destroy()
        except Exception:
            pass


# ------------------------------------------------------------------- startup
def test_initial_state_and_compatibility_tabs(app_factory) -> None:
    app = app_factory()
    app.update()

    assert "StereoFit" in app.title()
    assert app._rules == CompatibilityRules.load()
    assert app._jobs == []
    assert app.convert_button.cget("text") == "Convert files"
    assert app.convert_button.cget("state") == "disabled"
    assert app.clear_button.cget("state") == "disabled"
    assert app.cancel_button.cget("state") == "disabled"
    # Empty states are shown instead of the scroll lists.
    assert app.input_empty.grid_info() and not app.input_scroll.grid_info()
    assert app.output_empty.grid_info() and not app.output_scroll.grid_info()
    # The blacklist is reflected in the header chip and default ticks.
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 64 unticked"
    assert app.ffmpeg_chip.cget("text") == "FFmpeg not found"
    assert "FFmpeg disabled in this test" in app.status_label.cget("text")

    # Video tab: only the MP4 output target is ticked, and it is locked.
    assert app._compat_tab == "video"
    assert app.compat_count_label.cget("text") == "1 of 25 ticked"
    assert app.compat_target_label.cget("text") == "Output · MP4"
    assert app._compat_vars["mp4"].get() is True
    assert app._compat_checks["mp4"].cget("state") == "disabled"
    assert app._compat_vars["mkv"].get() is False
    assert app._compat_checks["mkv"].cget("state") == "normal"
    assert app._compat_vars["avi"].get() is False
    assert app.compat_tab.get() == "Video"

    # Audio tab: MP3 and WAV start ticked, FLAC does not; MP3 is locked.
    app._on_compat_tab("Audio")
    app.compat_tab.set("Audio")
    app.update()
    assert app.compat_count_label.cget("text") == "2 of 20 ticked"
    assert app.compat_target_label.cget("text") == "Output · MP3"
    assert app._compat_vars["mp3"].get() is True
    assert app._compat_checks["mp3"].cget("state") == "disabled"
    assert app._compat_vars["wav"].get() is True
    assert app._compat_checks["wav"].cget("state") == "normal"
    assert app._compat_vars["flac"].get() is False
    assert "ogg" in app._compat_vars and "ogg" not in {
        ext for ext, var in app._compat_vars.items() if var.get()
    }

    # Audio encodings view: AAC and MP3 are locked on, PCM starts ticked,
    # AC-3/FLAC/etc. start unticked.
    app._on_compat_view("Encodings")
    app.compat_view.set("Encodings")
    app.update()
    assert app._compat_view == "encodings"
    assert app._compat_vars == {} and app._compat_checks == {}
    assert app.compat_count_label.cget("text") == "3 of 13 ticked"
    assert app.compat_target_label.cget("text") == "Locked · AAC + MP3"
    for codec_id in ("aac", "mp3"):
        assert app._compat_codec_vars[codec_id].get() is True
        assert app._compat_codec_checks[codec_id].cget("state") == "disabled"
    assert app._compat_codec_vars["pcm"].get() is True
    assert app._compat_codec_checks["pcm"].cget("state") == "normal"
    for codec_id in ("ac3", "eac3", "flac", "vorbis", "opus", "wma"):
        assert app._compat_codec_vars[codec_id].get() is False
        assert app._compat_codec_checks[codec_id].cget("state") == "normal"

    # Video encodings view: only H.264 is ticked and locked.
    app._on_compat_tab("Video")
    app.compat_tab.set("Video")
    app.update()
    assert app.compat_count_label.cget("text") == "1 of 13 ticked"
    assert app.compat_target_label.cget("text") == "Locked · H.264"
    assert app._compat_codec_vars["h264"].get() is True
    assert app._compat_codec_checks["h264"].cget("state") == "disabled"
    for codec_id in ("hevc", "mpeg4", "mpeg2", "vp9", "av1", "wmv"):
        assert app._compat_codec_vars[codec_id].get() is False
        assert app._compat_codec_checks[codec_id].cget("state") == "normal"

    # When TkDND is importable, the input card itself is a registered drop target.
    if app._dnd_ready:
        drop_binding = app.input_card.dnd_bind("<<Drop>>")
        assert drop_binding and "on_drop" in str(drop_binding)
        assert app.input_card.dnd_bind("<<DropTargetTypes>>")


def test_missing_ffmpeg_disables_conversion_but_not_planning(app_factory, tmp_path: Path) -> None:
    app = app_factory()
    touch(tmp_path / "in" / "movie.mkv")
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    app.add_paths([tmp_path / "in"])
    app.update()

    assert app.convert_button.cget("text") == "Convert 1 file"
    assert app.convert_button.cget("state") == "disabled"
    assert "FFmpeg disabled in this test" in app.status_label.cget("text")
    app.convert_button.invoke()
    app.update()
    assert app._busy is False


def test_saved_preferences_are_restored_in_the_ui(app_factory, tmp_path: Path, rules) -> None:
    settings_path = tmp_path / "saved-settings.json"
    saved_out = tmp_path / "Saved Out"
    save_preferences(
        SettingsStore(settings_path),
        Preferences(
            compatible_video={"mp4", "mkv"},
            compatible_audio={"mp3", "wav", "flac"},
            compatible_video_codecs={"h264", "hevc"},
            compatible_audio_codecs={"aac", "mp3", "pcm", "flac"},
            audio_only=True,
            output_dir=saved_out,
        ),
        rules,
    )

    app = app_factory(settings_path=settings_path, tools=fake_tools_available())
    app.update()

    assert app._prefs.audio_only is True
    assert app.audio_var.get() is True
    # Four saved ticks differ from the blacklist defaults (MKV, FLAC container,
    # HEVC and FLAC encoding), so the header count reflects the live boxes.
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 60 unticked"
    assert app._prefs.output_dir == saved_out
    assert "Saved Out" in app.output_path_label.cget("text")
    assert app._compat_tab == "audio"
    assert app.compat_tab.get() == "Audio"
    assert app._compat_vars["flac"].get() is True
    assert app._compat_vars["ogg"].get() is False
    assert app._compat_vars["mp3"].get() is True and app._compat_checks["mp3"].cget("state") == "disabled"

    # Saved encoding ticks are restored as well.
    app._on_compat_view("Encodings")
    app.compat_view.set("Encodings")
    app.update()
    assert app._compat_codec_vars["flac"].get() is True
    assert app._compat_codec_vars["pcm"].get() is True
    assert app._compat_codec_vars["ac3"].get() is False
    assert app._compat_codec_vars["aac"].get() is True
    assert app._compat_codec_checks["aac"].cget("state") == "disabled"
    assert app.compat_count_label.cget("text") == "4 of 13 ticked"
    assert app.compat_target_label.cget("text") == "Locked · AAC + MP3"

    app._on_compat_view("Containers")
    app.compat_view.set("Containers")
    app.update()

    # Switching audio-only off returns to the Video tab with saved ticks intact.
    app.audio_check.toggle()
    app.update()
    assert app._prefs.audio_only is False
    assert app._compat_tab == "video"
    assert app.compat_tab.get() == "Video"
    assert app._compat_view == "containers"
    assert app._compat_vars["mkv"].get() is True
    assert app._compat_vars["avi"].get() is False
    assert app.compat_count_label.cget("text") == "2 of 25 ticked"


# ------------------------------------------------------------- drops & lists
def test_parse_drop_data_handles_tcl_lists_and_raw_spaces(tmp_path: Path) -> None:
    first = touch(tmp_path / "Holiday Day 1" / "clip one.mkv")
    second = touch(tmp_path / "Holiday Day 1" / "clip two.mp4")
    tcl_list = "{" + str(first) + "} {" + str(second) + "}"

    assert parse_drop_data(tcl_list) == [first, second]
    assert parse_drop_data(str(first)) == [first]
    assert parse_drop_data("") == []
    assert parse_drop_data(None) == []
    assert parse_drop_data("   ") == []
    assert parse_drop_data("/does/not/exist", splitlist=lambda data: data.split()) == [
        Path("/does/not/exist")
    ]


def test_drop_event_populates_both_panes_and_live_plan(app_factory, tmp_path: Path) -> None:
    app = app_factory(tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "Holiday Day 1"
    clip = touch(folder / "clip one.mkv", b"mkv")
    song = touch(folder / "song.flac", b"flac")
    compatible = touch(folder / "keep.mp4", b"mp4")

    data = " ".join("{" + str(path) + "}" for path in (clip, song, compatible))
    result = app._on_drop(SimpleNamespace(data=data, action="copy"))
    app.update()
    wait_analyzed(app)

    assert result == "copy"
    assert app._busy is False
    # Dropped paths are processed in the order they appear in the Tcl list.
    assert [job.input_name for job in app._jobs] == ["clip one.mkv", "song.flac", "keep.mp4"]
    assert [(job.output_name, job.action) for job in app._jobs] == [
        ("clip one.mp4", Action.CONVERT_VIDEO),
        ("song.mp3", Action.CONVERT_AUDIO),
        ("keep.mp4", Action.COPY),
    ]
    assert app.convert_button.cget("text") == "Convert 2 · Copy 1"
    assert not app.input_empty.grid_info() and app.input_scroll.grid_info()
    assert not app.output_empty.grid_info() and app.output_scroll.grid_info()
    assert len(app._input_rows) == 3 and len(app._output_rows) == 3
    assert [row.job.output_name for row in app._output_rows.values()] == [
        "clip one.mp4",
        "song.mp3",
        "keep.mp4",
    ]
    assert [row.action_text for row in app._input_rows] == [
        "CONVERT",
        "CONVERT",
        "KEEP",
    ]
    assert app._input_rows[0].format_text == "MKV"
    assert [row.format_text for row in app._output_rows.values()] == [
        "MP4",
        "MP3",
        "MP4",
    ]
    assert all(row.status_text == "Ready" for row in app._output_rows.values())
    # Dropping the same files again does not duplicate them.
    app._on_drop(SimpleNamespace(data=data, action="copy"))
    app.update()
    assert len(app._jobs) == 3
    assert "already in the list" in app.status_label.cget("text")


# -------------------------------------------------- ticks, audio-only, remove
def test_ticks_reset_audio_only_remove_and_clear_wiring(app_factory, tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    app = app_factory(settings_path=settings_path, tools=fake_tools_available())
    out = tmp_path / "out"
    app._prefs.output_dir = out
    app._refresh_plan()
    folder = tmp_path / "Media"
    for name in ("clip one.mkv", "clip.mp4", "song.flac", "tune.mp3", "voice.wav"):
        touch(folder / name)
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    assert app.convert_button.cget("text") == "Convert 2 · Copy 3"
    assert app.convert_button.cget("state") == "normal"
    assert [job.output_name for job in app._jobs] == [
        "clip one.mp4",
        "clip.mp4",
        "song.mp3",
        "tune.mp3",
        "voice.wav",
    ]

    # Ticking MKV makes it compatible -> converted list shrinks; setting persists.
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app._compat_vars["mkv"].get() is True
    assert app.compat_count_label.cget("text") == "2 of 25 ticked"
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 63 unticked"
    assert app._jobs[0].action is Action.COPY
    assert app.convert_button.cget("text") == "Convert 1 · Copy 4"
    saved = SettingsStore(settings_path).load()
    assert "mkv" in saved["compatible_video"]
    assert saved["blacklist_fingerprint"] == app._rules.fingerprint

    # Reset restores the blacklist defaults.
    app.reset_button.invoke()
    app.update()
    assert app._compat_vars["mkv"].get() is False
    assert app.compat_count_label.cget("text") == "1 of 25 ticked"
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 64 unticked"
    assert app._jobs[0].action is Action.CONVERT_VIDEO
    assert app.convert_button.cget("text") == "Convert 2 · Copy 3"
    assert "mkv" not in SettingsStore(settings_path).load()["compatible_video"]
    assert "blacklist defaults" in app.status_label.cget("text")

    # Ticking an encoding works the same way and persists separately.
    app._on_compat_view("Encodings")
    app.compat_view.set("Encodings")
    app.update()
    assert app.compat_count_label.cget("text") == "1 of 13 ticked"
    app._compat_codec_checks["hevc"].toggle()
    app.update()
    assert app._compat_codec_vars["hevc"].get() is True
    assert app.compat_count_label.cget("text") == "2 of 13 ticked"
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 63 unticked"
    saved = SettingsStore(settings_path).load()
    assert "hevc" in saved["compatible_video_codecs"]
    assert "h264" in saved["compatible_video_codecs"]

    # Reset also restores encoding ticks (and leaves us on the current view).
    app.reset_button.invoke()
    app.update()
    assert app._compat_codec_vars["hevc"].get() is False
    assert app.compat_count_label.cget("text") == "1 of 13 ticked"
    assert "hevc" not in SettingsStore(settings_path).load()["compatible_video_codecs"]
    app._on_compat_view("Containers")
    app.compat_view.set("Containers")
    app.update()

    # Audio-only strips every video, switches to the Audio tab and saves the flag.
    app.audio_check.toggle()
    app.update()
    assert app._prefs.audio_only is True
    assert app.audio_var.get() is True
    assert app._compat_tab == "audio"
    assert app.compat_tab.get() == "Audio"
    assert app.compat_target_label.cget("text") == "Output · MP3"
    assert app._compat_vars["mp3"].get() is True and app._compat_checks["mp3"].cget("state") == "disabled"
    assert [(job.output_name, job.action, job.removes_video) for job in app._jobs] == [
        ("clip one.mp3", Action.CONVERT_AUDIO, True),
        ("clip.mp3", Action.CONVERT_AUDIO, True),
        ("song.mp3", Action.CONVERT_AUDIO, False),
        ("tune.mp3", Action.COPY, False),
        ("voice.wav", Action.COPY, False),
    ]
    assert app.convert_button.cget("text") == "Convert 3 · Copy 2"
    assert app._input_rows[0].action_text == "AUDIO"
    assert "video removed" in app._input_rows[0].sub_text
    assert [row.format_text for row in app._output_rows.values()] == [
        "MP3",
        "MP3",
        "MP3",
        "MP3",
        "WAV",
    ]
    saved = SettingsStore(settings_path).load()
    assert saved["audio_only"] is True
    assert "Audio only is on" in app.status_label.cget("text")

    # Removing the first input through its row button re-plans the rest.
    app._input_rows[0].invoke_remove()
    app.update()
    assert [job.input_name for job in app._jobs] == [
        "clip.mp4",
        "song.flac",
        "tune.mp3",
        "voice.wav",
    ]
    assert app.convert_button.cget("text") == "Convert 2 · Copy 2"
    assert [job.id for job in app._jobs] == [1, 2, 3, 4]

    # Unticking audio-only returns to the Video tab.
    app.audio_check.toggle()
    app.update()
    assert app._prefs.audio_only is False
    assert app._compat_tab == "video"
    assert app.convert_button.cget("text") == "Convert 1 · Copy 3"
    assert SettingsStore(settings_path).load()["audio_only"] is False

    # Clear empties both panes and restores the empty states.
    app.clear_button.invoke()
    app.update()
    assert app._jobs == [] and app._inputs == []
    assert app.convert_button.cget("text") == "Convert files"
    assert app.convert_button.cget("state") == "disabled"
    assert app.clear_button.cget("state") == "disabled"
    assert app.input_empty.grid_info() and not app.input_scroll.grid_info()
    assert app.output_empty.grid_info() and not app.output_scroll.grid_info()


def test_remove_kept_button_drops_only_copy_rows(app_factory, tmp_path: Path) -> None:
    app = app_factory(tools=fake_tools_available())
    out = tmp_path / "out"
    app._prefs.output_dir = out
    app._refresh_plan()
    folder = tmp_path / "Media"
    for name in ("clip one.mkv", "clip.mp4", "song.flac", "tune.mp3", "voice.wav"):
        touch(folder / name)
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)

    assert app.remove_kept_button.cget("text") == "Remove kept"
    assert app.remove_kept_button.cget("state") == "normal"
    assert [row.action_text for row in app._input_rows] == [
        "CONVERT",
        "KEEP",
        "CONVERT",
        "KEEP",
        "KEEP",
    ]

    app.remove_kept_button.invoke()
    app.update()

    assert [job.input_name for job in app._jobs] == ["clip one.mkv", "song.flac"]
    assert [job.action for job in app._jobs] == [
        Action.CONVERT_VIDEO,
        Action.CONVERT_AUDIO,
    ]
    assert [item.path.name for item in app._inputs] == ["clip one.mkv", "song.flac"]
    assert [row.action_text for row in app._input_rows] == ["CONVERT", "CONVERT"]
    assert [row.name_text for row in app._output_rows.values()] == [
        "clip one.mp4",
        "song.mp3",
    ]
    assert app.convert_button.cget("text") == "Convert 2 files"
    assert app.remove_kept_button.cget("state") == "disabled"
    assert "Removed 3 kept files." in app.status_label.cget("text")

    # Clicking again with nothing kept left is a no-op.
    app._remove_kept_inputs()
    app.update()
    assert len(app._jobs) == 2

    # Kept files can also be dropped while a details window is open.
    app._show_details(1)
    app.update()
    assert app._details_window is not None
    app._compat_checks["mkv"].toggle()
    app.update()
    assert [row.action_text for row in app._input_rows] == ["KEEP", "CONVERT"]
    assert app.remove_kept_button.cget("state") == "normal"
    app.remove_kept_button.invoke()
    app.update()
    assert app._details_window is None
    assert [job.input_name for job in app._jobs] == ["song.flac"]
    assert "Removed 1 kept file." in app.status_label.cget("text")


def test_max_resolution_menu_warns_replans_and_persists(
    app_factory, tmp_path: Path
) -> None:
    settings_path = tmp_path / "settings.json"

    def hd_probe(path: Path) -> MediaInfo:
        info = fake_probe(path)
        if info.video is not None:
            return replace(
                info, video=replace(info.video, width=1920, height=1080)
            )
        return info

    app = app_factory(
        settings_path=settings_path,
        tools=fake_tools_available(),
        probe_media=hd_probe,
    )
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    app.update()

    assert app.max_resolution_menu.cget("values") == [
        "1080p",
        "720p",
        "480p",
        "No limit",
    ]
    assert app.max_resolution_menu.get() == "1080p"
    assert app.resolution_menu is app.max_resolution_menu
    assert not app.resolution_warning.winfo_manager()

    touch(tmp_path / "in" / "big.mp4")
    app.add_paths([tmp_path / "in"])
    app.update()
    wait_analyzed(app)
    assert app._jobs[0].action is Action.COPY
    assert app._jobs[0].max_resolution == "1080p"

    app.max_resolution_menu._select("720p")
    app.update()

    assert app._prefs.max_resolution == "720p"
    assert app.max_resolution_menu.get() == "720p"
    assert app._jobs[0].action is Action.CONVERT_VIDEO
    assert app._jobs[0].reason == "over 1280x720"
    assert app._jobs[0].max_resolution == "720p"
    assert app.resolution_warning.winfo_manager()
    assert "Scaling to 720p" in app.resolution_warning.cget("text")
    assert "playback issues" in app.resolution_warning.cget("text")
    assert "Scaling can cause playback issues" in app.status_label.cget("text")
    assert SettingsStore(settings_path).load()["max_resolution"] == "720p"

    # Unsupported values are refused without changing the selection.
    app.set_max_resolution("4k")
    app.update()
    assert app._prefs.max_resolution == "720p"
    assert app.max_resolution_menu.get() == "720p"
    assert "not a supported maximum resolution" in app.status_label.cget("text")

    # The choice and warning are restored in a fresh window.
    app.destroy()
    restored = app_factory(
        settings_path=settings_path,
        tools=fake_tools_available(),
        probe_media=hd_probe,
    )
    restored.update()
    assert restored._prefs.max_resolution == "720p"
    assert restored.max_resolution_menu.get() == "720p"
    assert restored.resolution_warning.winfo_manager()
    assert "Scaling to 720p" in restored.resolution_warning.cget("text")

    restored.set_max_resolution("1080p")
    restored.update()
    assert restored._prefs.max_resolution == "1080p"
    assert restored.max_resolution_menu.get() == "1080p"
    assert not restored.resolution_warning.winfo_manager()
    assert "Maximum resolution set to 1080p." in restored.status_label.cget("text")
    assert SettingsStore(settings_path).load()["max_resolution"] == "1080p"

    restored.add_paths([tmp_path / "in"])
    restored.update()
    wait_analyzed(restored)
    restored.max_resolution_menu._select("No limit")
    restored.update()
    assert restored._prefs.max_resolution == "none"
    assert restored.max_resolution_menu.get() == "No limit"
    assert restored._jobs[0].action is Action.COPY
    assert restored._jobs[0].max_resolution == "none"
    assert not restored.resolution_warning.winfo_manager()
    assert "Maximum resolution set to No limit." in restored.status_label.cget("text")
    assert SettingsStore(settings_path).load()["max_resolution"] == "none"


def test_rows_update_in_place_instead_of_being_rebuilt(app_factory, tmp_path: Path) -> None:
    app = app_factory(tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "in"
    for name in ("a.mkv", "b.mp4", "c.flac"):
        touch(folder / name)
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    input_paths = [str(row) for row in app._input_rows]
    output_paths = [str(row) for row in app._output_rows.values()]
    assert len(input_paths) == 3 and len(output_paths) == 3
    assert app.convert_button.cget("text") == "Convert 2 · Copy 1"

    # Ticking a format updates the existing row widgets, without recreating them.
    app._compat_checks["mkv"].toggle()
    app.update()
    assert [str(row) for row in app._input_rows] == input_paths
    assert [str(row) for row in app._output_rows.values()] == output_paths
    assert [row.action_text for row in app._input_rows] == ["KEEP", "KEEP", "CONVERT"]
    assert [row.name_text for row in app._output_rows.values()] == ["a.mkv", "b.mp4", "c.mp3"]
    assert [row.format_text for row in app._output_rows.values()] == ["MKV", "MP4", "MP3"]

    # Removing the first file rebinds the survivors in place and drops only the last row.
    app._input_rows[0].invoke_remove()
    app.update()
    assert [row.job.input_name for row in app._input_rows] == ["b.mp4", "c.flac"]
    assert [str(row) for row in app._input_rows] == input_paths[:2]
    assert [str(row) for row in app._output_rows.values()] == output_paths[:2]
    assert list(app._output_rows) == [1, 2]
    assert [row.name_text for row in app._output_rows.values()] == ["b.mp4", "c.mp3"]
    assert [row.status_text for row in app._output_rows.values()] == ["Ready", "Ready"]

    # Toggling Audio only reuses the same canvases and redraws them as MP3 outputs.
    app.audio_check.toggle()
    app.update()
    assert [str(row) for row in app._input_rows] == input_paths[:2]
    assert [str(row) for row in app._output_rows.values()] == output_paths[:2]
    assert [row.action_text for row in app._input_rows] == ["AUDIO", "CONVERT"]
    assert [row.name_text for row in app._output_rows.values()] == ["b.mp3", "c.mp3"]
    assert [row.format_text for row in app._output_rows.values()] == ["MP3", "MP3"]
    assert "video removed" in app._input_rows[0].sub_text

    # Removing everything destroys the rows and restores the empty states.
    app.clear_button.invoke()
    app.update()
    assert app._input_rows == [] and app._output_rows == {}
    assert app.input_empty.grid_info() and not app.input_scroll.grid_info()
    assert app.output_empty.grid_info() and not app.output_scroll.grid_info()


def test_files_show_checking_while_encodings_are_analyzed(app_factory, tmp_path: Path) -> None:
    gate = threading.Event()

    def slow_probe(path: Path) -> MediaInfo:
        gate.wait(timeout=5.0)
        return fake_probe(path)

    app = app_factory(tools=fake_tools_available(), probe_media=slow_probe)
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "in"
    touch(folder / "clip.mp4")
    touch(folder / "song.flac")
    app.add_paths([folder])
    app.update()
    pump_events(app)

    # While probes are blocked, rows are placeholders and Convert is disabled.
    assert [job.action for job in app._jobs] == [Action.ANALYZE, Action.ANALYZE]
    assert app.convert_button.cget("text") == "Analyzing 2 files…"
    assert app.convert_button.cget("state") == "disabled"
    assert [row.action_text for row in app._input_rows] == ["CHECK", "CHECK"]
    assert all(row.sub_text == "Checking encodings…" for row in app._input_rows)
    assert [row.status_text for row in app._output_rows.values()] == ["Checking", "Checking"]
    assert all(
        row.sub_text == "Waiting for encoding check"
        for row in app._output_rows.values()
    )
    assert app.clear_button.cget("state") == "normal"
    assert app._compat_checks["mkv"].cget("state") == "normal"

    # A keyboard/shortcut start is refused until every file has been analyzed.
    app._start_conversion()
    assert app._busy is False

    gate.set()
    wait_analyzed(app)
    assert [(job.input_name, job.action, job.reason) for job in app._jobs] == [
        ("clip.mp4", Action.COPY, ""),
        ("song.flac", Action.CONVERT_AUDIO, "FLAC unticked"),
    ]
    assert [row.action_text for row in app._input_rows] == ["KEEP", "CONVERT"]
    assert [row.status_text for row in app._output_rows.values()] == ["Ready", "Ready"]
    assert app.convert_button.cget("text") == "Convert 1 · Copy 1"
    assert app.convert_button.cget("state") == "normal"
    assert "unticked containers and encodings" in app.status_label.cget("text")


# ------------------------------------------------------------ real conversions
def test_gui_conversion_flow_end_to_end(
    app_factory, tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "input"
    clip = media_factory.video(src / "Trip" / "clip.mp4", duration=0.5)
    media_factory.video(src / "Trip" / "movie.mkv", duration=0.5)
    media_factory.audio(src / "Music" / "song.flac", duration=0.5)
    tune = media_factory.audio(src / "Music" / "tune.mp3", duration=0.5)
    out = tmp_path / "output"
    app = app_factory(tools=ffmpeg_tools, probe_media=None)
    app._prefs.output_dir = out
    app._refresh_plan()
    app.add_paths([src])
    app.update()
    wait_analyzed(app)
    assert app.convert_button.cget("text") == "Convert 2 · Copy 2"
    assert app.convert_button.cget("state") == "normal"
    # Folders are walked depth-first with names sorted case-insensitively:
    # Music/ is visited before Trip/.
    assert [job.output_name for job in app._jobs] == [
        "song.mp3",
        "tune.mp3",
        "clip.mp4",
        "movie.mp4",
    ]

    app.convert_button.invoke()
    # Running state (checked before pumping Tk events, since the batch is tiny):
    # action buttons are locked, Cancel is available, button shows progress mode.
    assert app._busy is True
    assert app.convert_button.cget("text") == "Converting…"
    assert app.convert_button.cget("state") == "disabled"
    assert app.cancel_button.cget("state") == "normal"
    assert app.add_files_button.cget("state") == "disabled"
    assert app.add_folder_button.cget("state") == "disabled"
    assert app.change_output_button.cget("state") == "disabled"
    assert app.reset_button.cget("state") == "disabled"
    assert app.audio_check.cget("state") == "disabled"
    assert widget_state(app.compat_tab) == "disabled"
    assert widget_state(app.compat_view) == "disabled"
    # The segmented button's own state is private on CTk 5.2; verify the
    # clickable segment buttons were actually disabled too.
    assert all(button.cget("state") == "disabled" for button in app.compat_tab._buttons_dict.values())
    assert all(button.cget("state") == "disabled" for button in app.compat_view._buttons_dict.values())
    assert app.clear_button.cget("state") == "disabled"
    assert all(not row.remove_enabled for row in app._input_rows)
    assert app._compat_checks["mkv"].cget("state") == "disabled"
    assert app._compat_checks["mp4"].cget("state") == "disabled"

    pump_until(app, lambda: not app._busy, timeout=60)

    assert sorted(p.name for p in out.iterdir()) == ["clip.mp4", "movie.mp4", "song.mp3", "tune.mp3"]
    assert sha256(out / "clip.mp4") == sha256(clip)
    assert sha256(out / "tune.mp3") == sha256(tune)
    assert not (out / "clip.part.mp4").exists()
    assert all(not p.name.startswith(".") for p in out.iterdir())

    status = app.status_label.cget("text")
    assert status.startswith("Finished in ")
    assert "2 converted" in status and "2 copied" in status
    assert app.status_label.cget("text_color") == "#34D399"
    assert app.percent_label.cget("text") == "100%"
    assert app.progress_bar.get() == pytest.approx(1.0)
    assert all(job.status is JobStatus.DONE for job in app._jobs)
    assert all(job.progress == 1.0 for job in app._jobs)
    assert [row.status_text for row in app._output_rows.values()] == ["Done"] * 4
    assert [row.status_text for row in app._output_rows.values() if isinstance(row, OutputRow)] == [
        "Done"
    ] * 4

    # Controls are restored after the run.
    assert app._busy is False
    assert app.convert_button.cget("text") == "Convert 2 · Copy 2"
    assert app.convert_button.cget("state") == "normal"
    assert app.cancel_button.cget("state") == "disabled"
    assert app.add_files_button.cget("state") == "normal"
    assert app.add_folder_button.cget("state") == "normal"
    assert app.change_output_button.cget("state") == "normal"
    assert app.reset_button.cget("state") == "normal"
    assert app.audio_check.cget("state") == "normal"
    assert widget_state(app.compat_tab) == "normal"
    assert widget_state(app.compat_view) == "normal"
    assert all(button.cget("state") == "normal" for button in app.compat_tab._buttons_dict.values())
    assert all(button.cget("state") == "normal" for button in app.compat_view._buttons_dict.values())
    assert app.clear_button.cget("state") == "normal"
    assert all(row.remove_enabled for row in app._input_rows)
    assert app._compat_checks["mkv"].cget("state") == "normal"
    assert app._compat_checks["mp4"].cget("state") == "disabled"
    assert all(isinstance(row, InputRow) for row in app._input_rows)


def test_gui_audio_only_flow_writes_only_audio_outputs(
    app_factory, tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "input"
    media_factory.video(src / "clip.mp4", duration=0.5)
    tune = media_factory.audio(src / "tune.mp3", duration=0.5)
    out = tmp_path / "audio-output"
    app = app_factory(tools=ffmpeg_tools, probe_media=None)
    app._prefs.output_dir = out
    app._refresh_plan()
    app.add_paths([src])
    app.update()
    wait_analyzed(app)
    app.audio_check.toggle()
    app.update()
    assert app.convert_button.cget("text") == "Convert 1 · Copy 1"
    assert [job.output_name for job in app._jobs] == ["clip.mp3", "tune.mp3"]

    app.convert_button.invoke()
    pump_until(app, lambda: not app._busy, timeout=60)

    assert sorted(p.name for p in out.iterdir()) == ["clip.mp3", "tune.mp3"]
    assert not (out / "clip.mp4").exists()
    assert sha256(out / "tune.mp3") == sha256(tune)
    status = app.status_label.cget("text")
    assert "1 converted" in status and "1 copied" in status
    assert all(job.status is JobStatus.DONE for job in app._jobs)
    assert [row.status_text for row in app._output_rows.values()] == ["Done", "Done"]
    assert app.audio_var.get() is True


def test_gui_failure_marks_row_and_continues(
    app_factory, tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools, monkeypatch
) -> None:
    warnings: List[str] = []
    monkeypatch.setattr(
        "stereofit.app.messagebox.showwarning",
        lambda title, message, **kwargs: warnings.append(title),
    )
    src = tmp_path / "input"
    src.mkdir()
    (src / "bad.mkv").write_bytes(b"not a video at all")
    media_factory.video(src / "good.avi", duration=0.4)
    out = tmp_path / "out"
    app = app_factory(tools=ffmpeg_tools, probe_media=None)
    app._prefs.output_dir = out
    app._refresh_plan()
    app.add_paths([src])
    app.update()
    wait_analyzed(app)
    assert app.convert_button.cget("text") == "Convert 2 files"
    app.convert_button.invoke()
    pump_until(app, lambda: not app._busy, timeout=60)

    # Sorted names put bad.mkv first; good.avi still converts.
    assert [job.input_name for job in app._jobs] == ["bad.mkv", "good.avi"]
    assert app._jobs[0].status is JobStatus.FAILED
    assert app._jobs[1].status is JobStatus.DONE
    assert app._output_rows[1].status_text == "Failed"
    assert app._output_rows[2].status_text == "Done"
    assert app._output_rows[1].sub_color == "#F87171"
    assert (out / "good.mp4").exists()
    assert not (out / "bad.mp4").exists()
    assert not any(p.name.startswith(".") for p in out.iterdir())
    status = app.status_label.cget("text")
    assert status.startswith("Finished with errors")
    assert "1 failed" in status and "1 converted" in status
    assert warnings == ["Finished with errors"]
    assert app.cancel_button.cget("state") == "disabled"
    assert app.convert_button.cget("state") == "normal"


def test_failure_messages_keep_the_full_error_visible(
    app_factory, tmp_path: Path, monkeypatch
) -> None:
    messages: List[str] = []
    monkeypatch.setattr(
        "stereofit.app.messagebox.showwarning",
        lambda title, message, **kwargs: messages.append(message),
    )
    app = app_factory(tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "in"
    touch(folder / "clip.mkv")
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    app.update()

    error = "Assertion pkt failed at src/fftools/ffmpeg_dec.c:710"
    job = app._jobs[0]
    job.status = JobStatus.FAILED
    job.message = error
    row = app._output_rows[job.id]
    row.set_status(JobStatus.FAILED, 0.0, error)

    # The compact row keeps the end of the message (where the line number is).
    assert len(row.sub_text) <= 48
    assert "ffmpeg_dec.c:710" in row.sub_text

    # The file details window shows the complete failure text.
    app._input_rows[0].invoke_select()
    app.update()
    window = app._details_window
    assert window is not None
    assert error in window.detail_text

    # The completion dialog does not shorten individual failure messages.
    summary = RunSummary(total=1, failed=1, failures=[("clip.mkv", error)])
    app._show_failures(summary)
    assert messages and error in messages[0]


def test_gui_cancel_stops_run_and_marks_pending_jobs(
    app_factory, tmp_path: Path, media_factory, ffmpeg_tools: FFmpegTools
) -> None:
    src = tmp_path / "input"
    media_factory.video(
        src / "a_long.mkv", duration=6.0, width=1280, height=720, fps=30, preset="ultrafast"
    )
    media_factory.audio(src / "z_after.flac", duration=0.5)
    out = tmp_path / "out"
    app = app_factory(tools=ffmpeg_tools, probe_media=None)
    app._prefs.output_dir = out
    app._refresh_plan()
    app.add_paths([src])
    app.update()
    wait_analyzed(app)
    assert app.convert_button.cget("text") == "Convert 2 files"

    app.convert_button.invoke()
    assert app._busy is True
    # Wait until the worker reports that the first job has actually started.
    pump_until(
        app,
        lambda: app._jobs[0].status is JobStatus.RUNNING,
        timeout=15,
    )
    time.sleep(0.15)
    app.cancel_button.invoke()
    assert app._cancel_requested is True
    assert app.cancel_button.cget("state") == "disabled"
    pump_until(app, lambda: not app._busy, timeout=30)

    assert app._jobs[0].status is JobStatus.CANCELLED
    assert app._jobs[1].status is JobStatus.CANCELLED
    assert [row.status_text for row in app._output_rows.values()] == [
        "Cancelled",
        "Cancelled",
    ]
    status = app.status_label.cget("text")
    assert status.startswith("Cancelled")
    assert "incomplete files were removed" in status.lower()
    assert app.percent_label.cget("text_color") == "#FBBF24"
    assert out.exists()
    assert [p for p in out.iterdir()] == []
    # Everything is unlocked and a fresh run can be started.
    assert app.convert_button.cget("text") == "Convert 2 files"
    assert app.convert_button.cget("state") == "normal"
    assert app.cancel_button.cget("state") == "disabled"
    assert app.cancel_button.cget("text") == "Cancel"
    assert app.add_files_button.cget("state") == "normal"
    assert app.audio_check.cget("state") == "normal"
    assert app.clear_button.cget("state") == "normal"
    assert all(row.remove_enabled for row in app._input_rows)


# --------------------------------------------------------------- file details
def test_single_click_input_row_shows_bitrate_encoding_and_tracks(
    app_factory, tmp_path: Path
) -> None:
    app = app_factory(tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "Media"
    touch(folder / "clip.mp4")
    touch(folder / "song.flac")
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    app.update()

    assert app._details_window is None
    first = app._input_rows[0]
    # A single click on the row body (away from the remove button) opens details.
    first._on_click(SimpleNamespace(x=80))
    app.update()

    window = app._details_window
    assert window is not None
    assert first.selected is True
    assert "clip.mp4" in window.detail_text
    assert "MP4" in window.detail_text and "QuickTime / MOV" in window.detail_text
    assert "1.5 Mbps" in window.detail_text  # overall file bitrate
    assert "H.264 / AVC (h264)" in window.detail_text
    assert "AAC" in window.detail_text
    assert "640×360" in window.detail_text
    assert "900 kbps" in window.detail_text
    assert "Stereo" in window.detail_text and "128 kbps" in window.detail_text
    assert window.stream_count == 2
    assert len(app._inputs) == 2  # the click did not remove anything

    # Clicking another row retargets the same window and moves the highlight.
    second = app._input_rows[1]
    second.invoke_select()
    app.update()
    assert app._details_window is window
    assert second.selected is True and first.selected is False
    assert "song.flac" in window.detail_text
    assert "mp3" in window.detail_text.lower()

    # Removing the row through its button closes the details window.
    second._on_click(SimpleNamespace(x=10_000))
    app.update()
    assert app._details_window is None
    assert [job.input_name for job in app._jobs] == ["clip.mp4"]
    assert app._input_rows[0].selected is False

    # Clearing the queue also closes details.
    app._input_rows[0].invoke_select()
    app.update()
    assert app._details_window is not None
    app.clear_button.invoke()
    app.update()
    assert app._details_window is None


def test_details_window_updates_when_analysis_finishes(app_factory, tmp_path: Path) -> None:
    gate = threading.Event()

    def slow_probe(path: Path) -> MediaInfo:
        gate.wait(timeout=5.0)
        return fake_probe(path)

    app = app_factory(tools=fake_tools_available(), probe_media=slow_probe)
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "in"
    touch(folder / "clip.mp4")
    app.add_paths([folder])
    app.update()
    pump_events(app)

    app._input_rows[0].invoke_select()
    app.update()
    window = app._details_window
    assert window is not None
    assert "Checking this file" in window.detail_text
    assert window.stream_count == 0

    gate.set()
    wait_analyzed(app)
    app.update()
    assert "H.264 / AVC (h264)" in window.detail_text
    assert "1.5 Mbps" in window.detail_text
    assert window.stream_count == 2
    window.close()
    app.update()
    assert app._details_window is None
    assert app._input_rows[0].selected is False


def test_details_window_explains_unreadable_files(app_factory, tmp_path: Path) -> None:
    def broken_probe(path: Path) -> MediaInfo:
        return MediaInfo(probe_error="Invalid data found when processing input")

    app = app_factory(tools=fake_tools_available(), probe_media=broken_probe)
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    folder = tmp_path / "in"
    touch(folder / "broken.mp4")
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    app.update()

    app._input_rows[0].invoke_select()
    app.update()
    window = app._details_window
    assert window is not None
    assert "Details unavailable" in window.detail_text
    assert "Invalid data found when processing input" in window.detail_text
    assert window.stream_count == 0


def test_blacklist_chip_counts_current_unticked_boxes_including_unticking(
    app_factory,
) -> None:
    app = app_factory(tools=fake_tools_available())
    app.update()
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 64 unticked"

    # Ticking a blacklisted box updates the header immediately.
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 63 unticked"
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 64 unticked"

    # Unticking a box that starts ticked (WAV) increases the unticked count.
    app._on_compat_tab("Audio")
    app.compat_tab.set("Audio")
    app.update()
    assert app._compat_vars["wav"].get() is True
    app._compat_checks["wav"].toggle()
    app.update()
    assert app._compat_vars["wav"].get() is False
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 65 unticked"

    # Ticking a blacklisted audio box brings it back down.
    app._compat_checks["flac"].toggle()
    app.update()
    assert app.blacklist_chip.cget("text") == "Blacklist loaded · 64 unticked"


def test_output_format_menus_follow_compatible_formats_and_persist(
    app_factory, tmp_path: Path
) -> None:
    settings_path = tmp_path / "settings.json"
    app = app_factory(settings_path=settings_path, tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    app.update()

    assert app.video_output_menu.cget("values") == ["MP4"]
    assert app.audio_output_menu.cget("values") == ["MP3", "WAV"]
    assert app.video_output_menu.cget("text") == "MP4"
    assert app.audio_output_menu.cget("text") == "MP3"
    assert app.video_format_menu is app.video_output_menu

    folder = tmp_path / "in"
    for name in ("clip.mkv", "song.flac", "voice.wav", "tune.mp3"):
        touch(folder / name)
    app.add_paths([folder])
    app.update()
    wait_analyzed(app)
    app.update()
    assert [(job.output_name, job.output_ext) for job in app._jobs] == [
        ("clip.mp4", "mp4"),
        ("song.mp3", "mp3"),
        ("tune.mp3", "mp3"),
        ("voice.wav", "wav"),
    ]

    # Ticking a container in the compatible list adds it to output formats.
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app.video_output_menu.cget("values") == ["MP4", "MKV"]
    app.set_output_format(MediaKind.VIDEO, "MKV")
    app.update()
    assert app._prefs.target_video == "mkv"
    assert app._jobs[0].output_name == "clip.mkv"
    assert app.video_output_menu.cget("text") == "MKV"
    app.set_output_format(MediaKind.VIDEO, "MP4")
    app.update()
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app.video_output_menu.cget("values") == ["MP4"]
    assert app.video_output_menu.cget("text") == "MP4"

    app._on_compat_tab("Audio")
    app.compat_tab.set("Audio")
    app._compat_checks["flac"].toggle()
    app.update()
    assert app.audio_output_menu.cget("values") == ["MP3", "WAV", "FLAC"]
    app.set_output_format(MediaKind.AUDIO, "FLAC")
    app.update()
    assert app._prefs.target_audio == "flac"
    assert app._jobs[1].output_name == "song.flac"
    assert app.audio_output_menu.cget("text") == "FLAC"
    app.set_output_format(MediaKind.AUDIO, "WAV")
    app.update()
    app._compat_checks["flac"].toggle()
    app.update()
    assert app.audio_output_menu.cget("values") == ["MP3", "WAV"]

    # Choose WAV for audio conversions; video stays on the default MP4.
    app.set_output_format(MediaKind.AUDIO, "WAV")
    app.update()
    assert app._prefs.target_audio == "wav"
    assert app.audio_output_menu.cget("text") == "WAV"
    assert app._compat_tab == "audio"
    assert app._jobs[0].output_name == "clip.mp4"
    assert app._jobs[1].output_name == "song.wav"
    assert app._jobs[2].output_name == "tune.mp3"
    assert app._jobs[2].action is Action.COPY
    assert app._jobs[3].output_name == "voice.wav"
    assert app._jobs[3].action is Action.COPY
    assert [row.format_text for row in app._output_rows.values()] == [
        "MP4",
        "WAV",
        "MP3",
        "WAV",
    ]
    assert app.convert_button.cget("text") == "Convert 2 · Copy 2"
    saved = SettingsStore(settings_path).load()
    assert saved["target_audio"] == "wav"
    assert saved["target_video"] == "mp4"

    app._on_compat_view("Containers")
    app.compat_view.set("Containers")
    app.update()
    assert app.compat_target_label.cget("text") == "Output · WAV"
    assert app._compat_vars["wav"].get() is True
    assert app._compat_checks["wav"].cget("state") == "disabled"
    assert app._compat_checks["mp3"].cget("state") == "normal"

    # Formats not ticked in the compatible list are refused.
    app._on_audio_output_format("FLAC")
    app.update()
    assert app._prefs.target_audio == "wav"
    assert app.audio_output_menu.cget("text") == "WAV"
    assert "compatible list" in app.status_label.cget("text").lower()

    # The selection is restored in a fresh window.
    app.destroy()
    restored = app_factory(settings_path=settings_path, tools=fake_tools_available())
    restored.update()
    assert restored._prefs.target_audio == "wav"
    assert restored.audio_output_menu.cget("text") == "WAV"
    assert restored.audio_output_menu.cget("values") == ["MP3", "WAV"]


def test_input_row_remove_cross_is_red_and_dims_while_busy(app_factory, tmp_path: Path) -> None:
    app = app_factory(tools=fake_tools_available())
    app._prefs.output_dir = tmp_path / "out"
    app._refresh_plan()
    touch(tmp_path / "in" / "clip.mkv")
    app.add_paths([tmp_path / "in"])
    app.update()
    wait_analyzed(app)
    app.update()

    row = app._input_rows[0]
    assert row.remove_color == "#F87171"
    assert row.remove_enabled is True
    fills = [
        row.itemcget(item, "fill")
        for item in row.find_all()
        if row.type(item) == "text" and row.itemcget(item, "text") == "×"
    ]
    assert fills == ["#F87171"]
    row.set_busy(True)
    assert row.remove_color != "#F87171"
    assert row.remove_enabled is False


def test_file_menu_saves_and_loads_blacklists(
    app_factory, tmp_path: Path, monkeypatch
) -> None:
    settings_path = tmp_path / "settings.json"
    app = app_factory(settings_path=settings_path, tools=fake_tools_available())
    out = tmp_path / "out"
    app._prefs.output_dir = out
    app._refresh_plan()
    app.update()

    assert app._menu_bar is not None
    assert [
        app._file_menu.entrycget(index, "label") for index in range(3)
    ] == ["Save", "Save As", "Load"]
    assert [
        app._info_menu.entrycget(index, "label") for index in range(2)
    ] == ["About", "Help"]
    assert app._file_menu.entrycget(0, "state") == "normal"

    saved_path = tmp_path / "custom-blacklist.json"
    monkeypatch.setattr(
        "stereofit.app.filedialog.asksaveasfilename",
        lambda **kwargs: str(saved_path),
    )
    app._file_menu.invoke(1)
    app.update()
    assert saved_path.is_file()
    saved_data = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved_data["schema"] == 1
    assert saved_data["target_video"] == "mp4"
    assert saved_data["target_audio"] == "mp3"
    assert app._rules.source == str(saved_path)
    assert "Blacklist saved" in app.status_label.cget("text")

    # Loading a changed blacklist resets ticks/targets to its defaults while
    # keeping the output folder.
    saved_data["incompatible_audio"] = sorted(
        set(saved_data["incompatible_audio"]) | {"wav"}
    )
    loaded_path = tmp_path / "stereo-blacklist.json"
    loaded_path.write_text(json.dumps(saved_data, indent=2), encoding="utf-8")
    monkeypatch.setattr(
        "stereofit.app.filedialog.askopenfilename",
        lambda **kwargs: str(loaded_path),
    )
    app._file_menu.invoke(2)
    app.update()
    assert app._rules.source == str(loaded_path)
    assert app._prefs.compatible_audio == {"mp3"}
    assert app._prefs.target_audio == "mp3"
    assert app._prefs.output_dir == out
    assert app.audio_output_menu.cget("values") == ["MP3"]
    assert app.audio_output_menu.cget("text") == "MP3"
    assert "Blacklist loaded from" in app.status_label.cget("text")

    # File -> Save writes the current blacklist back to the loaded path.
    loaded_path.write_text("stale", encoding="utf-8")
    app._file_menu.invoke(0)
    app.update()
    rewritten = json.loads(loaded_path.read_text(encoding="utf-8"))
    assert rewritten["incompatible_audio"] == saved_data["incompatible_audio"]
    assert "Blacklist saved" in app.status_label.cget("text")

    # Invalid blacklists are rejected without replacing the active rules.
    bad_path = tmp_path / "broken.json"
    bad_path.write_text("{not valid json", encoding="utf-8")
    errors: List[Tuple[str, str]] = []
    monkeypatch.setattr(
        "stereofit.app.messagebox.showerror",
        lambda title, message, **kwargs: errors.append((title, message)),
    )
    monkeypatch.setattr(
        "stereofit.app.filedialog.askopenfilename",
        lambda **kwargs: str(bad_path),
    )
    app._file_menu.invoke(2)
    app.update()
    assert app._rules.source == str(loaded_path)
    assert "Could not load blacklist" in app.status_label.cget("text")
    assert errors and errors[0][0] == "Could not load blacklist"

    # File entries are disabled while a conversion locks the UI.
    app._refresh_controls_busy(True)
    assert all(
        app._file_menu.entrycget(index, "state") == "disabled"
        for index in range(3)
    )
    app._refresh_controls_busy(False)
    assert all(
        app._file_menu.entrycget(index, "state") == "normal"
        for index in range(3)
    )


def test_saving_and_loading_blacklist_restores_ticks_and_targets(
    app_factory, tmp_path: Path, monkeypatch
) -> None:
    settings_path = tmp_path / "settings.json"
    app = app_factory(settings_path=settings_path, tools=fake_tools_available())
    out = tmp_path / "out"
    app._prefs.output_dir = out
    app._refresh_plan()
    app.update()

    # Customise ticks across all four lists and select a non-default audio
    # output format.
    app._compat_checks["mkv"].toggle()
    app._on_compat_view("Encodings")
    app.compat_view.set("Encodings")
    app.update()
    app._compat_codec_checks["hevc"].toggle()
    app._on_compat_tab("Audio")
    app.compat_tab.set("Audio")
    app.update()
    app._compat_codec_checks["flac"].toggle()
    app._compat_codec_checks["pcm"].toggle()
    app._on_compat_view("Containers")
    app.compat_view.set("Containers")
    app.update()
    app._compat_checks["flac"].toggle()
    app._compat_checks["wav"].toggle()
    app.set_output_format(MediaKind.AUDIO, "flac")
    app.update()
    assert app._prefs.compatible_video == {"mp4", "mkv"}
    assert app._prefs.compatible_audio == {"mp3", "flac"}
    assert app._prefs.compatible_video_codecs == {"h264", "hevc"}
    assert app._prefs.compatible_audio_codecs == {"aac", "mp3", "flac"}
    assert app._prefs.target_audio == "flac"

    saved_path = tmp_path / "profile.json"
    monkeypatch.setattr(
        "stereofit.app.filedialog.asksaveasfilename",
        lambda **kwargs: str(saved_path),
    )
    app._file_menu.invoke(1)
    app.update()
    saved_data = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved_data["target_video"] == "mp4"
    assert saved_data["target_audio"] == "flac"
    assert "mkv" not in saved_data["incompatible_video"]
    assert "avi" in saved_data["incompatible_video"]
    assert "wav" in saved_data["incompatible_audio"]
    assert "flac" not in saved_data["incompatible_audio"]
    assert "hevc" not in saved_data["incompatible_video_codecs"]
    assert "flac" not in saved_data["incompatible_audio_codecs"]
    assert "pcm" in saved_data["incompatible_audio_codecs"]
    assert SettingsStore(settings_path).load()["blacklist_fingerprint"] == (
        app._rules.fingerprint
    )

    # Change the live ticks and target again, keeping the same active rules
    # fingerprint, then load the saved profile.  The saved ticks and target
    # must win even though the rules fingerprint matches.
    app._compat_checks["wav"].toggle()
    app.set_output_format(MediaKind.AUDIO, "wav")
    app.update()
    app._compat_checks["flac"].toggle()
    app._on_compat_tab("Video")
    app.compat_tab.set("Video")
    app.update()
    app._compat_checks["mkv"].toggle()
    app.update()
    assert app._prefs.compatible_video == {"mp4"}
    assert app._prefs.compatible_audio == {"mp3", "wav"}
    assert app._prefs.target_audio == "wav"
    assert app._rules.fingerprint == CompatibilityRules.load(saved_path).fingerprint

    assert app.load_blacklist_file(saved_path) is True
    app.update()
    assert app._prefs.compatible_video == {"mp4", "mkv"}
    assert app._prefs.compatible_audio == {"mp3", "flac"}
    assert app._prefs.compatible_video_codecs == {"h264", "hevc"}
    assert app._prefs.compatible_audio_codecs == {"aac", "mp3", "flac"}
    assert app._prefs.target_video == "mp4"
    assert app._prefs.target_audio == "flac"
    assert app._prefs.output_dir == out
    assert app._compat_tab == "video"
    assert app._compat_vars["mkv"].get() is True
    assert app._compat_vars["avi"].get() is False
    assert app.audio_output_menu.cget("text") == "FLAC"
    loaded_prefs = SettingsStore(settings_path).load()
    assert loaded_prefs["blacklist_fingerprint"] == app._rules.fingerprint
    assert "mkv" in loaded_prefs["compatible_video"]
    assert loaded_prefs["target_audio"] == "flac"

    # A fresh app loading the profile gets the same ticks without relying on
    # this session's settings or previous rules.
    fresh = app_factory(
        settings_path=tmp_path / "fresh-settings.json",
        tools=fake_tools_available(),
    )
    fresh.update()
    assert fresh.load_blacklist_file(saved_path) is True
    fresh.update()
    assert fresh._prefs.compatible_video == {"mp4", "mkv"}
    assert fresh._prefs.compatible_audio == {"mp3", "flac"}
    assert fresh._prefs.compatible_video_codecs == {"h264", "hevc"}
    assert fresh._prefs.compatible_audio_codecs == {"aac", "mp3", "flac"}
    assert fresh._prefs.target_audio == "flac"


def test_info_menu_about_and_categorized_help(
    app_factory,
) -> None:
    app = app_factory(tools=fake_tools_available())
    app.update()

    app._info_menu.invoke(0)
    app.update()
    about_window = app._about_window
    assert about_window is not None
    assert about_window.scroll is about_window.pane
    assert hasattr(about_window.scroll, "_parent_canvas")
    about = about_window.text
    assert "StereoFit" in about
    assert f"Build {__version__}" in about
    assert f"Version: {__version__}" in about
    assert "MIT License" in about
    assert "Permission is hereby granted" in about
    assert "THE SOFTWARE IS PROVIDED" in about
    assert "MIT License" in app.about_text()

    # Choosing About again focuses the same window.
    app._info_menu.invoke(0)
    app.update()
    assert app._about_window is about_window
    about_window.close()
    app.update()
    assert app._about_window is None

    app._info_menu.invoke(1)
    app.update()
    window = app._help_window
    assert window is not None
    assert window.categories == [
        "Overview",
        "Adding files",
        "Compatibility",
        "Output and conversion",
        "Menus and shortcuts",
        "Troubleshooting",
    ]
    assert window.current_category == "Overview"
    assert "What StereoFit does" in window.text

    expected = {
        "Adding files": ["red cross", "File details"],
        "Compatibility": ["Containers and encodings", "Reset ticks"],
        "Output and conversion": [
            "OUTPUT FORMAT",
            "MAX RESOLUTION",
            "Scaling",
            "Audio only",
            "Cancel",
        ],
        "Menus and shortcuts": ["Save As", "Load", "Help", "Ctrl+O"],
        "Troubleshooting": ["FFmpeg", "Drag and drop"],
    }
    for category, phrases in expected.items():
        window.select_category(category)
        app.update()
        assert window.current_category == category
        assert window.category_buttons[category].cget("fg_color") == "#2DD4BF"
        for phrase in phrases:
            assert phrase in window.text, (category, phrase)

    # Choosing Help again focuses the same window instead of opening a second.
    app._info_menu.invoke(1)
    app.update()
    assert app._help_window is window

    window.close()
    app.update()
    assert app._help_window is None

    app._info_menu.invoke(1)
    app.update()
    assert app._help_window is not None
    app._dismiss_help()
    assert app._help_window is None
    app._info_menu.invoke(0)
    app.update()
    assert app._about_window is not None
    app._dismiss_about()
    assert app._about_window is None
