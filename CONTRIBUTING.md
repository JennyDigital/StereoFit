# Contributing to StereoFit

Thanks for helping make picky car stereos a little easier to live with! Bug
reports, blacklist updates, UI improvements and documentation fixes are all
welcome.

## Getting set up

1. Install Python 3.9+, Tk for your platform, and FFmpeg/ffprobe (see the
   [README](README.md#requirements)).
2. Create a virtual environment and install the development requirements:

   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   python -m pip install -r requirements-dev.txt
   python -m pip install -e .
   ```

3. Run the application with `python -m stereofit` and the tests with
   `python -m pytest -q`.

## Running the tests

- Core tests cover blacklist loading, encoding-family mapping, FFprobe media
  inspection, file detail formatting, scanning, codec/limit-aware planning,
  settings and FFmpeg integration. The integration tests create tiny real media
  files with FFmpeg, so install FFmpeg to exercise them; they are skipped
  automatically when it is missing.
- GUI tests are in `tests/test_app_gui.py`. They need a graphical display and
  open real (small) application windows. On a headless Linux machine use:

  ```bash
  xvfb-run -a python -m pytest -q
  ```

  On Linux without `DISPLAY` the GUI tests are skipped.
- Please run the full suite before opening a pull request, and add or update
  tests for behaviour changes.
- The GitHub Actions workflow is manual-only so pushes to this private
  repository do not spend Actions minutes. Run it from **Actions → CI (manual)
  → Run workflow** when you want a clean-machine test plus an AppImage artifact;
  otherwise run the two local commands above.

## Guidelines

- Keep the interface usable at 1180x720 and on a 1920x1080 display. Row text is
  re-fitted when panes resize; prefer short, clear labels.
- Compatible files must stay untouched (byte-for-byte copies). Never move,
  overwrite or delete source files.
- Write outputs through a temporary file and rename into place. A failed or
  cancelled job must not leave partial files or destroy a previous good output.
- Any worker thread must stay away from Tk widgets; send events back to the
  main thread through the queue used by `StereoFitApp`.
- New user-facing text should stay in plain English and avoid emoji, which do
  not render consistently in Tk across platforms.
- File rows are canvas-drawn on purpose for speed. Keep them as one canvas per
  row, update existing rows in place in `_rebuild_rows()` instead of recreating
  the lists, and avoid adding heavy CustomTkinter widgets inside rows or
  progress callbacks that emit per chunk without throttling.
- Follow the existing style (type hints, `from __future__ import annotations`,
  small functions, docstrings on public helpers). We target Python 3.9, so
  avoid syntax newer than 3.9 in runtime code.
- Keep [README.md](README.md) and the screenshots in `docs/screenshots/` in sync
  with interface changes. Refresh any affected image at the default 1440x900
  window size (and dialogs at their default sizes) so captions and controls
  match the current UI.

## Changing the blacklist or conversion profile

- The shipped defaults live in `stereofit/data/blacklist.json`. It covers both
  container extensions and encoding families (`video_codecs`/`audio_codecs`
  plus their incompatible lists). Changing it changes the fingerprint, so users
  who saved ticks automatically fall back to the new defaults; mention the
  change in your pull request.
- Encoding families and the raw FFprobe codec names they cover are defined in
  `stereofit/codecs.py`. New FFprobe names for an existing family belong in
  that spec's `ffprobe_names`; add a new `CodecSpec` (and blacklist entry) for
  a genuinely new family, plus tests in `test_media.py` and
  `test_compatibility.py`.
- Selectable maximum-resolution presets live in `stereofit/models.py`
  (`RESOLUTION_LIMITS`) and feed both the planner and FFmpeg scale filter.
- The other pass-through safety limits (frame rate, 8-bit 4:2:0, channels,
  sample rate) live at the top of `stereofit/planner.py` and must stay in sync
  with the conversion profile.
- Conversion profiles are constants and command builders in
  `stereofit/ffmpeg_backend.py`. Each selectable output container maps to an
  encoder profile there; keep outputs conservative for older head units, and add
  an integration test if you change stream parameters.
- Regenerate `stereofit/assets/icon.png` and `icon.ico` with
  `python scripts/make_icon.py` after editing the icon script.

## Building and testing the installers

The Linux x86_64 AppImage is built by `scripts/build_appimage.sh`; see the
[README](README.md#appimage-linux-x86_64) for prerequisites and options. The
build needs no host Python, Tk or FFmpeg: it downloads a pinned standalone
Python runtime and static FFmpeg build into `build/appimage-cache`, installs the
packages pinned in `packaging/requirements-appimage.txt`, stages the AppDir in
`build/appimage`, and writes `dist/StereoFit-<version>-x86_64.AppImage`.

The macOS Apple Silicon app and DMG are built by `scripts/build_macos.sh`; see
the [README](README.md#macos-app-apple-silicon) for prerequisites and options.
It runs on an arm64 Mac with no host Python, Tk or FFmpeg required: it caches a
pinned standalone Python runtime and static arm64 FFmpeg builds in
`build/macos-cache`, installs `packaging/requirements-macos.txt` and StereoFit
into `StereoFit.app/Contents/Resources/python`, stages the bundle in
`build/macos`, ad-hoc signs it by default, and writes
`dist/StereoFit-<version>-arm64.dmg` with an Applications symlink for drag-to-
install.

When changing packaging:

- Keep the Python, FFmpeg and dependency versions pinned, and update the
  matching SHA-256 checksums in `scripts/build_appimage.sh` and
  `scripts/build_macos.sh` together with the matching `NOTICE.txt.in` template.
- `packaging/appimage/AppRun` and `packaging/macos/StereoFit` are POSIX `sh`
  and must keep working when the app lives at a path with spaces. Both put the
  bundled FFmpeg directory first on `PATH`, unset host Python variables, and
  point Tcl/Tk at the bundled script libraries. The macOS launcher lives at
  `Contents/MacOS/StereoFit` and resolves `Contents/Resources` relative to
  itself.
- Run `scripts/build_macos.sh` and test the mounted DMG on an arm64 Mac: drag
  the app to Applications (or a temporary folder), launch it, check that the
  footer chip reports the bundled FFmpeg version, and try a small conversion
  plus Audio only mode. Also check that drag and drop loads TkDND; only the
  `osx-arm64-tcl9` TkDND directory is bundled.
- Packaging templates live in `packaging/appimage/` and `packaging/macos/`; the
  bundle identifier `io.github.JennyDigital.StereoFit` and the AppStream
  component id must stay in sync with the generated desktop file name and
  `Info.plist`.
- `scripts/build_macos.sh --sign "Developer ID Application: ..."` signs with a
  real certificate; the default ad-hoc signature is intended for local use and
  open-source source builds.

## Reporting bugs

Please include:

- your operating system and Python version,
- `ffmpeg -version` output,
- what you dragged in, which container and encoding ticks were set, and whether
  Audio only was on,
- the exact error shown in the output pane (if any), and
- whether drag-and-drop worked or you used Add files / Add folder.

Never attach private media; a tiny FFmpeg-generated sample that reproduces the
problem is much more useful.

## License

By contributing, you agree that your contributions are licensed under the MIT
License in [LICENSE](LICENSE).
