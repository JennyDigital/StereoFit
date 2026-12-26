# StereoFit

**A bulk converter for car stereos that only play some formats.**

StereoFit is an open-source desktop app (CustomTkinter + FFmpeg) for preparing
videos and music for a car head unit with limited format support. Drop files or
folders into the left pane: formats your stereo cannot play are converted,
everything it can play is copied untouched, and the results appear in the output
folder shown on the right. A single **Audio only** checkbox strips the video
track and saves audio instead.

![StereoFit main window](docs/screenshots/main.png)

*The **Output files** card shows the current save folder, the **OUTPUT
FORMAT** selectors (`MP4` for video and `MP3`/`WAV` for audio by default) and
the **MAX RESOLUTION** menu (`1080p`, `720p`, `480p` or `No limit`).
Containers and encodings each have their own compatibility list, and every
conversion row explains why a file will be converted.*

![StereoFit encodings view](docs/screenshots/encodings.png)

*The **Encodings** view lists the actual audio/video codec families. Here
`MPEG-4 / DivX` is ticked in addition to the locked `H.264 / AVC`, so
`phone.mp4` (MPEG-4 video with AAC audio) changes from `CONVERT` to `KEEP`;
`H.264` stays locked because video output uses it.*

![StereoFit with Audio only enabled](docs/screenshots/audio-only.png)

*With **Audio only** on, every video is stripped to the selected audio output
format (MP3 by default) and the compatibility panel switches to the Audio tab,
where audio containers and audio encodings have separate ticks.*

![Completed audio-only batch](docs/screenshots/completed.png)

*After a run, output rows show `Done` and the footer summarises the converted
and copied counts. Failed or cancelled rows stay clearly marked.*

## Features

- **Drag and drop** files or whole folders onto the input pane (left). Folders
  are scanned recursively, including paths with spaces and non-ASCII names.
  **Add files** and **Add folder** buttons do the same without drag and drop.
- **Containers *and* encodings are checked.** MP4 is only a container: an MP4
  with H.264 + AAC can pass through, while an MP4 containing HEVC or AC-3 is
  converted. Each added file is inspected with FFprobe for its primary video
  and audio encodings, pixel format, resolution, frame rate and audio layout.
  Every container format and every encoding family has a tick; a file is copied
  byte-for-byte only when both layers are compatible. The plan updates live as
  ticks change, before anything is written.
- **Background analysis.** Added files immediately appear as `CHECK` rows while
  a small worker pool probes them in parallel. Convert is disabled until every
  file has been checked, so a conversion never starts from an incomplete plan.
- **Selectable output formats.** Pick a video and audio output container from
  the formats currently ticked in the compatible container lists. With the
  default ticks that means `MP4` for video and `MP3` or `WAV` for audio; the
  initial defaults are `MP4` and `MP3`. Tick extra containers under
  **Compatibility** (for example `MKV` or `FLAC`) and they immediately join
  the corresponding selector. Unticked containers are never offered. The
  selected containers are locked ticked and marked `Output · …` in the
  compatibility view; choices are saved per user and re-plan every output
  immediately.
- **Maximum resolution menu.** The **MAX RESOLUTION** selector under
  **OUTPUT FORMAT** caps video at `1080p` (the default), `720p`, `480p` or
  `No limit`. Choosing `720p` or `480p` is an optional scaling limit: larger
  compatible files are converted and scaled down (never upscaled), and a
  visible warning explains that scaling can cause playback issues on some
  stereos. `No limit` removes the resolution check and keeps source dimensions
  when converting. The choice is saved per user and re-plans the queue
  immediately.
- **Audio only checkbox** strips the video part. Video files are converted to
  the selected audio output format (MP3 by default) even when their container
  and encodings (for example MP4 with H.264 + AAC) are normally ticked;
  already-compatible audio inputs such as MP3 and WAV pass through when their
  encoding is ticked too. The compatibility panel switches to the Audio tab
  automatically.
- **Blacklist loaded at start.** The bundled
  [`stereofit/data/blacklist.json`](stereofit/data/blacklist.json) marks known
  incompatible video/audio containers and encoding families as unticked. The
  app header shows `Blacklist loaded · N unticked`, where `N` always matches
  the current unticked boxes across all four lists (64 on a fresh start, and
  updated as ticks are changed or restored); each list shows a tick for every
  compatible choice and keeps the active output container and required output
  encodings (`H.264 / AVC`, `AAC`, `MP3`) locked ticked.
- **Two clear panes.** The left pane lists each input with its format badge,
  origin folder and planned action (`KEEP`, `CONVERT`, `AUDIO`, or `CHECK`
  while analyzing). Conversions show a short reason such as `HEVC unticked`
  or `AC-3 unticked`, so it is clear why an MP4 is being converted. Single
  click any input row to highlight it and open a details window with its
  container, overall bitrate, duration, size and every track inside it
  (video, audio, subtitle, cover art or attachment) with each track's
  encoding, resolution or channel layout, sample rate and bitrate. The right
  pane shows the destination folder and every planned output with live
  `Checking` / `Ready` / percentage / `Done` / `Failed` / `Cancelled` status.
- **Safe bulk processing.** Jobs run sequentially in a background thread with
  per-file and overall progress. Failures are reported per file and the batch
  continues. **Cancel** (or `Esc`) stops FFmpeg and removes partial files.
  Outputs are written atomically, collisions get `name (1).ext`, and source
  files are never overwritten.
- **Full-HD friendly layout.** The window opens at 1440x900 centered on a
  1920x1080 screen, can be maximized to fill 1080p, and re-fits row text when
  resized down to 1180x720. A custom dark theme and generated app icon keep it
  readable without relying on the system theme.
- **Blacklist File menu and built-in help.** The **File** menu can **Save** the
  active blacklist together with the current compatibility ticks and selected
  output formats, **Save As** to a new JSON file, and **Load** another validated
  blacklist at runtime. Loading a blacklist restores the ticks and output
  formats saved in that file while keeping the output folder, maximum
  resolution and Audio only preference. The **Info** menu has **About** (name,
  version, build/runtime details and the MIT license in a scrollable pane) and
  **Help**, a categorized guide covering
  adding files, compatibility, output formats, conversion, shortcuts and
  troubleshooting.
- **Remembers your stereo.** Container and encoding ticks, selected output
  formats, maximum resolution, the Audio only flag and the output folder are
  saved per user. Saved ticks only apply while the blacklist is unchanged, so
  updating the blacklist starts cleanly from the new defaults; output formats
  are restored when they are still ticked and otherwise fall back to the
  blacklist defaults. **Reset ticks** restores the blacklist defaults for both
  layers at any time.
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

The script produces `dist/StereoFit-0.1.0-x86_64.AppImage` (about 170 MB). Run it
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
- static `ffmpeg` 8.1.3 and `ffprobe` binaries from the FFmpeg-Builds project
  (`n8.1.3-1018-g945159fc5b`), placed first on `PATH` by `AppRun` so the app
  uses the bundled FFmpeg;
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
X11 display (Wayland works through XWayland), glibc 2.28 or newer (required by
the bundled FFmpeg build), and the
standard X11 client libraries (`libX11`, `libXcursor`, `libXrender`,
`libXfixes`) used by TkDND for drag and drop. Without those X11 libraries the
app still opens and the Add files / Add folder buttons remain available; TkDND
is skipped with the usual "Drag & drop unavailable" chip. FUSE is only needed
to mount the AppImage directly, not with `--appimage-extract-and-run`. Bundled
license information is under `usr/share/doc/stereofit/` inside the image,
including the GPLv3 notice and source information for the FFmpeg build.

### macOS app (Apple Silicon)

For an M-series Mac without Python, Tk or FFmpeg installed, build the
self-contained app and drag-to-install DMG on an arm64 Mac:

```bash
scripts/build_macos.sh
```

The script produces `dist/StereoFit-0.1.0-arm64.dmg` (about 90 MB). Open it and
drag **StereoFit** onto the **Applications** folder link:

```bash
open dist/StereoFit-0.1.0-arm64.dmg
```

The app bundle contains everything the app needs at runtime:

- standalone Python 3.11.18 with Tcl/Tk 9 (relocatable python-build-standalone
  runtime for macOS arm64);
- pinned `customtkinter`, `tkinterdnd2` (with only the macOS arm64 Tcl/Tk 9
  TkDND binaries kept), `Pillow`, `darkdetect` and `packaging`;
- StereoFit itself, its blacklist, a `.icns` app icon and license notices;
- static arm64 `ffmpeg` and `ffprobe` binaries from Martin Riedl's FFmpeg build
  server (`N-129895-g2e35c08f41`), placed first on `PATH` by the bundle's
  launcher so the app uses the bundled FFmpeg.

The script is the macOS counterpart to the AppImage build. It downloads and
SHA-256-verifies the pinned Python runtime and FFmpeg archives, installs the
pinned Python dependencies from `packaging/requirements-macos.txt`, prunes
build tools and unused architecture files, writes `Info.plist` and the icon,
signs the app (ad-hoc by default), packages the DMG with an Applications
symlink, and verifies that the mounted app starts and reports `StereoFit 0.1.0`
with the bundled FFmpeg. Downloads are cached in `build/macos-cache` so later
builds are quick.

Build prerequisites on an Apple Silicon Mac: the built-in `curl`, `tar`,
`unzip`, `shasum`, `sips`, `iconutil`, `codesign`, `hdiutil` and `plutil`
tools. Host Python, Tk or FFmpeg are not needed for building. Useful options:

```bash
scripts/build_macos.sh --clean                  # fresh staging build directory
scripts/build_macos.sh --output /tmp/StereoFit.dmg
scripts/build_macos.sh --sign "Developer ID Application: Your Name (TEAMID)"
scripts/build_macos.sh --help
```

The default build is ad-hoc signed, so the first launch of a downloaded copy
may show a Gatekeeper warning: right-click **StereoFit** in Applications and
choose **Open**, or run
`xattr -dr com.apple.quarantine /Applications/StereoFit.app`. For public
distribution without that prompt, sign with a Developer ID Application
certificate via `--sign` and notarize the resulting app/DMG with Apple's
`notarytool`. Bundled license information is under
`StereoFit.app/Contents/Resources/doc/stereofit/`, including the GPLv3 notice
and source information for the FFmpeg build.

## Using StereoFit

1. **Add media** — drop files or folders anywhere onto the **Input files** card
   on the left. Or use **Add files** / **Add folder**. Dropped folders are
   scanned recursively; hidden folders, recycle-bin folders, unsupported files
   and the output folder itself are skipped.
2. **Check the plan** — added files briefly show `CHECK` / `Checking` while
   FFprobe inspects their encodings in the background. Once every file is
   checked, each input row shows its action: `KEEP` (copied unchanged),
   `CONVERT` (converted to the selected video/audio output format, MP4/MP3 by
   default) or `AUDIO` (video track removed, saved in the selected audio
   format). Converted rows include a reason such as `MKV unticked`,
   `HEVC unticked`, `AC-3 unticked` or `over 1920x1080`. Single click a row to
   highlight it and open **File details** with its container, overall bitrate,
   duration, size and each stream's encoding and bitrate. The output pane on
   the right lists every planned filename. Each input row has a small red `×`
   on the right to remove that file if it was added by mistake; **Remove kept**
   removes every `KEEP` file from the queue so only files to convert remain, and
   **Clear** empties the whole queue.
3. **Adjust compatibility** — the **Compatibility** card has two selectors.
   The top one chooses **Video** or **Audio**; the second chooses **Containers**
   (extension-level formats such as MP4, MKV, FLAC) or **Encodings** (the
   codec families inside them, such as H.264, HEVC, AAC, AC-3 or FLAC). Tick
   everything your stereo can really play in both views. For example, simply
   ticking **AVI** is not enough for an AVI containing MPEG-4 Part 2 video and
   MP3 audio: also tick **MPEG-4 / DivX** under Video → Encodings. The active
   output format for each kind (marked `Output · …`) and output-required
   encodings (`H.264 / AVC`, `AAC`, `MP3`) are always locked ticked; choosing a
   different output container moves the lock to it. `PCM / WAV` starts ticked
   so WAV files pass through. **Reset ticks** returns all four lists to the
   blacklist defaults.
4. **Choose the destination and output formats** — the **Output files** card
   shows the destination under `SAVE TO`. Use **Change…** to pick another
   folder or drive (for example a USB stick) and **Open** to open it in your
   file manager. The **OUTPUT FORMAT** selectors underneath let you choose any
   video or audio container currently ticked in the compatible lists (with the
   default ticks: MP4 for video; MP3 or WAV for audio). Defaults are still MP4
   and MP3. Tick another compatible container, such as MKV or FLAC, and it
   immediately joins the output selector. The **MAX RESOLUTION** menu underneath
   caps video at 1080p (the default), 720p, 480p or No limit. Selecting 720p or
   480p shows a warning that scaling can cause playback issues on some stereos
   and makes larger videos convert instead of copying; No limit keeps source
   dimensions and removes the resolution check.
5. **Convert** — press the teal button (`Convert 2 · Copy 3`, for example).
   Watch per-file status, the footer line and the progress bar. **Cancel**
   stops the current FFmpeg process and deletes its incomplete file; completed
   files are kept. When finished, the footer summarizes what was converted,
   copied, already in place or failed, and the output list shows each result.

Keyboard shortcuts: `Ctrl+O` opens the Add files dialog, `Ctrl+Enter` starts
conversion when idle, and `Esc` cancels a running conversion. The **File**
menu saves (`Save` / `Save As`) or loads (`Load`) the active blacklist JSON;
the **Info** menu opens **About** and the categorized **Help** window.

### File details, Help and About

![StereoFit file details window](docs/screenshots/details.png)

*Single-click any input row to open **File details**. It shows the container,
overall bitrate, duration, size and every stream inside the file, with each
stream's encoding, profile, resolution or channels/sample rate and bitrate.
Clicking another row retargets the same window, and a failed conversion's error
appears at the top for that file.*

![StereoFit Help window](docs/screenshots/help.png)

***Help** in the Info menu is a categorized guide covering adding files,
compatibility, output formats, conversion, menus and shortcuts, and
troubleshooting.*

![About StereoFit window](docs/screenshots/about.png)

***About** shows the version, build and runtime details (Python, Tk,
CustomTkinter and FFmpeg) and the MIT license in a scrollable pane.*

### What happens to each file?

A file passes through (is copied unchanged) only when **its container, every
primary encoding inside it, and the safety limits below** are all compatible.
Otherwise it is converted.

| Input | Normal mode | Audio only |
| --- | --- | --- |
| Ticked video container + ticked video/audio encodings within limits (e.g. MP4 with H.264 + AAC, within the selected maximum resolution, ≤30 fps, 8-bit 4:2:0, stereo ≤48 kHz) | Copied unchanged | Converted to the selected audio format (MP3 by default), video stripped |
| Ticked video container but unticked/unsupported encoding or over a limit (e.g. MP4 with HEVC, AC-3, 10-bit video, 4K or 60 fps) | Converted to the selected video format (MP4 with H.264 + AAC by default) | Converted to the selected audio format (MP3 by default), video stripped |
| Unticked video container (MKV, AVI, MOV, …) | Converted to the selected video format (MP4 by default) | Converted to the selected audio format (MP3 by default), video stripped |
| Ticked audio container + ticked audio encoding within limits (MP3, or WAV with PCM by default) | Copied unchanged | Copied unchanged |
| Ticked audio container with unticked encoding or unsupported layout (e.g. WAV with 5.1 PCM, FLAC after ticking FLAC container only) | Converted to the selected audio format (MP3 by default) | Converted to the selected audio format (MP3 by default) |
| Unticked audio container (FLAC, OGG, M4A, …) | Converted to the selected audio format (MP3 by default) | Converted to the selected audio format (MP3 by default) |

Compatible files are **copied**, not moved, so the originals stay where they
are. Compatible files that already live in the output folder are left in place
and shown as already present. Changing ticks, Audio only, the output format or
the output folder re-plans the queue and resets the statuses so the preview
always matches what will happen next.

### How compatibility is checked

1. **Container:** the extension must be ticked in the active *Containers* list
   (Video or Audio tab). The selected output container for that kind (`MP4`
   for video files and `MP3` for audio files by default) is always ticked and
   locked.
2. **Video encoding:** for inputs with a video stream, the primary
   non-cover-art video encoding family must be ticked in Video → Encodings.
   Silent videos and audio-only files are allowed. FFprobe also reports pixel
   format, width, height and frame rate for the safety limits below.
3. **Audio encoding:** the primary audio stream must be in the Audio →
   Encodings ticks. Standalone audio files must have an audio stream; a video
   file may be silent.
4. **Pass-through safety limits:** the conversion target is conservative, so a
   file is only copied when it already fits the same envelope: at most the
   selected **maximum resolution** (`1920x1080` by default, or `1280x720` /
   `854x480` when a lower limit is chosen; `No limit` skips the resolution
   check), **30 fps**, 8-bit 4:2:0 planar video (`yuv420p` or `yuvj420p`;
   10/12-bit, 4:2:2 and 4:4:4 are converted), **2 audio channels** and
   **48 kHz** audio. Unknown frame
   rate/width/height/pixel-format values are not rejected on their own.
5. **Unreadable or unknown files:** if FFprobe cannot read a file, or a stream
   uses an encoding family that is not in the known catalog, the file is marked
   incompatible (`inspection failed` or `unknown video/audio codec`) and
   converted. If it is truly corrupt, the conversion fails with FFprobe's error
   in the output row while the rest of the batch continues.

Cover images embedded in audio files (ID3 `attached_pic`) are ignored, so an
MP3 with album art is still treated as audio. Only the primary video and audio
streams are checked; additional audio tracks, subtitles, chapters and metadata
do not affect pass-through, but they are dropped whenever a file is converted.
Encoding profiles/levels and bitrates are not checked: H.264 is a single
family regardless of profile, and bitrate limits are left to the head unit.

Examples:

- **MP4 with H.264 + AAC, 1280x720, 30 fps, stereo 48 kHz:** copied, provided
  `MP4`, `H.264 / AVC`, `AAC` (and `PCM` does not matter) are ticked.
- **MP4 with H.265/HEVC + AAC:** converted with reason `HEVC unticked` even
  though `MP4` is ticked. Tick `H.265 / HEVC` to pass it through unchanged.
- **MP4 with H.264 + AC-3:** converted with reason `AC-3 unticked`; ticking
  `AC-3` under Audio → Encodings allows it to pass.
- **AVI with MPEG-4 Part 2 + MP3:** ticking `AVI` alone is not enough; the
  MPEG-4 video encoding must be ticked too, otherwise the reason is
  `MPEG-4 unticked`.
- **H.264 MP4 at 3840x2160 or 60 fps:** converted with `over 1920x1080` or
  `over 30 fps` even when H.264 and MP4 are ticked. With **MAX RESOLUTION**
  set to 720p, even a compatible 1920x1080 H.264 MP4 is converted with
  `over 1280x720`.
- **WAV with 16-bit stereo PCM:** copied by default (`WAV` and `PCM / WAV`
  ticked). **WAV with 6-channel PCM:** converted with `over 2 channels`.
- **FLAC:** both the `FLAC` container and the `FLAC` audio encoding start
  unticked, so FLAC files are converted until you tick both.

### Default codec catalog

- **Video encodings (13):** `H.264 / AVC` starts ticked (locked); `H.265 / HEVC`,
  `MPEG-4 / DivX` (includes MS MPEG-4 v1–v3), `MPEG-1 / 2`, `H.263`, `VP8`,
  `VP9`, `AV1`, `WMV / VC-1`, `Motion JPEG`, `ProRes`, `Theora` and
  `Sorenson Spark` start unticked.
- **Audio encodings (13):** `AAC` and `MP3` are locked ticked because the output
  profiles need them; `PCM / WAV` starts ticked for WAV pass-through. `AC-3`,
  `E-AC-3`, `FLAC`, `Vorbis`, `Opus`, `WMA`, `ALAC`, `DTS`, `AMR` and `MP2`
  start unticked.

Each checkbox is an encoding family that can cover several FFprobe codec names
(for example `PCM / WAV` covers `pcm_s16le`, `pcm_s24le`, `pcm_f32le` and
friends; `WMA` covers WMA v1/v2/Pro/Lossless; `MPEG-4 / DivX` covers
`mpeg4` and `msmpeg4v*`). Anything FFprobe reports outside the catalog is
treated as unknown and converted.

## Compatibility and the blacklist

### Defaults shipped in `stereofit/data/blacklist.json`

- **Video containers (25 known):** only `mp4` starts ticked. `m4v`, `mkv`,
  `avi`, `mov`, `wmv`, `flv`, `webm`, `mpg`, `mpeg`, `mpe`, `m2v`, `ts`, `mts`,
  `m2ts`, `vob`, `ogv`, `3gp`, `3g2`, `asf`, `divx`, `f4v`, `rm`, `rmvb` and
  `mxf` are on the blacklist and start unticked.
- **Audio containers (20 known):** `mp3` and `wav` start ticked. `flac`, `m4a`,
  `aac`, `ogg`, `oga`, `opus`, `wma`, `aiff`, `aif`, `alac`, `ac3`, `amr`,
  `ape`, `mpc`, `wv`, `mka`, `dts` and `caf` are on the blacklist and start
  unticked.
- **Video encodings (13 known):** only `h264` starts ticked. `hevc`, `mpeg4`,
  `mpeg2`, `h263`, `vp8`, `vp9`, `av1`, `wmv`, `mjpeg`, `prores`, `theora` and
  `flv1` start unticked.
- **Audio encodings (13 known):** `aac`, `mp3` and `pcm` start ticked. `ac3`,
  `eac3`, `flac`, `vorbis`, `opus`, `wma`, `alac`, `dts`, `amr` and `mp2`
  start unticked.
- The blacklist's default output containers (`mp4` and `mp3`) start ticked, and
  required output encodings (`h264`, `aac` and `mp3`) are always treated as
  compatible and locked ticked. In the app the active output container for
  each kind is locked ticked as well, so choosing another compatible output
  format moves that lock to it. That makes 24 + 18 + 12 + 10 = **64 boxes
  unticked** on a fresh start.

These are deliberately conservative defaults for an unknown head unit, not a
claim about every stereo. Tick the containers and encodings your unit actually
plays (many stereos handle AVI with MPEG-4, or HEVC in MP4, for example) and
StereoFit will stop converting those files.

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
  "incompatible_audio": ["flac"],
  "video_codecs": ["h264", "hevc", "mpeg4", "av1"],
  "incompatible_video_codecs": ["hevc", "mpeg4", "av1"],
  "audio_codecs": ["aac", "mp3", "pcm", "ac3", "flac"],
  "incompatible_audio_codecs": ["ac3", "flac"]
}
```

- `video_formats` / `audio_formats` are the container extensions StereoFit
  recognises and shows under **Containers**. Extensions are case-insensitive;
  a leading dot is accepted and stripped.
- `incompatible_video` / `incompatible_audio` are the known-bad containers.
  They start unticked. Every other known container starts ticked. Blacklisted
  entries that are missing from the `*_formats` list are added automatically so
  they are still recognised.
- `video_codecs` / `audio_codecs` list the encoding families shown under
  **Encodings**. Valid ids are the catalog ids listed above (`h264`, `hevc`,
  `mpeg4`, `av1`, … for video; `aac`, `mp3`, `pcm`, `ac3`, `flac`, … for
  audio). A raw FFprobe codec name is mapped to its family via
  `stereofit/codecs.py`.
- `incompatible_video_codecs` / `incompatible_audio_codecs` are the known-bad
  encoding families; they start unticked. Blacklisted ids and required output
  codecs are added to the known lists automatically if omitted. An unknown
  codec id in any of these four lists is a validation error that names the
  offending entry and lists the known ids.
- `target_video` and `target_audio` name the default output containers. The
  defaults are `mp4` and `mp3`. In the app, the **OUTPUT FORMAT** selectors
  offer exactly the container formats currently ticked in the compatible
  lists for each kind, and the output re-plans as soon as the selection
  changes. The defaults remain `mp4`/`mp3`; other containers use a matching
  FFmpeg profile (for example WAV uses PCM audio, MKV uses H.264/AAC video),
  and fall back to the default target when a saved selection is unavailable.
- An extension may not appear in both the video and audio container lists, and
  a target can never be blacklisted (it is silently removed from the list).
  Required output codecs (`h264`, `aac`, `mp3`) are likewise always removed
  from the codec blacklists.
- Invalid JSON, missing keys, empty format lists, invalid extension strings or
  unsupported schema versions stop the app with a clear error rather than
  silently misbehaving.

Use a custom file without editing the installed package:

```bash
python -m stereofit --blacklist /path/to/my-stereo-blacklist.json
```

or edit `stereofit/data/blacklist.json` in a checkout. The header chip always
reports how many container and encoding checkboxes were loaded as unticked.

### Saved ticks vs. blacklist defaults

At startup StereoFit computes the default ticks from the blacklist, then looks
for saved preferences in `settings.json`. Saved ticks for all four lists
(containers and encodings, video and audio) are applied **only if the blacklist
fingerprint (a SHA-256 of the normalized rules, including codec lists) still
matches**. Changing the blacklist therefore starts everyone from the new
defaults instead of keeping stale ticks. The Audio only flag and output folder
are independent of the blacklist and are always restored; output formats are
restored when still ticked for their kind and otherwise fall back to the
blacklist defaults. Use **Reset ticks** to go back to the blacklist defaults
for the current rules; the saved file also stores which containers and
encodings were ticked, the selected output formats and the last output folder.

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
- **Changing the output folder** (or output format) resets the plan and
  statuses. The next run writes to the new location/container.

## Conversion profiles

StereoFit aims for compatibility with inexpensive head units rather than
archival quality. The profile lives in `stereofit/ffmpeg_backend.py`.

### Video output (MP4 default)

- Container: MP4 with the index at the start (`-movflags +faststart`).
- Video: H.264 Constrained Baseline profile, level 4.0 (`libx264 -profile:v
  baseline -level:v 4.0`), CRF 23, `medium` preset, 8-bit 4:2:0 (`yuv420p`),
  30 fps.
- Resolution: scaled down to fit within the selected **MAX RESOLUTION**
  (1920x1080 by default, optionally 1280x720, 854x480 or No limit) while
  preserving aspect ratio; dimensions are rounded to even numbers. Smaller
  videos are not upscaled. This includes portrait videos (for example
  1080x1920 becomes 608x1080 at the default limit). No limit keeps the source
  dimensions without applying a scale filter. Scaling to an optional lower
  limit can cause playback issues on some stereos, so the app warns when 720p
  or 480p is selected.
- Audio: AAC-LC, 160 kbit/s, 48 kHz, stereo. A video without an audio track is
  still converted without inventing audio.
- Streams: the first video stream and first audio stream are kept. Subtitles,
  data streams, attachments, chapters and container metadata are dropped.
- Other ticked video containers use a matching profile in the same backend:
  for example MKV, MOV, TS, FLV and 3GP use H.264 + AAC; AVI uses H.264 + MP3;
  WebM uses VP9 + Opus; OGV uses Theora + Vorbis; MPEG/MPG use MPEG-2 + MP3;
  VOB uses MPEG-2 + MP2; MXF uses MPEG-2 + PCM; M2V writes MPEG-2 without
  audio.

### Audio output (MP3 default)

- MP3 (`libmp3lame`) at 192 kbit/s, 44.1 kHz, stereo, ID3v2.3 and ID3v1 tags.
- Only the first audio stream is kept (`-vn -sn -dn`); cover art and any video
  track are removed. Variable-frame-rate or multichannel sources are normalised
  to stereo by FFmpeg's default downmix.
- Other ticked audio containers select matching audio encoders in
  `stereofit/ffmpeg_backend.py`: WAV, AIFF/AIF and CAF write PCM; FLAC writes
  FLAC; M4A/AAC write AAC; OGG/OGA write Vorbis; OPUS writes Opus; WMA writes
  WMA v2; AC3 writes AC-3; ALAC writes ALAC; MKA writes MP3; WV writes
  WavPack; AMR writes AMR-NB at 8 kHz mono.

The **Audio only** checkbox uses the selected audio profile for every video
input and for audio inputs whose container or encoding is unticked;
compatible audio inputs pass through unchanged. Selecting another compatible
output format replaces the MP4/MP3 commands with the corresponding container
profile (for example WAV writes 16-bit PCM stereo, and MKV keeps H.264/AAC).

> **Container + encoding validation.** An extension only names a container.
> Every added file is probed with FFprobe, and ticked containers are trusted
> only when their primary encodings are ticked as well and fit the pass-through
> limits (at most the selected maximum resolution, 1920x1080 by default, ≤30
> fps, 8-bit 4:2:0, stereo, ≤48 kHz). Codec
> profiles/levels and bitrates are not inspected, and only primary streams are
> considered. The active output containers and required output encodings
> (`H.264 / AVC`, `AAC`, `MP3`) are locked ticked in the interface.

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

### GitHub Actions

The workflow in `.github/workflows/tests.yml` is **manual-only**. It runs the
full test suite under Xvfb plus the AppImage build on Python 3.11 Linux, and a
separate macOS arm64 job that builds the app and DMG and uploads both artifacts.
This repository is private, and automatic workflow runs on private repositories
consume the account's included Actions minutes, so pushes do not trigger it.
To run it, open **Actions → CI (manual) → Run workflow**. Running the same
commands locally costs nothing:

```bash
xvfb-run -a python -m pytest -q
scripts/build_appimage.sh --clean
scripts/build_macos.sh --clean
```

If the repository becomes public, standard GitHub-hosted runners are free for
public repositories and `push` / `pull_request` triggers can be added back
under `on:`.

### Performance notes

File rows are drawn on a single classic Tk canvas each rather than assembled
from several CustomTkinter widgets, and the two lists update existing rows in
place. Ticking a container or encoding, toggling Audio only or removing one
file only redraws the rows whose content actually changed; rows are never
recreated wholesale. Adding hundreds of files is fast, and the encodings are
then inspected by a small background worker pool of FFprobe processes. Rows
show `CHECK` until analysis finishes and the plan is applied in one in-place
pass; Convert stays disabled during that window. File-copy progress events are
throttled so large copies cannot flood the UI event queue.

Project layout:

```
stereofit/
  app.py              CustomTkinter window, drag and drop, analysis, wiring
  ui.py               Canvas rows, pills, empty states and reusable widgets
  theme.py            Colours, fonts, icon path
  codecs.py           Encoding families and FFprobe-name mappings
  media.py            FFprobe inspection and MediaInfo dataclasses
  compatibility.py    Blacklist loading, validation and compatibility rules
  scanner.py          Drop/file/folder scanning and de-duplication
  planner.py          Codec/limit checks, actions, output naming and collisions
  ffmpeg_backend.py   FFmpeg/ffprobe discovery, commands, engine and safe copy
  details.py          Stream descriptions for the File details window
  settings.py         Per-user settings and fingerprint-aware preferences
  models.py           Shared dataclasses and enums
  data/blacklist.json Shipped container and encoding defaults loaded at startup
  assets/             Generated app icon
docs/
  screenshots/        README screenshots of the current interface
packaging/
  requirements-appimage.txt  Pinned runtime packages bundled in the AppImage
  requirements-macos.txt     Pinned runtime packages bundled in the macOS app
  appimage/           AppRun, desktop entry, AppStream metadata, notices
  macos/              Info.plist template, app launcher, notices, GPLv3 text
scripts/
  build_appimage.sh   Builds dist/StereoFit-<version>-x86_64.AppImage
  build_macos.sh      Builds dist/StereoFit-<version>-arm64.dmg
  make_icon.py        Regenerates the icon with Pillow
tests/                pytest suite (unit, FFmpeg integration, GUI)
dist/                 Generated AppImage/DMG artifacts (ignored by git)
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and
[LICENSE](LICENSE) (MIT).

## Known limitations and ideas

- Compatibility checks the container, the primary video/audio encoding
  families, pixel format class, resolution, frame rate, channel count and
  sample rate, as described above. It does not inspect codec profile/level
  details (for example High vs Baseline H.264), bitrate, variable-frame-rate
  behaviour, or secondary audio/subtitle streams. A ticked MP4 containing
  unusual H.264 parameters within the size/fps limits will therefore pass
  through; tick only the containers and encodings you have verified.
- Pass-through safety limits mirror the conversion target (maximum resolution
  1080p by default with 720p, 480p and No limit presets, 30 fps, 8-bit 4:2:0,
  stereo, 48 kHz). The resolution limit is selectable; the other limits are not
  user-configurable yet.
- Output is flattened; folder structure from the source is not preserved.
- One FFmpeg job runs at a time. Converted video is fixed to 30 fps and the
  selected maximum resolution (1080p by default); there are no quality or
  bitrate controls in the UI yet. The encoder settings for each output
  container live in `ffmpeg_backend.py`; containers without a dedicated profile
  fall back to the default H.264/AAC or MP3 arguments, so stick to the profiled
  formats listed above.
- Only the first video and first audio stream are kept; subtitles, chapters and
  most metadata are dropped. DRM-protected files are not supported.
- If a unit rejects even StereoFit's Baseline MP4 or MP3 output, the stereo may
  not support those formats at all; choose another ticked container, or edit
  its encoder profile in `ffmpeg_backend.py`.
- Drag and drop relies on `tkinterdnd2`/TkDND, which may not receive drops from
  Wayland-native file managers under XWayland. The browse buttons always work.

Roadmap ideas: quality/bitrate presets for each output format, optional
folder-structure preservation, parallel jobs on multi-core machines, per-file
format overrides, and standalone Windows builds (the Linux x86_64 AppImage
lives in `scripts/build_appimage.sh` and the macOS Apple Silicon DMG lives in
`scripts/build_macos.sh`).
