# StereoFit

**A bulk converter for car stereos that only play some formats.**

StereoFit is an open-source desktop app (CustomTkinter + FFmpeg) for preparing
videos and music for a car head unit with limited format support. Drop files or
folders into the left pane: formats your stereo cannot play are converted,
everything it can play is copied untouched, and the results appear in the output
folder shown on the right. A single **Audio only** checkbox strips the video
track and saves audio instead.

![StereoFit main window](docs/screenshots/main.png)

*The compatibility ticks come from a blacklist loaded at start. Ticked formats
are copied unchanged; unticked formats are converted.*

![StereoFit with Audio only enabled](docs/screenshots/audio-only.png)

*With **Audio only** on, every video is stripped to MP3 and the compatibility
panel switches to audio formats.*

## Features

- **Drag and drop** files or whole folders onto the input pane (left). Folders
  are scanned recursively, including paths with spaces and non-ASCII names.
  **Add files** and **Add folder** buttons do the same without drag and drop.
- **Only incompatible files are converted.** Every format has a tick when it is
  considered compatible. Ticked files are copied byte-for-byte; unticked files
  are converted. The plan updates live as you change ticks, before anything is
  written.
- **Audio only checkbox** strips the video part. Video files become MP3 even
  when their container (for example MP4) is normally ticked; already-compatible
  audio files such as MP3 and WAV pass through. The compatibility panel switches
  to the Audio tab automatically.
- **Blacklist loaded at start.** The bundled
  [`stereofit/data/blacklist.json`](stereofit/data/blacklist.json) marks known
  incompatible video and audio formats as unticked. The app header shows
  `Blacklist loaded · 42 unticked`; the formats list shows a tick for every
  compatible format and locks the output format ticked.
- **Two clear panes.** The left pane lists each input with its format badge,
  origin folder and planned action (`KEEP`, `CONVERT`, or `AUDIO`). The right
  pane shows the destination folder and every planned output with live
  `Ready` / percentage / `Done` / `Failed` / `Cancelled` status.
- **Safe bulk processing.** Jobs run sequentially in a background thread with
  per-file and overall progress. Failures are reported per file and the batch
  continues. **Cancel** (or `Esc`) stops FFmpeg and removes partial files.
  Outputs are written atomically, collisions get `name (1).ext`, and source
  files are never overwritten.
- **Full-HD friendly layout.** The window opens at 1440x900 centered on a
  1920x1080 screen, can be maximized to fill 1080p, and re-fits row text when
  resized down to 1180x720. A custom dark theme and generated app icon keep it
  readable without relying on the system theme.
- **Remembers your stereo.** Compatibility ticks, the Audio only flag and the
  output folder are saved per user. Saved ticks only apply while the blacklist
  is unchanged, so updating the blacklist starts cleanly from the new defaults.
  **Reset ticks** restores the blacklist defaults at any time.
- **Graceful fallbacks.** If `tkinterdnd2` cannot load, the app still works
  with the browse buttons and shows a "Drag & drop unavailable" chip. If FFmpeg
  is missing, the header chip turns red, conversion is disabled and the footer
  tells you what to install.

## Requirements

- **Python 3.9+** with Tk (the `tkinter` module).
- **FFmpeg and ffprobe** on your `PATH`, with the usual `libx264` and
  `libmp3lame` encoders (included in standard FFmpeg builds).

Typical setup:

| Platform | Commands |
| --- | --- |
| Ubuntu / Debian | `sudo apt install python3 python3-venv python3-tk ffmpeg` |
| Fedora | `sudo dnf install python3 python3-tkinter ffmpeg` (FFmpeg may come from RPM Fusion) |
| macOS (Homebrew) | `brew install python ffmpeg python-tk` |
| Windows | Install Python from [python.org](https://www.python.org/downloads/) (Tk is included), then `winget install Gyan.FFmpeg` or download an FFmpeg build and add its `bin` folder to `PATH` |

Check that FFmpeg is visible:

```bash
ffmpeg -version
ffprobe -version
```

On Linux, `tkinterdnd2` uses the bundled TkDND libraries; if drag and drop
does not start, make sure the `tkinterdnd2` package is installed (it is in
`requirements.txt`) and that you are not on a Wayland session that blocks
X11 drop targets. The Add files / Add folder buttons remain available.

## Installation

```bash
git clone <your-fork-or-repo-url> stereofit
cd stereofit
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m stereofit
```

Or install it as a package with a `stereofit` launch command:

```bash
python -m pip install .
stereofit
```

The first run creates `settings.json` in the per-user config directory
(`~/.config/stereofit/` on Linux, `%APPDATA%\StereoFit\` on Windows,
`~/Library/Application Support/StereoFit/` on macOS). The default output folder
is `~/Videos/StereoFit` when a `Videos` folder exists, otherwise
`~/StereoFit`. Set `STEREOTFIT_CONFIG_DIR` to store settings elsewhere
(handy for a portable install).

### AppImage (Linux x86_64)

For a machine without Python, Tk or FFmpeg installed, build the self-contained
AppImage:

```bash
scripts/build_appimage.sh
```

The script produces `dist/StereoFit-0.1.0-x86_64.AppImage` (about 96 MB). Run it
directly:

```bash
chmod +x dist/StereoFit-0.1.0-x86_64.AppImage
./dist/StereoFit-0.1.0-x86_64.AppImage
```

If FUSE is unavailable (for example in a container), use
`./dist/StereoFit-0.1.0-x86_64.AppImage --appimage-extract-and-run`.

The AppImage bundles everything the app needs at runtime:

- standalone Python 3.11.18 with Tcl/Tk 9 (relocatable python-build-standalone
  runtime, compatible with glibc 2.17 and newer);
- pinned `customtkinter`, `tkinterdnd2` (with only the x86_64 Linux TkDND
  binaries kept), `Pillow`, `darkdetect` and `packaging`;
- StereoFit itself, its blacklist, icon and license notices;
- static `ffmpeg` 7.0.2 and `ffprobe` binaries from John Van Sickle's builds,
  placed first on `PATH` by `AppRun` so the app uses the bundled FFmpeg;
- `AppRun`, a desktop entry, AppStream metadata and icons for desktop
  integration.

The script downloads and SHA-256-verifies the pinned Python runtime and FFmpeg
archive, installs the pinned Python dependencies from
`packaging/requirements-appimage.txt`, prunes build tools and unused
architecture files, validates the AppStream/desktop metadata (when
`appstreamcli`/`desktop-file-validate` are installed), packages the
AppImage, and finally checks that the resulting AppImage starts and reports
`StereoFit 0.1.0`. Downloads are cached in `build/appimage-cache` so later
builds are quick.

Build prerequisites on an x86_64 Linux machine: `bash`, `curl`, `tar`, `xz`,
`sha256sum`, `mksquashfs` (from `squashfs-tools`), and `appimagetool` on
`PATH`. If `appimagetool` is not installed, the script downloads and extracts
the official continuous build into the cache automatically. Host Python, Tk or
FFmpeg are not needed for building. Useful options:

```bash
scripts/build_appimage.sh --clean                 # fresh staging build directory
scripts/build_appimage.sh --compression gzip      # faster packaging, larger file
scripts/build_appimage.sh --output /tmp/StereoFit.AppImage
scripts/build_appimage.sh --help
```

The AppImage still relies on a few things every desktop provides: a graphical
X11 display (Wayland works through XWayland), glibc 2.17 or newer, and the
standard X11 client libraries (`libX11`, `libXcursor`, `libXrender`,
`libXfixes`) used by TkDND for drag and drop. Without those X11 libraries the
app still opens and the Add files / Add folder buttons remain available; TkDND
is skipped with the usual "Drag & drop unavailable" chip. FUSE is only needed
to mount the AppImage directly, not with `--appimage-extract-and-run`. Bundled
license information is under `usr/share/doc/stereofit/` inside the image,
including the GPLv3 notice and source information for the FFmpeg build.

## Using StereoFit

1. **Add media** — drop files or folders anywhere onto the **Input files** card
   on the left. Or use **Add files** / **Add folder**. Dropped folders are
   scanned recursively; hidden folders, recycle-bin folders, unsupported files
   and the output folder itself are skipped.
2. **Check the plan** — each input row shows what will happen: `KEEP` (copied
   unchanged), `CONVERT` (converted to MP4 or MP3, depending on whether it is
   video or audio) or `AUDIO` (video track removed, saved as MP3). The output
   pane on the right lists every planned filename. Use the small `×` on a row
   to remove an input, or **Clear** to empty the queue.
3. **Adjust compatibility** — in the **Compatibility** card, choose the
   **Video** or **Audio** tab and tick every format your stereo can really
   play. Formats loaded as incompatible from the blacklist start unticked.
   The output format (`MP4` in the Video tab, `MP3` in the Audio tab) is always
   ticked and locked. **Reset ticks** returns to the blacklist defaults.
4. **Choose the destination** — the **Output files** card shows the destination
   under `SAVE TO`. Use **Change…** to pick another folder or drive (for
   example a USB stick) and **Open** to open it in your file manager. The
   folder is created when conversion starts if it does not exist.
5. **Convert** — press the teal button (`Convert 2 · Copy 3`, for example).
   Watch per-file status, the footer line and the progress bar. **Cancel**
   stops the current FFmpeg process and deletes its incomplete file; completed
   files are kept. When finished, the footer summarizes what was converted,
   copied, already in place or failed, and the output list shows each result.

Keyboard shortcuts: `Ctrl+O` opens the Add files dialog, `Ctrl+Enter` starts
conversion when idle, and `Esc` cancels a running conversion.

### What happens to each file?

| Input | Normal mode | Audio only |
| --- | --- | --- |
| Ticked video format (MP4 by default) | Copied unchanged | Converted to MP3, video stripped |
| Unticked video format (MKV, AVI, MOV, …) | Converted to MP4 | Converted to MP3, video stripped |
| Ticked audio format (MP3, WAV by default) | Copied unchanged | Copied unchanged |
| Unticked audio format (FLAC, OGG, M4A, …) | Converted to MP3 | Converted to MP3 |

Compatible files are **copied**, not moved, so the originals stay where they
are. Compatible files that already live in the output folder are left in place
and shown as already present. Changing ticks, Audio only or the output folder
re-plans the queue and resets the statuses so the preview always matches what
will happen next.

## Compatibility and the blacklist

### Defaults shipped in `stereofit/data/blacklist.json`

- **Video (25 known):** only `mp4` starts ticked. `m4v`, `mkv`, `avi`, `mov`,
  `wmv`, `flv`, `webm`, `mpg`, `mpeg`, `mpe`, `m2v`, `ts`, `mts`, `m2ts`, `vob`,
  `ogv`, `3gp`, `3g2`, `asf`, `divx`, `f4v`, `rm`, `rmvb` and `mxf` are on the
  blacklist and start unticked.
- **Audio (20 known):** `mp3` and `wav` start ticked. `flac`, `m4a`, `aac`,
  `ogg`, `oga`, `opus`, `wma`, `aiff`, `aif`, `alac`, `ac3`, `amr`, `ape`,
  `mpc`, `wv`, `mka`, `dts` and `caf` are on the blacklist and start unticked.
- The output formats `mp4` and `mp3` are always treated as compatible.

These are deliberately conservative defaults for an unknown head unit, not a
claim about every stereo. Tick formats your unit actually plays (many stereos
handle AVI or M4V, for example) and StereoFit will stop converting them.

### Editing or supplying a blacklist

The blacklist is a small JSON file loaded at startup:

```json
{
  "schema": 1,
  "description": "Optional free-form note.",
  "target_video": "mp4",
  "target_audio": "mp3",
  "video_formats": ["mp4", "m4v", "mkv", "avi"],
  "incompatible_video": ["m4v", "mkv", "avi"],
  "audio_formats": ["mp3", "wav", "flac"],
  "incompatible_audio": ["flac"]
}
```

- `video_formats` / `audio_formats` are the extensions StereoFit recognises
  and shows in the two tabs. Extensions are case-insensitive; a leading dot is
  accepted and stripped.
- `incompatible_video` / `incompatible_audio` are the known-bad formats. They
  start unticked. Every other known format starts ticked. Blacklisted entries
  that are missing from the `*_formats` list are added automatically so they are
  still recognised.
- `target_video` and `target_audio` name the output containers. The defaults
  are `mp4` and `mp3`; the encoded streams are always H.264/AAC video and MP3
  audio, so leave the targets as `mp4` and `mp3` unless you know another
  container accepts those streams. The interface labels follow these targets.
- An extension may not appear in both the video and audio lists, and a target
  can never be blacklisted (it is silently removed from the blacklist).
- Invalid JSON, missing keys, empty format lists, invalid extension strings or
  unsupported schema versions stop the app with a clear error rather than
  silently misbehaving.

Use a custom file without editing the installed package:

```bash
python -m stereofit --blacklist /path/to/my-stereo-blacklist.json
```

or edit `stereofit/data/blacklist.json` in a checkout. The header chip always
reports how many formats were loaded as unticked.

### Saved ticks vs. blacklist defaults

At startup StereoFit computes the default ticks from the blacklist, then looks
for saved preferences in `settings.json`. Saved ticks are applied **only if the
blacklist fingerprint (a SHA-256 of the normalized rules) still matches**.
Changing the blacklist therefore starts everyone from the new defaults instead
of keeping stale ticks. The Audio only flag and output folder are independent
of the blacklist and are always restored. Use **Reset ticks** to go back to the
blacklist defaults for the current rules; the saved file also stores which
formats were ticked and the last output folder.

## Output behaviour

- **Flat output.** Files from dropped folders keep their names and are placed
  directly in the output folder; nested folder structure is not recreated. This
  suits USB sticks and SD cards used by head units.
- **No clobbering.** If two inputs would produce the same output name, or if a
  copy would overwrite a source file that already sits in the output folder, the
  later job gets `name (1).ext`, `name (2).ext`, and so on. Name comparison is
  case-insensitive because FAT-formatted USB drives and SD cards treat
  `Movie.mp4` and `movie.mp4` as the same file. A conversion never overwrites a
  source file, and compatible inputs already in the output folder are left
  untouched.
- **Collisions include compatible files.** For example, with both `clip.mkv` and
  `clip.mp4` queued, `clip.mkv` converts to `clip.mp4` and the compatible
  `clip.mp4` is copied to `clip (1).mp4` (or vice versa, depending on queue
  order) so neither is lost.
- **Atomic writes.** FFmpeg and the file copier write to a hidden temporary
  file next to the destination and rename it into place only after success.
  Failed or cancelled jobs delete their temporary file, and a previous good
  output with the same name is not destroyed by a failed re-run.
- **Missing inputs and failures.** If an input disappears after being queued,
  that job fails with a clear message and the rest of the batch continues.
  A completion dialog lists the first few failures; each failed row also shows
  its error in the output pane.
- **Output folder as input.** Dropped folders are scanned without descending
  into the output folder, so old outputs are not re-imported. Dropping the
  output folder itself (or a folder inside it) is skipped with a message.
  Explicitly adding a loose file that happens to live in the output folder is
  allowed and handled safely.
- **Changing the output folder** after a run resets the plan and statuses. The
  next run writes to the new location.

## Conversion profiles

StereoFit aims for compatibility with inexpensive head units rather than
archival quality. The profile lives in `stereofit/ffmpeg_backend.py`.

### Video → MP4

- Container: MP4 with the index at the start (`-movflags +faststart`).
- Video: H.264 Constrained Baseline profile, level 4.0 (`libx264 -profile:v
  baseline -level:v 4.0`), CRF 23, `medium` preset, 8-bit 4:2:0 (`yuv420p`),
  30 fps.
- Resolution: scaled down to fit within 1920x1080 while preserving aspect
  ratio; dimensions are rounded to even numbers. Smaller videos are not
  upscaled. This includes portrait videos (for example 1080x1920 becomes
  608x1080).
- Audio: AAC-LC, 160 kbit/s, 48 kHz, stereo. A video without an audio track is
  still converted without inventing audio.
- Streams: the first video stream and first audio stream are kept. Subtitles,
  data streams, attachments, chapters and container metadata are dropped.

### Audio → MP3

- MP3 (`libmp3lame`) at 192 kbit/s, 44.1 kHz, stereo, ID3v2.3 and ID3v1 tags.
- Only the first audio stream is kept (`-vn -sn -dn`); cover art and any video
  track are removed. Variable-frame-rate or multichannel sources are normalised
  to stereo by FFmpeg's default downmix.

The **Audio only** checkbox uses the audio profile for every video input and
for unticked audio formats.

> **Extension-based validation.** Ticked formats are trusted by extension and
> container, not probed for codec details: a ticked MP4 is copied as-is even if
> it happens to contain an unusual codec. StereoFit converts *formats*, not
> individual codec streams inside a trusted container. Conversely, the output
> `MP4`/`MP3` ticks are locked because they are the formats StereoFit produces.

## Development

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The suite covers blacklist parsing, recursive scanning, conversion planning
and collision rules, settings persistence, FFmpeg command construction, real
end-to-end FFmpeg conversions, cancellation, failure handling and the
CustomTkinter interface. FFmpeg integration tests generate
tiny synthetic media and are skipped automatically if FFmpeg is unavailable.
GUI tests need a display; on headless Linux run them under Xvfb:

```bash
xvfb-run -a python -m pytest -q
```

The interface is tested against CustomTkinter 5.2.2 and 6.0.0. The app forces
CustomTkinter's polygon drawing method, which avoids speckled rounded corners
on X11/Tk 8.6.

### Performance notes

File rows are drawn on a single classic Tk canvas each rather than assembled
from several CustomTkinter widgets, and the two lists update existing rows in
place. Ticking a format, toggling Audio only or removing one file only redraws
the rows whose content actually changed; rows are never recreated wholesale.
Adding hundreds of files therefore takes a fraction of a second instead of
several seconds, and file-copy progress events are throttled so large copies
cannot flood the UI event queue.

Project layout:

```
stereofit/
  app.py              CustomTkinter window, drag and drop, threading, wiring
  ui.py               Rows, pills, empty states and other reusable widgets
  theme.py            Colours, fonts, icon path
  compatibility.py    Blacklist loading, validation and compatibility rules
  scanner.py          Drop/file/folder scanning and de-duplication
  planner.py          Actions, output naming and collision resolution
  ffmpeg_backend.py   FFmpeg/ffprobe discovery, commands, engine and safe copy
  settings.py         Per-user settings and fingerprint-aware preferences
  models.py           Shared dataclasses and enums
  data/blacklist.json Shipped defaults loaded at startup
  assets/             Generated app icon
packaging/
  requirements-appimage.txt  Pinned runtime packages bundled in the AppImage
  appimage/           AppRun, desktop entry, AppStream metadata, notices
scripts/
  build_appimage.sh   Builds dist/StereoFit-<version>-x86_64.AppImage
  make_icon.py        Regenerates the icon with Pillow
tests/                pytest suite (unit, FFmpeg integration, GUI)
dist/                 Generated AppImages (ignored by git)
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and
[LICENSE](LICENSE) (MIT).

## Known limitations and ideas

- Compatibility is checked per extension, as described above; individual codecs
  inside ticked containers are not inspected.
- Output is flattened; folder structure from the source is not preserved.
- One FFmpeg job runs at a time. Converted video is fixed to 30 fps and at most
  1920x1080; there are no quality, bitrate or output-resolution controls in the
  UI yet. Edit the constants/profile in `ffmpeg_backend.py` if your unit needs
  something different.
- Only the first video and first audio stream are kept; subtitles, chapters and
  most metadata are dropped. DRM-protected files are not supported.
- If a unit rejects even StereoFit's Baseline MP4 or MP3 output, the stereo may
  not support those formats at all; a different target container or encoder
  would be needed (a good candidate for user-editable profiles).
- Drag and drop relies on `tkinterdnd2`/TkDND, which may not receive drops from
  Wayland-native file managers under XWayland. The browse buttons always work.

Roadmap ideas: selectable conversion profiles, optional folder-structure
preservation, parallel jobs on multi-core machines, per-file format overrides,
and standalone Windows/macOS builds (the Linux x86_64 AppImage build lives in
`scripts/build_appimage.sh`).
