#!/usr/bin/env bash
#
# Build a self-contained StereoFit AppImage for x86_64 Linux.
#
# The AppImage bundles:
#   * a relocatable standalone Python 3.11 runtime with Tcl/Tk 9
#   * pinned CustomTkinter, tkinterdnd2, Pillow and their dependencies
#   * StereoFit itself, its blacklist and icons
#   * static ffmpeg and ffprobe binaries
#   * AppRun, desktop entry, AppStream metadata and license notices
#
# Requirements on the build machine: bash, curl, tar, xz, sha256sum, mksquashfs,
# and appimagetool (found on PATH, or downloaded automatically into the cache).
# Python is NOT needed on the build machine; the bundled runtime does the work.
#
# Usage: scripts/build_appimage.sh [options]

set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

# ----------------------------------------------------------------- pinned inputs
ARCH="x86_64"
APP_ID="io.github.JennyDigital.StereoFit"
PYTHON_VERSION="3.11.18"
PBS_RELEASE="20261215"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/cpython-${PYTHON_VERSION}%2B${PBS_RELEASE}-x86_64-unknown-linux-gnu-install_only.tar.gz"
PBS_SHA256="ef9f5f57239a37e2b2cb0d8b46224e0d42726a6cf052eb66031674138bc35388"

# FFmpeg-Builds static Linux GPL build.  The autobuild tag is a monthly
# snapshot that is retained for two years, so the URL and checksum stay stable.
FFMPEG_VERSION="8.1.3"
FFMPEG_BUILD="n8.1.3-1018-g945159fc5b"
FFMPEG_RELEASE="autobuild-2026-11-30-12-45"
FFMPEG_ARCHIVE_NAME="ffmpeg-${FFMPEG_BUILD}-linux64-gpl-8.1.tar.xz"
FFMPEG_URL="https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/${FFMPEG_RELEASE}/${FFMPEG_ARCHIVE_NAME}"
FFMPEG_SHA256="3bd3f0fbc19de29dc1ab395ca8539cd4f202d6a95be6a7ff7a8e2ddb966f92da"

APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"

# --------------------------------------------------------------------- options
VERSION="$(sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' "$ROOT_DIR/stereofit/__init__.py" | head -n 1)"
BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build/appimage}"
CACHE_DIR="${CACHE_DIR:-$ROOT_DIR/build/appimage-cache}"
OUTPUT="${OUTPUT:-$ROOT_DIR/dist/StereoFit-${VERSION}-${ARCH}.AppImage}"
COMPRESSION="${COMPRESSION:-xz}"
CLEAN=0

usage() {
    cat <<EOF
Build a self-contained StereoFit AppImage (${ARCH} Linux).

Options:
  --output FILE         Write the AppImage to FILE
                        (default: $ROOT_DIR/dist/StereoFit-${VERSION}-${ARCH}.AppImage)
  --build-dir DIR       Directory for the staging AppDir and logs
                        (default: $ROOT_DIR/build/appimage)
  --cache-dir DIR       Directory for downloaded archives and appimagetool
                        (default: $ROOT_DIR/build/appimage-cache)
  --compression TYPE    SquashFS compression with a system appimagetool: xz
                        (smaller, default) or gzip (faster).  An auto-downloaded
                        appimagetool ships a zstd-only mksquashfs, so zstd is
                        used automatically in that case.
  --clean               Delete the staging build directory before starting
  -h, --help            Show this help and exit

Environment overrides: BUILD_DIR, CACHE_DIR, OUTPUT, COMPRESSION, APPIMAGETOOL.
Pinned Python: ${PYTHON_VERSION} (python-build-standalone ${PBS_RELEASE}).
Pinned FFmpeg: ${FFMPEG_VERSION} static build (${FFMPEG_BUILD}).
EOF
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

info() {
    # Progress goes to stderr so helper functions whose stdout is captured
    # (such as resolve_appimagetool) only emit their return value.
    printf '\n==> %s\n' "$*" >&2
}

while (($#)); do
    case "$1" in
        --output)
            (($# >= 2)) || die "--output needs a file path"
            OUTPUT="$2"
            shift 2
            ;;
        --build-dir)
            (($# >= 2)) || die "--build-dir needs a directory"
            BUILD_DIR="$2"
            shift 2
            ;;
        --cache-dir)
            (($# >= 2)) || die "--cache-dir needs a directory"
            CACHE_DIR="$2"
            shift 2
            ;;
        --compression)
            (($# >= 2)) || die "--compression needs xz or gzip"
            COMPRESSION="$2"
            shift 2
            ;;
        --clean)
            CLEAN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            die "unknown option: $1"
            ;;
    esac
done

[[ -n "$VERSION" ]] || die "could not read __version__ from stereofit/__init__.py"
[[ "$ARCH" == "x86_64" ]] || die "this script currently supports x86_64 only (ARCH=$ARCH)"
case "$COMPRESSION" in
    xz|gzip) ;;
    *) die "--compression must be xz or gzip, got: $COMPRESSION" ;;
esac

# The auto-downloaded appimagetool ships a zstd-only mksquashfs, while some
# distro-packaged versions only support xz/gzip.  Remember which one we will
# use so the compression flag can be chosen accordingly.
APPIMAGETOOL_FALLBACK=0
if [[ -z "${APPIMAGETOOL:-}" ]] && ! command -v appimagetool >/dev/null 2>&1; then
    APPIMAGETOOL_FALLBACK=1
fi

# Resolve paths so the build works from any current directory.
mkdir -p "$BUILD_DIR" "$CACHE_DIR"
BUILD_DIR="$(cd -- "$BUILD_DIR" && pwd)"
CACHE_DIR="$(cd -- "$CACHE_DIR" && pwd)"
OUTPUT_DIR="$(dirname -- "$OUTPUT")"
mkdir -p "$OUTPUT_DIR"
OUTPUT="$(cd -- "$OUTPUT_DIR" && pwd)/$(basename -- "$OUTPUT")"
if [[ "$OUTPUT" != *.AppImage ]]; then
    die "output file name must end in .AppImage: $OUTPUT"
fi

APPDIR="$BUILD_DIR/StereoFit.AppDir"
PYTHON_ARCHIVE="$CACHE_DIR/python-build-standalone-${PYTHON_VERSION}.tar.gz"
FFMPEG_ARCHIVE="$CACHE_DIR/${FFMPEG_ARCHIVE_NAME}"
APPDIR_TOOL="$BUILD_DIR/appimagetool.log"
BUILD_DATE="$(date -u +%Y-%m-%d)"

for command in curl tar xz sha256sum; do
    command -v "$command" >/dev/null 2>&1 || die "required command not found: $command"
done

# --------------------------------------------------------------------- helpers
download_verified() {
    local url="$1" dest="$2" expected_sha="$3"
    if [[ -f "$dest" ]]; then
        if [[ -z "$expected_sha" ]] || printf '%s  %s\n' "$expected_sha" "$dest" | sha256sum -c --status - 2>/dev/null; then
            info "Using cached $(basename -- "$dest")"
            return 0
        fi
        info "Cached $(basename -- "$dest") has the wrong checksum; downloading again"
    fi
    mkdir -p "$(dirname -- "$dest")"
    local tmp="${dest}.download"
    info "Downloading $url"
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 30 -o "$tmp" "$url" \
        || die "download failed: $url"
    if [[ -n "$expected_sha" ]]; then
        if ! printf '%s  %s\n' "$expected_sha" "$tmp" | sha256sum -c --status -; then
            rm -f "$tmp"
            die "checksum mismatch for downloaded file: $url"
        fi
    fi
    mv -f "$tmp" "$dest"
}

resolve_appimagetool() {
    if [[ -n "${APPIMAGETOOL:-}" ]]; then
        [[ -x "$APPIMAGETOOL" ]] || die "APPIMAGETOOL is not executable: $APPIMAGETOOL"
        printf '%s\n' "$APPIMAGETOOL"
        return 0
    fi
    if command -v appimagetool >/dev/null 2>&1; then
        command -v appimagetool
        return 0
    fi

    local image="$CACHE_DIR/appimagetool-x86_64.AppImage"
    local extracted="$CACHE_DIR/appimagetool-extracted"
    if [[ ! -x "$extracted/AppRun" ]]; then
        download_verified "$APPIMAGETOOL_URL" "$image" ""
        chmod +x "$image"
        rm -rf "$CACHE_DIR/squashfs-root" "$extracted"
        info "Extracting downloaded appimagetool"
        (cd "$CACHE_DIR" && "$image" --appimage-extract >/dev/null) \
            || die "could not extract appimagetool"
        mv "$CACHE_DIR/squashfs-root" "$extracted"
    fi
    printf '%s\n' "$extracted/AppRun"
}

# ------------------------------------------------------------------ preparation
if ((CLEAN)); then
    info "Removing previous build directory $BUILD_DIR"
    rm -rf "$BUILD_DIR"
    mkdir -p "$BUILD_DIR"
fi

download_verified "$PBS_URL" "$PYTHON_ARCHIVE" "$PBS_SHA256"
download_verified "$FFMPEG_URL" "$FFMPEG_ARCHIVE" "$FFMPEG_SHA256"

# ============================================================== 1. Python runtime
info "Staging Python ${PYTHON_VERSION} runtime (with Tcl/Tk 9)"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/python"
tar -xzf "$PYTHON_ARCHIVE" -C "$APPDIR/usr/python" --strip-components=1

PY="$APPDIR/usr/python/bin/python3"
[[ -x "$PY" ]] || die "standalone Python archive did not contain bin/python3"
"$PY" --version

run_bundled_python() {
    # Keep host Python environment variables and user site-packages out of the build.
    (cd "$BUILD_DIR" && env -u PYTHONHOME -u PYTHONPATH PYTHONNOUSERSITE=1 "$PY" "$@")
}

# ============================================================ 2. Python packages
info "Installing pinned Python dependencies"
run_bundled_python -m pip install \
    --no-cache-dir \
    --disable-pip-version-check \
    --no-warn-script-location \
    --only-binary=:all: \
    --requirement "$ROOT_DIR/packaging/requirements-appimage.txt"

info "Installing StereoFit ${VERSION}"
run_bundled_python -m pip install \
    --no-cache-dir \
    --no-deps \
    --no-build-isolation \
    --disable-pip-version-check \
    --no-warn-script-location \
    "$ROOT_DIR"

# ============================================================= 3. Bundled FFmpeg
info "Staging FFmpeg ${FFMPEG_VERSION} static binaries (ffmpeg and ffprobe)"
FFMPEG_STAGE="$BUILD_DIR/ffmpeg-stage"
rm -rf "$FFMPEG_STAGE"
mkdir -p "$FFMPEG_STAGE"
tar -xJf "$FFMPEG_ARCHIVE" -C "$FFMPEG_STAGE"
FFMPEG_DIR="$(find "$FFMPEG_STAGE" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
FFMPEG_BIN="$FFMPEG_DIR/bin"
[[ -n "$FFMPEG_DIR" && -x "$FFMPEG_BIN/ffmpeg" && -x "$FFMPEG_BIN/ffprobe" ]] \
    || die "FFmpeg archive did not contain bin/ffmpeg and bin/ffprobe"
install -m 0755 "$FFMPEG_BIN/ffmpeg" "$APPDIR/usr/bin/ffmpeg"
install -m 0755 "$FFMPEG_BIN/ffprobe" "$APPDIR/usr/bin/ffprobe"

# Capture output before grepping: with `set -o pipefail`, `ffmpeg | grep -q`
# can report failure when grep closes the pipe early and ffmpeg gets SIGPIPE.
FFMPEG_ENCODERS="$("$APPDIR/usr/bin/ffmpeg" -hide_banner -encoders 2>/dev/null)"
grep -q 'libx264' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the libx264 encoder"
grep -q 'libmp3lame' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the libmp3lame encoder"
grep -Eq ' A[^ ]* +aac ' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the AAC encoder"
FFPROBE_VERSION="$("$APPDIR/usr/bin/ffprobe" -version 2>/dev/null)"
[[ "$FFPROBE_VERSION" == ffprobe\ version* ]] \
    || die "bundled ffprobe did not start"

# ============================================================== 4. Prune runtime
info "Pruning build tools, unused TkDND architectures and caches"
PY_ROOT="$APPDIR/usr/python"
PY_LIB="$PY_ROOT/lib/python3.11"
SITE="$PY_LIB/site-packages"

rm -rf \
    "$PY_ROOT/include" \
    "$PY_ROOT/share" \
    "$PY_LIB"/config-* \
    "$PY_LIB/idlelib" \
    "$PY_LIB/ensurepip" \
    "$PY_LIB/turtledemo" \
    "$PY_LIB/lib2to3" \
    "$PY_LIB/test" \
    "$PY_LIB/tkinter/tix.py"

rm -f \
    "$PY_ROOT"/bin/2to3* \
    "$PY_ROOT"/bin/idle3* \
    "$PY_ROOT"/bin/pydoc3* \
    "$PY_ROOT"/bin/pip* \
    "$PY_ROOT"/bin/python3.11-config \
    "$PY_ROOT"/bin/python3-config \
    "$PY_ROOT"/bin/stereofit

# pip/setuptools/wheel were only needed to populate site-packages.  Keep
# packaging and darkdetect: CustomTkinter imports both at runtime.
rm -rf \
    "$SITE"/pip \
    "$SITE"/pip-*.dist-info \
    "$SITE"/setuptools \
    "$SITE"/setuptools-*.dist-info \
    "$SITE"/wheel \
    "$SITE"/wheel-*.dist-info \
    "$SITE"/_distutils_hack \
    "$SITE"/distutils-precedence.pth \
    "$SITE"/README.txt

# tkinterdnd2 ships TkDND binaries for every OS/architecture.  This AppImage is
# x86_64 Linux with Tcl/Tk 9, so keep only the matching directories.
for dnd_dir in "$SITE"/tkinterdnd2/tkdnd/*; do
    [[ -d "$dnd_dir" ]] || continue
    case "$(basename -- "$dnd_dir")" in
        linux-x64|linux-x64-tcl9) ;;
        *) rm -rf "$dnd_dir" ;;
    esac
done
rm -rf "$SITE"/tkinterdnd2/__pyinstaller

find "$SITE" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$PY_LIB" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true

# ======================================================== 5. Desktop integration
info "Writing launcher, desktop entry, AppStream metadata and notices"
DOC_DIR="$APPDIR/usr/share/doc/stereofit"
mkdir -p \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
    "$APPDIR/usr/share/metainfo" \
    "$DOC_DIR"

install -m 0755 "$ROOT_DIR/packaging/appimage/AppRun" "$APPDIR/AppRun"

render_template() {
    local source="$1" destination="$2"
    sed \
        -e "s/@VERSION@/${VERSION}/g" \
        -e "s/@DATE@/${BUILD_DATE}/g" \
        -e "s/@PYTHON_VERSION@/${PYTHON_VERSION}/g" \
        -e "s/@FFMPEG_VERSION@/${FFMPEG_VERSION}/g" \
        -e "s/@FFMPEG_BUILD@/${FFMPEG_BUILD}/g" \
        "$source" >"$destination"
}

render_template "$ROOT_DIR/packaging/appimage/stereofit.desktop.in" \
    "$APPDIR/${APP_ID}.desktop"
chmod 0644 "$APPDIR/${APP_ID}.desktop"
install -m 0644 "$APPDIR/${APP_ID}.desktop" "$APPDIR/usr/share/applications/${APP_ID}.desktop"

render_template "$ROOT_DIR/packaging/appimage/stereofit.appdata.xml.in" \
    "$APPDIR/usr/share/metainfo/${APP_ID}.appdata.xml"
chmod 0644 "$APPDIR/usr/share/metainfo/${APP_ID}.appdata.xml"

install -m 0644 "$ROOT_DIR/stereofit/assets/icon.png" "$APPDIR/stereofit.png"
install -m 0644 "$ROOT_DIR/stereofit/assets/icon.png" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps/stereofit.png"
ln -sfn stereofit.png "$APPDIR/.DirIcon"

install -m 0644 "$ROOT_DIR/LICENSE" "$DOC_DIR/LICENSE"
[[ -f "$FFMPEG_DIR/LICENSE.txt" ]] \
    || die "FFmpeg archive did not contain LICENSE.txt"
install -m 0644 "$FFMPEG_DIR/LICENSE.txt" "$DOC_DIR/ffmpeg-GPLv3.txt"
{
    printf 'FFmpeg %s\n\n' "$FFMPEG_BUILD"
    printf 'Static Linux x86_64 GPL build from FFmpeg-Builds:\n%s\n\n' "$FFMPEG_URL"
    "$APPDIR/usr/bin/ffmpeg" -version
} >"$DOC_DIR/ffmpeg-readme.txt"
render_template "$ROOT_DIR/packaging/appimage/NOTICE.txt.in" "$DOC_DIR/NOTICE.txt"
chmod 0644 "$DOC_DIR/NOTICE.txt"

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$APPDIR/${APP_ID}.desktop"
fi

# ============================================================== 6. Sanity checks
info "Checking bundled imports, blacklist and metadata"
(cd "$BUILD_DIR" && env -u PYTHONHOME -u PYTHONPATH PYTHONNOUSERSITE=1 "$PY" -c '
import sys
import tkinter
import PIL
import customtkinter
import tkinterdnd2
import stereofit
from stereofit.compatibility import CompatibilityRules

rules = CompatibilityRules.load()
assert rules.video_formats[0] == "mp4"
assert rules.audio_formats[0] == "mp3"
assert stereofit.__file__.startswith(sys.prefix), stereofit.__file__
print("Python", sys.version.split()[0], "| Tcl/Tk", tkinter.TclVersion, "| CustomTkinter", customtkinter.__version__, "| Pillow", PIL.__version__)
')

if command -v appstreamcli >/dev/null 2>&1; then
    appstreamcli validate --no-net "$APPDIR/usr/share/metainfo/${APP_ID}.appdata.xml" >/dev/null \
        || die "AppStream metadata validation failed (run: appstreamcli validate $APPDIR/usr/share/metainfo/${APP_ID}.appdata.xml)"
fi

if [[ ! -f "$PY_LIB/site-packages/stereofit/data/blacklist.json" ]]; then
    die "blacklist.json is missing from the staged AppDir"
fi

# ================================================================ 7. AppImage
command -v mksquashfs >/dev/null 2>&1 || die "mksquashfs is required by appimagetool (install squashfs-tools)"
APPIMAGETOOL_BIN="$(resolve_appimagetool)"
[[ -x "$APPIMAGETOOL_BIN" ]] || die "appimagetool is not executable: $APPIMAGETOOL_BIN"

PACKAGE_COMPRESSION="$COMPRESSION"
if ((APPIMAGETOOL_FALLBACK)) && [[ "$COMPRESSION" != "zstd" ]]; then
    info "Downloaded appimagetool uses zstd compression; using zstd instead of ${COMPRESSION}"
    PACKAGE_COMPRESSION="zstd"
fi

info "Packaging AppImage with ${PACKAGE_COMPRESSION} compression"
rm -f "$OUTPUT"
# AppStream metadata was validated offline above.  Skip appimagetool's own
# validation because it tries to fetch the homepage URL over the network,
# which makes builds fail when offline or before the repository is public.
if ! ARCH="$ARCH" "$APPIMAGETOOL_BIN" --no-appstream --comp "$PACKAGE_COMPRESSION" "$APPDIR" "$OUTPUT" >"$APPDIR_TOOL" 2>&1; then
    cat "$APPDIR_TOOL" >&2
    rm -f "$OUTPUT"
    die "appimagetool failed; full log: $APPDIR_TOOL"
fi
chmod +x "$OUTPUT"

# ============================================================== 8. Verification
info "Verifying the AppImage runs without host Python or FFmpeg"
VERSION_CHECK=""
if command -v timeout >/dev/null 2>&1; then
    VERSION_CHECK="$(timeout 90 "$OUTPUT" --appimage-extract-and-run --version 2>/dev/null || true)"
else
    VERSION_CHECK="$("$OUTPUT" --appimage-extract-and-run --version 2>/dev/null || true)"
fi
if [[ "$VERSION_CHECK" != "StereoFit ${VERSION}" ]]; then
    die "AppImage verification failed (got: ${VERSION_CHECK:-no output}); try running: $OUTPUT --appimage-extract-and-run --version"
fi

SIZE="$(du -h "$OUTPUT" | cut -f1)"
cat <<EOF

AppImage built successfully:
  $OUTPUT  ($SIZE)

Run it with:
  chmod +x "$OUTPUT"
  "$OUTPUT"

The AppImage bundles Python ${PYTHON_VERSION} with Tcl/Tk 9, CustomTkinter,
tkinterdnd2, Pillow, FFmpeg ${FFMPEG_VERSION}/ffprobe and StereoFit ${VERSION}.
If FUSE is unavailable (for example in some containers), run it with:
  "$OUTPUT" --appimage-extract-and-run
EOF
