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

- Core tests cover blacklist loading, scanning, planning, settings and
  FFmpeg integration. The integration tests create tiny real media files with
  FFmpeg, so install FFmpeg to exercise them; they are skipped automatically
  when it is missing.
- GUI tests are in `tests/test_app_gui.py`. They need a graphical display and
  open real (small) application windows. On a headless Linux machine use:

  ```bash
  xvfb-run -a python -m pytest -q
  ```

  On Linux without `DISPLAY` the GUI tests are skipped.
- Please run the full suite before opening a pull request, and add or update
  tests for behaviour changes.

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
- Follow the existing style (type hints, `from __future__ import annotations`,
  small functions, docstrings on public helpers). We target Python 3.9, so
  avoid syntax newer than 3.9 in runtime code.

## Changing the blacklist or conversion profile

- The shipped defaults live in `stereofit/data/blacklist.json`. Changing it
  changes its fingerprint, so users who saved ticks automatically fall back to
  the new defaults; mention the change in your pull request.
- Conversion settings (H.264/AAC and MP3 options) are constants and command
  builders in `stereofit/ffmpeg_backend.py`. Keep outputs conservative for
  older head units, and add an integration test if you change stream
  parameters.
- Regenerate `stereofit/assets/icon.png` and `icon.ico` with
  `python scripts/make_icon.py` after editing the icon script.

## Reporting bugs

Please include:

- your operating system and Python version,
- `ffmpeg -version` output,
- what you dragged in, what format was ticked, and whether Audio only was on,
- the exact error shown in the output pane (if any), and
- whether drag-and-drop worked or you used Add files / Add folder.

Never attach private media; a tiny FFmpeg-generated sample that reproduces the
problem is much more useful.

## License

By contributing, you agree that your contributions are licensed under the MIT
License in [LICENSE](LICENSE).
