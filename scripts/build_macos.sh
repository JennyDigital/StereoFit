#!/usr/bin/env bash
#
# Build a self-contained StereoFit app and drag-to-install DMG for macOS
# on Apple Silicon (arm64).
#
# The app bundle contains:
#   * a relocatable standalone Python 3.11 runtime with Tcl/Tk 9
#   * pinned CustomTkinter, tkinterdnd2, Pillow and their dependencies
#   * StereoFit itself, its blacklist and icons
#   * static arm64 ffmpeg and ffprobe binaries
#   * an Info.plist, .icns icon and license notices
#
# The DMG contains StereoFit.app next to an Applications symlink, so users drag
# the app into Applications in the usual way.
#
# Requirements on the build machine: macOS on Apple Silicon with the built-in
# curl, tar, unzip, shasum, sips, iconutil, codesign, hdiutil and plutil tools.
# Python is NOT needed on the build machine; the bundled runtime does the work.
#
# Usage: scripts/build_macos.sh [options]

set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

# ----------------------------------------------------------------- pinned inputs
ARCH="arm64"
APP_ID="io.github.JennyDigital.StereoFit"
PYTHON_VERSION="3.11.18"
PBS_RELEASE="20261215"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/cpython-${PYTHON_VERSION}%2B${PBS_RELEASE}-aarch64-apple-darwin-install_only.tar.gz"
PBS_SHA256="d9fcb9ccd4e3bc66bc775bdf595789bc5bd1a12716d2742a0f071e7f8502446f"

# Static macOS arm64 GPL builds from Martin Riedl's FFmpeg build server.
# Pinned to a specific snapshot that is retained server-side.
FFMPEG_BUILD="N-129895-g2e35c08f41"
FFMPEG_RELEASE="1797088830_${FFMPEG_BUILD}"
FFMPEG_BASE_URL="https://ffmpeg.martin-riedl.de/download/macos/arm64/${FFMPEG_RELEASE}"
FFMPEG_URL="${FFMPEG_BASE_URL}/ffmpeg.zip"
FFPROBE_URL="${FFMPEG_BASE_URL}/ffprobe.zip"
FFMPEG_SHA256="15a432b28852067691481a9a91ecac3fba741c19cc00eff99fcf8a8135a85d20"
FFPROBE_SHA256="fc0a454f648baf4b8e2c1aa299307c29bb2713eb97afe73d383824d77121c563"

# --------------------------------------------------------------------- options
VERSION="$(sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' "$ROOT_DIR/stereofit/__init__.py" | head -n 1)"
BUILD_DIR="${BUILD_DIR:-$ROOT_DIR/build/macos}"
CACHE_DIR="${CACHE_DIR:-$ROOT_DIR/build/macos-cache}"
OUTPUT="${OUTPUT:-$ROOT_DIR/dist/StereoFit-${VERSION}-${ARCH}.dmg}"
SIGN_IDENTITY="${SIGN_IDENTITY:--}"
CLEAN=0

usage() {
    cat <<EOF
Build a self-contained StereoFit app and DMG (${ARCH} macOS, Apple Silicon).

Options:
  --output FILE         Write the DMG to FILE
                        (default: $ROOT_DIR/dist/StereoFit-${VERSION}-${ARCH}.dmg)
  --build-dir DIR       Directory for the app staging, DMG staging and logs
                        (default: $ROOT_DIR/build/macos)
  --cache-dir DIR       Directory for downloaded archives
                        (default: $ROOT_DIR/build/macos-cache)
  --sign IDENTITY       codesign identity, for example a Developer ID
                        Application certificate. Defaults to "-" (ad-hoc).
  --clean               Delete the staging build directory before starting
  -h, --help            Show this help and exit

Environment overrides: BUILD_DIR, CACHE_DIR, OUTPUT, SIGN_IDENTITY.
Pinned Python: ${PYTHON_VERSION} (python-build-standalone ${PBS_RELEASE}).
Pinned FFmpeg: ${FFMPEG_BUILD} static build.
EOF
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

info() {
    # Progress goes to stderr so helper functions whose stdout is captured
    # only emit their return value.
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
        --sign)
            (($# >= 2)) || die "--sign needs a codesign identity"
            SIGN_IDENTITY="$2"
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
[[ "$(uname -s)" == Darwin ]] || die "this script builds a macOS app and must run on macOS"
[[ "$(uname -m)" == arm64 ]] || die "this script builds an Apple Silicon (arm64) app and must run on an arm64 Mac"
[[ -s "$ROOT_DIR/packaging/macos/ffmpeg-GPLv3.txt" ]] \
    || die "packaging/macos/ffmpeg-GPLv3.txt is missing"

# Resolve paths so the build works from any current directory.
mkdir -p "$BUILD_DIR" "$CACHE_DIR"
BUILD_DIR="$(cd -- "$BUILD_DIR" && pwd)"
CACHE_DIR="$(cd -- "$CACHE_DIR" && pwd)"
OUTPUT_DIR="$(dirname -- "$OUTPUT")"
mkdir -p "$OUTPUT_DIR"
OUTPUT="$(cd -- "$OUTPUT_DIR" && pwd)/$(basename -- "$OUTPUT")"
if [[ "$OUTPUT" != *.dmg ]]; then
    die "output file name must end in .dmg: $OUTPUT"
fi

APP="$BUILD_DIR/StereoFit.app"
PYTHON_ARCHIVE="$CACHE_DIR/python-build-standalone-${PYTHON_VERSION}-macos-${ARCH}.tar.gz"
FFMPEG_ARCHIVE="$CACHE_DIR/ffmpeg-${FFMPEG_BUILD}-macos-${ARCH}.zip"
FFPROBE_ARCHIVE="$CACHE_DIR/ffprobe-${FFMPEG_BUILD}-macos-${ARCH}.zip"
BUILD_DATE="$(date -u +%Y-%m-%d)"
HDIUTIL_LOG="$BUILD_DIR/hdiutil.log"

for command in curl tar unzip shasum sips iconutil codesign hdiutil plutil xattr; do
    command -v "$command" >/dev/null 2>&1 || die "required command not found: $command"
done

# --------------------------------------------------------------------- helpers
download_verified() {
    local url="$1" dest="$2" expected_sha="$3"
    if [[ -f "$dest" ]]; then
        if [[ -z "$expected_sha" ]] || printf '%s  %s\n' "$expected_sha" "$dest" | shasum -a 256 -c --status - 2>/dev/null; then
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
        if ! printf '%s  %s\n' "$expected_sha" "$tmp" | shasum -a 256 -c --status -; then
            rm -f "$tmp"
            die "checksum mismatch for downloaded file: $url"
        fi
    fi
    mv -f "$tmp" "$dest"
}

render_template() {
    local source="$1" destination="$2"
    sed \
        -e "s/@VERSION@/${VERSION}/g" \
        -e "s/@DATE@/${BUILD_DATE}/g" \
        -e "s/@APP_ID@/${APP_ID}/g" \
        -e "s/@PYTHON_VERSION@/${PYTHON_VERSION}/g" \
        -e "s/@PBS_RELEASE@/${PBS_RELEASE}/g" \
        -e "s/@FFMPEG_BUILD@/${FFMPEG_BUILD}/g" \
        -e "s|@FFMPEG_URL@|${FFMPEG_URL}|g" \
        "$source" >"$destination"
}

MOUNT_DIR=""
cleanup_mount() {
    if [[ -n "$MOUNT_DIR" ]]; then
        hdiutil detach "$MOUNT_DIR" >/dev/null 2>&1 || true
        rmdir "$MOUNT_DIR" >/dev/null 2>&1 || true
    fi
}
trap cleanup_mount EXIT

# ------------------------------------------------------------------ preparation
if ((CLEAN)); then
    info "Removing previous build directory $BUILD_DIR"
    rm -rf "$BUILD_DIR"
    mkdir -p "$BUILD_DIR"
fi

download_verified "$PBS_URL" "$PYTHON_ARCHIVE" "$PBS_SHA256"
download_verified "$FFMPEG_URL" "$FFMPEG_ARCHIVE" "$FFMPEG_SHA256"
download_verified "$FFPROBE_URL" "$FFPROBE_ARCHIVE" "$FFPROBE_SHA256"

# ============================================================== 1. App skeleton
info "Staging StereoFit.app skeleton and Python ${PYTHON_VERSION} runtime (with Tcl/Tk 9)"
rm -rf "$APP"
mkdir -p \
    "$APP/Contents/MacOS" \
    "$APP/Contents/Resources/bin" \
    "$APP/Contents/Resources/python" \
    "$APP/Contents/Resources/doc/stereofit"
RES="$APP/Contents/Resources"
PY_ROOT="$RES/python"
PY="$PY_ROOT/bin/python3.11"
tar -xzf "$PYTHON_ARCHIVE" -C "$PY_ROOT" --strip-components=1

[[ -x "$PY" ]] || die "standalone Python archive did not contain bin/python3.11"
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
    --requirement "$ROOT_DIR/packaging/requirements-macos.txt"

info "Installing StereoFit ${VERSION}"
run_bundled_python -m pip install \
    --no-cache-dir \
    --no-deps \
    --no-build-isolation \
    --disable-pip-version-check \
    --no-warn-script-location \
    "$ROOT_DIR"

# ============================================================= 3. Bundled FFmpeg
info "Staging FFmpeg ${FFMPEG_BUILD} static arm64 binaries (ffmpeg and ffprobe)"
FFMPEG_STAGE="$BUILD_DIR/ffmpeg-stage"
rm -rf "$FFMPEG_STAGE"
mkdir -p "$FFMPEG_STAGE"
unzip -q -o "$FFMPEG_ARCHIVE" -d "$FFMPEG_STAGE"
unzip -q -o "$FFPROBE_ARCHIVE" -d "$FFMPEG_STAGE"
[[ -x "$FFMPEG_STAGE/ffmpeg" && -x "$FFMPEG_STAGE/ffprobe" ]] \
    || die "FFmpeg archives did not contain ffmpeg and ffprobe binaries"
install -m 0755 "$FFMPEG_STAGE/ffmpeg" "$RES/bin/ffmpeg"
install -m 0755 "$FFMPEG_STAGE/ffprobe" "$RES/bin/ffprobe"

for binary in ffmpeg ffprobe; do
    file "$RES/bin/$binary" | grep -q 'arm64' \
        || die "bundled $binary is not an arm64 executable"
done

# Capture output before grepping: with `set -o pipefail`, `ffmpeg | grep -q`
# can report failure when grep closes the pipe early and ffmpeg gets SIGPIPE.
FFMPEG_ENCODERS="$("$RES/bin/ffmpeg" -hide_banner -encoders 2>/dev/null)"
grep -q 'libx264' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the libx264 encoder"
grep -q 'libmp3lame' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the libmp3lame encoder"
grep -Eq ' A[^ ]* +aac ' <<<"$FFMPEG_ENCODERS" \
    || die "bundled ffmpeg is missing the AAC encoder"
FFPROBE_VERSION="$("$RES/bin/ffprobe" -version 2>/dev/null)"
[[ "$FFPROBE_VERSION" == ffprobe\ version* ]] \
    || die "bundled ffprobe did not start"

# ============================================================== 4. Prune runtime
info "Pruning build tools, unused TkDND architectures and caches"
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

# tkinterdnd2 ships TkDND binaries for every OS/architecture.  This app is
# macOS arm64 with Tcl/Tk 9, so keep only the matching directory.
for dnd_dir in "$SITE"/tkinterdnd2/tkdnd/*; do
    [[ -d "$dnd_dir" ]] || continue
    case "$(basename -- "$dnd_dir")" in
        osx-arm64-tcl9) ;;
        *) rm -rf "$dnd_dir" ;;
    esac
done
rm -rf "$SITE"/tkinterdnd2/__pyinstaller

find "$SITE" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$PY_LIB" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true

# ============================================================ 5. Bundle metadata
info "Writing Info.plist, icon, launcher and license notices"
install -m 0755 "$ROOT_DIR/packaging/macos/StereoFit" "$APP/Contents/MacOS/StereoFit"

render_template "$ROOT_DIR/packaging/macos/Info.plist.in" "$APP/Contents/Info.plist"
chmod 0644 "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null \
    || die "Info.plist validation failed"

ICONSET="$BUILD_DIR/StereoFit.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
    double=$((size * 2))
    sips -z "$size" "$size" "$ROOT_DIR/stereofit/assets/icon.png" \
        --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    sips -z "$double" "$double" "$ROOT_DIR/stereofit/assets/icon.png" \
        --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$RES/StereoFit.icns" \
    || die "could not create StereoFit.icns"
rm -rf "$ICONSET"

DOC_DIR="$RES/doc/stereofit"
install -m 0644 "$ROOT_DIR/LICENSE" "$DOC_DIR/LICENSE"
install -m 0644 "$PY_LIB/LICENSE.txt" "$DOC_DIR/python-LICENSE.txt"
install -m 0644 "$ROOT_DIR/packaging/macos/ffmpeg-GPLv3.txt" "$DOC_DIR/ffmpeg-GPLv3.txt"
{
    printf 'FFmpeg %s\n\n' "$FFMPEG_BUILD"
    printf 'Static macOS arm64 GPL build from Martin Riedl:\n%s\n\n' "$FFMPEG_URL"
    "$RES/bin/ffmpeg" -version
} >"$DOC_DIR/ffmpeg-readme.txt"
render_template "$ROOT_DIR/packaging/macos/NOTICE.txt.in" "$DOC_DIR/NOTICE.txt"
chmod 0644 "$DOC_DIR/NOTICE.txt" "$DOC_DIR/ffmpeg-readme.txt"

# ============================================================== 6. Code signing
info "Signing app bundle (identity: ${SIGN_IDENTITY})"
xattr -cr "$APP"
codesign --force --deep --sign "$SIGN_IDENTITY" "$APP" \
    || die "codesign failed for identity: $SIGN_IDENTITY"
codesign --verify --deep --strict --verbose=2 "$APP" \
    || die "code signature verification failed"

# ============================================================== 7. Sanity checks
info "Checking bundled imports, FFmpeg, blacklist and metadata"
# PYTHONDONTWRITEBYTECODE keeps the sanity check from adding __pycache__ files
# to the already-signed bundle, which would invalidate its code signature.
(cd "$BUILD_DIR" && env -u PYTHONHOME -u PYTHONPATH PYTHONNOUSERSITE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="$RES/bin:$PATH" \
    TCL_LIBRARY="$PY_ROOT/lib/tcl9.0" \
    TK_LIBRARY="$PY_ROOT/lib/tk9.0" \
    "$PY" -c '
import sys
import tkinter
import PIL
import customtkinter
import tkinterdnd2
import stereofit
from stereofit.compatibility import CompatibilityRules
from stereofit.ffmpeg_backend import FFmpegTools

rules = CompatibilityRules.load()
assert rules.video_formats[0] == "mp4"
assert rules.audio_formats[0] == "mp3"
assert stereofit.__file__.startswith(sys.prefix), stereofit.__file__
tools = FFmpegTools.discover()
assert tools.available, tools.error
print("Python", sys.version.split()[0], "| Tcl/Tk", tkinter.TclVersion, "| CustomTkinter", customtkinter.__version__, "| Pillow", PIL.__version__, "|", tools.label)
')

if [[ ! -f "$SITE/stereofit/data/blacklist.json" ]]; then
    die "blacklist.json is missing from the staged app bundle"
fi
if [[ ! -f "$RES/StereoFit.icns" ]]; then
    die "StereoFit.icns is missing from the staged app bundle"
fi

VERSION_CHECK="$("$APP/Contents/MacOS/StereoFit" --version 2>/dev/null || true)"
if [[ "$VERSION_CHECK" != "StereoFit ${VERSION}" ]]; then
    die "app bundle verification failed (got: ${VERSION_CHECK:-no output})"
fi
codesign --verify --deep --strict "$APP" \
    || die "app bundle signature was invalidated during verification"

# ================================================================ 8. Build DMG
info "Building drag-to-install DMG (StereoFit.app + Applications link)"
DMG_STAGE="$BUILD_DIR/dmg-stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
ditto "$APP" "$DMG_STAGE/StereoFit.app"
ln -s /Applications "$DMG_STAGE/Applications"

rm -f "$OUTPUT"
if ! hdiutil create \
    -volname "StereoFit ${VERSION}" \
    -srcfolder "$DMG_STAGE" \
    -ov \
    -format UDZO \
    "$OUTPUT" >/dev/null 2>"$HDIUTIL_LOG"; then
    cat "$HDIUTIL_LOG" >&2
    die "hdiutil could not create the DMG"
fi
if ! hdiutil verify "$OUTPUT" >/dev/null 2>"$HDIUTIL_LOG"; then
    cat "$HDIUTIL_LOG" >&2
    die "hdiutil could not verify the DMG"
fi

# ============================================================== 9. Verification
info "Verifying the mounted DMG and app launch path"
MOUNT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/stereofit-dmg.XXXXXX")"
if ! hdiutil attach -nobrowse -readonly -mountpoint "$MOUNT_DIR" "$OUTPUT" >/dev/null 2>"$HDIUTIL_LOG"; then
    cat "$HDIUTIL_LOG" >&2
    die "could not mount the built DMG"
fi

[[ -d "$MOUNT_DIR/StereoFit.app" ]] \
    || die "StereoFit.app is missing from the DMG"
[[ -L "$MOUNT_DIR/Applications" ]] \
    || die "Applications drop link is missing from the DMG"
[[ "$(readlink "$MOUNT_DIR/Applications")" == "/Applications" ]] \
    || die "Applications link in the DMG does not point to /Applications"

MOUNTED_VERSION_CHECK="$("$MOUNT_DIR/StereoFit.app/Contents/MacOS/StereoFit" --version 2>/dev/null || true)"
if [[ "$MOUNTED_VERSION_CHECK" != "StereoFit ${VERSION}" ]]; then
    die "DMG app verification failed (got: ${MOUNTED_VERSION_CHECK:-no output})"
fi

if ! hdiutil detach "$MOUNT_DIR" >/dev/null 2>"$HDIUTIL_LOG"; then
    cat "$HDIUTIL_LOG" >&2
    die "could not detach the built DMG"
fi
rmdir "$MOUNT_DIR"
MOUNT_DIR=""

SIZE="$(du -h "$OUTPUT" | cut -f1)"
cat <<EOF

macOS app and DMG built successfully:
  $OUTPUT  ($SIZE)

Open the DMG, then drag StereoFit into the Applications folder:
  open "$OUTPUT"

The DMG bundles StereoFit ${VERSION}, Python ${PYTHON_VERSION} with Tcl/Tk 9,
CustomTkinter, tkinterdnd2, Pillow, FFmpeg ${FFMPEG_BUILD}/ffprobe and all
required runtime dependencies. The app is signed with: ${SIGN_IDENTITY}
Ad-hoc signed apps may need right-click -> Open the first time, or:
  xattr -dr com.apple.quarantine /Applications/StereoFit.app
EOF
