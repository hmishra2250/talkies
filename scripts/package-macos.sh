#!/usr/bin/env bash
# Build dist/Talkies-<build>-arm64.dmg: one self-contained Talkies.app, with its own Python,
# the Talkies window and the meeting audio helper inside, for a Mac with nothing else installed.
# Without a Developer ID to sign with, it is signed ad hoc and named ...-arm64-adhoc.dmg.
# <build> is the version and the commit built (scripts/build-id.sh: 0.1.0+412.g1a2b3c4d5); the
# app's Info.plist carries it as TalkiesBuild, and the commit count as CFBundleVersion.
#
#   scripts/package-macos.sh                        ad hoc signed (for a teammate; see docs)
#   scripts/package-macos.sh --sign "Developer ID Application: Name (TEAMID)" \
#                            --notarize talkies-notary
#   scripts/package-macos.sh --ffmpeg /path/to/static/ffmpeg
#
# Nothing is downloaded unless --online: the Python is uv's managed CPython 3.12
# (python-build-standalone, which is relocatable) and the packages come from uv's cache, pinned by
# uv.lock. The pinned native Nano runtime is copied from a verified local install or fetched
# with --online into the build folder. Wheels target the oldest supported macOS
# (--min-macos, default 14.2).
# --notarize uses a notarytool keychain profile the owner stored with
# `xcrun notarytool store-credentials`.
# The speech model is not bundled: on first run the window downloads the default, Parakeet v3
# (1.3 GB, speech_model.wanted), with its progress.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

SIGN_ID="-"
NOTARY_PROFILE=""
FFMPEG=""
PYTHON_HOME=""
# Meetings' system audio tap needs macOS 14.2; the window needs 14.0.
MIN_MACOS="14.2"
OFFLINE=(--offline)
NATIVE_ONLINE=false
KEYCHAIN=""

usage() {
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
  printf '\nOptions:\n'
  printf '  --sign IDENTITY      codesign identity (default "-": ad hoc)\n'
  printf '  --notarize PROFILE   notarize and staple with this notarytool keychain profile\n'
  printf '  --keychain PATH      the keychain holding both, when it is not the login keychain\n'
  printf '  --ffmpeg PATH        bundle this self-contained (static) ffmpeg\n'
  printf '  --python DIR         the relocatable CPython 3.12 to embed\n'
  printf '  --min-macos VERSION  oldest macOS to support (default 14.2): picks the wheels\n'
  printf '  --online             let uv download wheels and the pinned native runtime when missing\n'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sign) SIGN_ID="${2:?--sign needs an identity}"; shift 2 ;;
    --notarize) NOTARY_PROFILE="${2:?--notarize needs a keychain profile}"; shift 2 ;;
    --keychain) KEYCHAIN="${2:?--keychain needs a path}"; shift 2 ;;
    --ffmpeg) FFMPEG="${2:?--ffmpeg needs a path}"; shift 2 ;;
    --python) PYTHON_HOME="${2:?--python needs a directory}"; shift 2 ;;
    --min-macos) MIN_MACOS="${2:?--min-macos needs a version}"; shift 2 ;;
    --online) OFFLINE=(); NATIVE_ONLINE=true; shift ;;
    -h | --help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done

die() { printf 'package-macos: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }

# shellcheck source=scripts/trim-site-packages.sh
source "$REPO_ROOT/scripts/trim-site-packages.sh"

[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || die "build on an Apple Silicon Mac"
if [[ -n "$NOTARY_PROFILE" && "$SIGN_ID" == "-" ]]; then
  die "--notarize needs --sign \"Developer ID Application: …\": Apple notarizes no ad hoc code"
fi
for tool in uv codesign hdiutil xcrun ditto; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required"
done
xcode-select -p >/dev/null 2>&1 || die "the Xcode Command Line Tools are required (xcode-select --install)"

# The Python to embed: uv's managed CPython 3.12, the one `uv tool install` uses for Talkies.
# --system: never the checkout's .venv, which uv finds first otherwise (its python is a link to
# the managed one, and the bundle would carry the link instead of the interpreter).
if [[ -z "$PYTHON_HOME" ]]; then
  found="$(uv python find --offline --managed-python --system --no-project 3.12 2>/dev/null || true)"
  [[ -n "$found" ]] || die "no uv-managed CPython 3.12 here; pass --python DIR (downloads are off)"
  PYTHON_HOME="$(cd "$(dirname "$found")/.." && pwd -P)"
fi
PY_VERSION="$("$PYTHON_HOME/bin/python3" -I -B -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
[[ "$PY_VERSION" == 3.12 ]] || die "$PYTHON_HOME is Python $PY_VERSION; Talkies' wheels pin 3.12"

VERSION="$("$PYTHON_HOME/bin/python3" -I -B -c '
import tomllib
print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
BUILD="$REPO_ROOT/build/package-macos"
DIST="$REPO_ROOT/dist"
STAGE="$BUILD/dmg"
APP="$STAGE/Talkies.app"
BUILD_ID="$("$REPO_ROOT/scripts/build-id.sh")"
BUILD_NUMBER="$("$REPO_ROOT/scripts/build-id.sh" --number)"
# An ad hoc build says so in its name, and Talkies never updates itself to one (updater.ASSETS).
DMG="$DIST/Talkies-$BUILD_ID-arm64$([[ "$SIGN_ID" != - ]] || echo -adhoc).dmg"
PYREL="Contents/Resources/python"
PYBIN="$PYREL/bin/python$PY_VERSION"

rm -rf "$BUILD"
mkdir -p "$BUILD" "$STAGE" "$DIST"

step "Talkies $VERSION: wheel and locked requirements (offline)"
uv build --wheel ${OFFLINE[@]+"${OFFLINE[@]}"} --quiet --out-dir "$BUILD/wheel"
uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements.txt \
  --quiet -o "$BUILD/requirements.txt"

step "Python $PY_VERSION from $PYTHON_HOME"
"$PYTHON_HOME/bin/python3" -I -B scripts/stage-python.py "$PYTHON_HOME" "$BUILD/python"
PY="$BUILD/python/bin/python$PY_VERSION"

step "Packages for macOS $MIN_MACOS and later, from uv's cache"
# --no-deps: uv.lock already names every package for this platform. --python-platform with
# MACOSX_DEPLOYMENT_TARGET picks the wheels built for the oldest supported macOS, not for this
# Mac (MLX publishes a separate build per macOS release). --link-mode=copy: the bundle must own
# its files rather than share them with the cache.
if ! MACOSX_DEPLOYMENT_TARGET="$MIN_MACOS" uv pip install ${OFFLINE[@]+"${OFFLINE[@]}"} --python "$PY" \
  --python-platform aarch64-apple-darwin --break-system-packages --no-deps --link-mode=copy \
  --quiet -r "$BUILD/requirements.txt" "$BUILD/wheel"/talkies_local-*.whl; then
  die "a wheel for macOS $MIN_MACOS is not in uv's cache (named above). Rerun with --online to
  let uv fetch it, or with --min-macos set to this Mac's version to package what is cached."
fi

step "Trimming what Talkies never runs"
site="$BUILD/python/lib/python$PY_VERSION"
rm -rf "$BUILD/python/include" "$BUILD/python/share" \
  "$BUILD/python/lib"/{tcl,tk,itcl,thread,libtcl,libtk}* "$BUILD/python/lib/pkgconfig" \
  "$site"/{idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$site"/lib-dynload/_tkinter* \
  "$site"/site-packages/pip "$site"/site-packages/pip-*.dist-info
find "$BUILD/python/bin" -mindepth 1 ! -name "python*" -delete
find "$BUILD/python/bin" -name "*-config" -delete
# The python executable has the interpreter linked in, and nothing loads the shared copy.
rm -f "$BUILD/python/lib/libpython$PY_VERSION.dylib" "$site/config-$PY_VERSION-darwin"/libpython*
rm -rf "$site/pydoc_data"
trim_site_packages "$site/site-packages"
MACOSX_DEPLOYMENT_TARGET="$MIN_MACOS" stub_gpl_encoders "$site/site-packages"
forget_build_machine "$BUILD/python" "/Applications/Talkies.app/$PYREL"
"$PY" -I -B scripts/licences.py "$site/site-packages" "$BUILD/THIRD-PARTY-LICENCES.txt"
# Which build this is (talkies.build(), `talkies --version`).
printf '%s\n' "$BUILD_ID" > "$site/site-packages/talkies/BUILD"

step "Talkies.app (relocatable launcher)"
"$PY" -I -B -c '
import sys
from pathlib import Path
from talkies.macos_bundle import assemble_bundled_app
assemble_bundled_app(
    Path(sys.argv[1]), sys.argv[2], version=sys.argv[3], min_macos=sys.argv[4],
    build=sys.argv[5], build_number=sys.argv[6],
)
' "$APP" "$PYBIN" "$VERSION" "$MIN_MACOS" "$BUILD_ID" "$BUILD_NUMBER"
# Read an existing runtime only. Build downloads and their ledger stay in BUILD below.
NATIVE_SOURCE="$("$PY" -I -B -c 'from talkies.nano_native import runtime_dir; print(runtime_dir())')"
mv "$BUILD/python" "$APP/$PYREL"
mv "$BUILD/THIRD-PARTY-LICENCES.txt" "$APP/Contents/Resources/"
PY="$APP/$PYBIN"

step "Pinned native Nano runtime and licences"
XDG_CONFIG_HOME="$BUILD/native-config" XDG_STATE_HOME="$BUILD/native-state" \
  XDG_DATA_HOME="$BUILD/native-data" XDG_CACHE_HOME="$BUILD/native-cache" \
  "$PY" -I -B - "$APP" "$NATIVE_SOURCE" "$BUILD/native-runtime" "$NATIVE_ONLINE" <<'PYTHON'
import sys
from pathlib import Path
from talkies.nano_native import stage_bundle_runtime
stage_bundle_runtime(Path(sys.argv[1]), source=Path(sys.argv[2]), cache=Path(sys.argv[3]),
                     offline=sys.argv[4] != "true")
PYTHON
"$PY" -I -B scripts/licences.py --add "$APP/Contents/Resources/THIRD-PARTY-LICENCES.txt" \
  "Native Nano runtime" "$APP"/Contents/Resources/transcribe-cpp-*/licenses

step "Talkies' own programs (src/talkies/native), in Contents/Helpers"
# Signed with the app, so Talkies never runs a copy in the data folder that the user's other
# processes could replace (macos_notify.app_path).
"$PY" -I -B scripts/build-mac-helpers.py "$APP/Contents/Helpers" "$MIN_MACOS"

step "ffmpeg"
if [[ -n "$FFMPEG" ]]; then
  [[ -x "$FFMPEG" ]] || die "$FFMPEG is not an executable"
  FFMPEG="$(cd "$(dirname "$FFMPEG")" && pwd -P)/$(basename "$FFMPEG")"
  FFMPEG="$(readlink -f "$FFMPEG")"
  # Only a self-contained build can travel: a Homebrew ffmpeg loads a dozen dylibs from
  # /opt/homebrew that the teammate's Mac does not have.
  foreign="$(otool -L "$FFMPEG" | tail -n +2 | awk '{print $1}' | grep -Ev '^(/usr/lib/|/System/)' || true)"
  [[ -z "$foreign" ]] || die "$FFMPEG is not self-contained; it loads:
$foreign"
  config="$("$FFMPEG" -hide_banner -version 2>&1 || true)"
  if grep -q -- '--enable-nonfree' <<<"$config"; then
    die "$FFMPEG was built with --enable-nonfree and cannot be redistributed"
  fi
  if grep -q -- '--enable-gpl' <<<"$config"; then
    printf 'Note: this ffmpeg is GPL. Shipping it means offering its source with the app.\n'
  else
    printf 'Note: this ffmpeg is LGPL. Ship its licence and say where its source is.\n'
  fi
  cp "$FFMPEG" "$APP/Contents/Helpers/ffmpeg"
  chmod 755 "$APP/Contents/Helpers/ffmpeg"
else
  # None needed: Talkies records with its own helper, talkies-mic (talkies/mic.py). One found on
  # PATH at run time records only when it is chosen in Settings.
  printf 'No ffmpeg bundled: Talkies records with talkies-mic (pass --ffmpeg to bundle one).\n'
fi

step "Bytecode, compiled once (the signed bundle is never written to)"
# Compiled files name their source: where the app will be, not the folder it was built in.
"$PY" -I -W ignore -m compileall -q -f -j 0 --invalidation-mode unchecked-hash \
  -s "$STAGE" -p /Applications "$APP/$PYREL/lib" >/dev/null ||
  printf 'compileall skipped some files (they are compiled when imported instead)\n'
if leaks="$(names_build_machine "$APP" "$BUILD" "$PYTHON_HOME")"; then
  die "these files name the folder they were built in: $leaks"
fi

step "Every module Talkies runs still imports from the trimmed bundle"
mkdir -p "$BUILD/home"
HOME="$BUILD/home" "$PY" -I -B - <<'PYTHON' || die "the trimmed bundle is missing a module (above)"
import importlib, pkgutil
import talkies
for name in ("ctranslate2", "faster_whisper", "parakeet_mlx", "mlx.core", "sherpa_onnx",
             "onnxruntime", "av", "huggingface_hub", "hf_xet", "tokenizers", "numpy"):
    importlib.import_module(name)
for module in pkgutil.iter_modules(talkies.__path__):
    if module.name != "__main__":
        importlib.import_module(f"talkies.{module.name}")
PYTHON

step "The oldest macOS every binary runs on"
binaries_min="$("$PY" -I -B - "$APP" <<'PYTHON'
import struct, subprocess, sys
from pathlib import Path

MAGIC = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}
highest = (0, 0)
for path in Path(sys.argv[1]).rglob("*"):
    if path.is_symlink() or not path.is_file():
        continue
    with path.open("rb") as handle:
        if handle.read(4) not in MAGIC:
            continue
    out = subprocess.run(["vtool", "-arch", "arm64", "-show-build", str(path)],
                         capture_output=True, text=True).stdout.split()
    for word, value in zip(out, out[1:]):
        if word == "minos":
            version = tuple(int(part) for part in value.split(".")[:2])
            highest = max(highest, version)
print("%d.%d" % highest)
PYTHON
)"
printf 'Binaries need macOS %s or later (Info.plist says %s)\n' "$binaries_min" "$MIN_MACOS"
if "$PY" -I -c 'import sys; a, b = (tuple(map(int, v.split("."))) for v in sys.argv[1:]); sys.exit(a > b)' \
  "$binaries_min" "$MIN_MACOS"; then
  :
else
  printf 'WARNING: raising the minimum macOS to %s for the binaries above\n' "$binaries_min"
  /usr/libexec/PlistBuddy -c "Set :LSMinimumSystemVersion $binaries_min" "$APP/Contents/Info.plist"
  MIN_MACOS="$binaries_min"
fi

step "Local symbols out of the Python's binaries (about 47 MB; the code is unchanged)"
# Before signing: stripping invalidates a binary's signature, and every one is signed below.
find "$APP/$PYREL" -type f \( -name "*.so" -o -name "*.dylib" -o -path "*/bin/python*" \) \
  -print0 | xargs -0 -n 64 -P 8 strip -x 2>&1 |
  grep -v 'changes being made to the file will invalidate the code signature' || true

step "Signing from the inside out ($([[ "$SIGN_ID" == - ]] && echo "ad hoc" || echo "$SIGN_ID"))"
ENTITLEMENTS="$BUILD/Talkies.entitlements"
# Library validation lets a process load only code signed by its own team. An ad hoc signature
# has no team, so an ad hoc build can't load even the dylibs this script signs: it keeps
# disable-library-validation. A Developer ID build re-signs every dylib and extension module
# below with its own identity, so it loads them with validation on, and drops the entitlement:
# a library planted where Talkies looks for one is then refused (docs/distribution.md).
if [[ "$SIGN_ID" == - ]]; then
  LIBRARY_VALIDATION='  <!-- ad hoc: no team ID for library validation to match (see above) -->
  <key>com.apple.security.cs.disable-library-validation</key><true/>'
else
  LIBRARY_VALIDATION=''
fi
cat >"$ENTITLEMENTS" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <!-- ctypes and PyObjC build libffi closures at run time -->
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
$LIBRARY_VALIDATION
  <!-- the hardened runtime blocks the microphone without it -->
  <key>com.apple.security.device.audio-input</key><true/>
  <!-- osascript: mute the output while dictating -->
  <key>com.apple.security.automation.apple-events</key><true/>
  <!-- talkies-calendar: meeting names from Calendar, when the user turns them on -->
  <key>com.apple.security.personal-information.calendars</key><true/>
</dict>
</plist>
PLIST
if [[ "$SIGN_ID" == - ]]; then
  SIGN=(codesign --force --sign - --timestamp=none --options runtime)
else
  SIGN=(codesign --force --sign "$SIGN_ID" --timestamp --options runtime)
  [[ -z "$KEYCHAIN" ]] || SIGN+=(--keychain "$KEYCHAIN")
fi
# Every Mach-O file outside the nested window app: executables get the entitlements, libraries
# (and Python extension modules) only the signature.
"$PY" -I -B - "$APP" "$BUILD/executables" "$BUILD/libraries" <<'PYTHON'
import os, sys
from pathlib import Path

app, executables, libraries = Path(sys.argv[1]), [], []
for path in sorted(app.rglob("*")):
    if path.is_symlink() or not path.is_file():
        continue
    if "Talkies Window.app" in path.parts or "Talkies Notifications.app" in path.parts:
        continue  # nested apps, each signed as a whole below
    if path.parent == app / "Contents/MacOS":
        continue  # the launcher is the bundle's main executable, signed with the bundle
    with path.open("rb") as handle:
        header = handle.read(16)
    if header[:4] == b"\xcf\xfa\xed\xfe":
        is_executable = int.from_bytes(header[12:16], "little") == 2  # MH_EXECUTE
    elif header[:4] == b"\xca\xfe\xba\xbe":
        is_executable = os.access(path, os.X_OK) and path.suffix not in {".so", ".dylib"}
    else:
        continue
    (executables if is_executable else libraries).append(str(path))
Path(sys.argv[2]).write_text("\0".join(executables))
Path(sys.argv[3]).write_text("\0".join(libraries))
print(f"{len(executables)} executables, {len(libraries)} libraries")
PYTHON
xargs -0 -n 64 -P 8 "${SIGN[@]}" <"$BUILD/libraries" 2>&1 | grep -v ': replacing existing signature$' || true
xargs -0 -n 1 "${SIGN[@]}" --entitlements "$ENTITLEMENTS" <"$BUILD/executables" 2>&1 |
  grep -v ': replacing existing signature$' || true
"${SIGN[@]}" --identifier dev.talkies.window "$APP/Contents/Helpers/Talkies Window.app"
"${SIGN[@]}" --identifier dev.talkies.notifications "$APP/Contents/Helpers/Talkies Notifications.app"
# Re-signing changes dylib bytes. Protect their new hashes with the outer app's signature.
"$PY" -I -B - "$APP" <<'PYTHON'
import sys
from pathlib import Path
from talkies.nano_native import seal_bundle_runtime
seal_bundle_runtime(Path(sys.argv[1]))
PYTHON
"${SIGN[@]}" --identifier dev.talkies.app --entitlements "$ENTITLEMENTS" "$APP"

step "Verifying the signature"
codesign --verify --strict --deep --verbose=2 "$APP"
# Use the signed interpreter so hardened-runtime library validation is exercised too.
"$PY" -I -B - <<'PYTHON'
import ctypes
from talkies.nano_native import library_path, runtime_installed
assert runtime_installed(), "Signed native Nano runtime failed integrity verification"
library = ctypes.CDLL(str(library_path()))
library.transcribe_version.argtypes = []
library.transcribe_version.restype = ctypes.c_char_p
assert library.transcribe_version() == b"0.6.0", "Wrong native Nano ABI"
PYTHON
"$PY" -I -B scripts/build-mac-helpers.py --check "$APP" # before Apple's notary is waited for
spctl -a -vv -t exec "$APP" 2>&1 || printf '(Gatekeeper rejects ad hoc signatures; expected unless notarized)\n'

NOTARIZE=(xcrun notarytool submit --keychain-profile "$NOTARY_PROFILE" --wait --timeout 45m)
[[ -z "$KEYCHAIN" ]] || NOTARIZE+=(--keychain "$KEYCHAIN")
if [[ -n "$NOTARY_PROFILE" ]]; then
  step "Notarizing Talkies.app"
  ditto -c -k --keepParent "$APP" "$BUILD/Talkies.zip"
  "${NOTARIZE[@]}" "$BUILD/Talkies.zip"
  xcrun stapler staple "$APP"
fi

step "Disk image"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
# LZMA (ULMO, macOS 10.15 and later): 40% smaller than zlib level 9 (UDZO) for this app, at about
# a second and a half more when Talkies.app is copied out of it (measured: 97 against 161 MB).
hdiutil create -quiet -volname "Talkies $VERSION" -srcfolder "$STAGE" -fs HFS+ \
  -format ULMO -ov "$DMG"
if [[ "$SIGN_ID" != - ]]; then
  codesign --force --sign "$SIGN_ID" --timestamp ${KEYCHAIN:+--keychain "$KEYCHAIN"} "$DMG"
fi
if [[ -n "$NOTARY_PROFILE" ]]; then
  step "Notarizing the disk image"
  "${NOTARIZE[@]}" "$DMG"
  xcrun stapler staple "$DMG"
  spctl -a -vv -t open --context context:primary-signature "$DMG" || true
fi

step "Done"
printf 'App:  %s (%s)\n' "$APP" "$(du -sh "$APP" | cut -f1)"
printf 'DMG:  %s (%s)\n' "$DMG" "$(du -h "$DMG" | cut -f1)"
printf 'Runs on macOS %s or later, Apple Silicon.\n' "$MIN_MACOS"
