#!/usr/bin/env bash
# Build dist/talkies_<build>_amd64.deb: Talkies for Ubuntu 24.04 (GNOME), installed with
# `sudo apt install ./talkies_<build>_amd64.deb`. Run it on an x86_64 Linux machine with uv.
# <build> is the version and the commit built (scripts/build-id.sh: 0.1.0+412.g1a2b3c4d5), so
# each build is a newer package than the one before and sets itself up again on first run.
#
# What goes in, under /opt/talkies:
#   python/       a self-contained CPython (a copy of uv's python-build-standalone, which runs
#                 from any folder) with Talkies and its locked dependencies installed in it, and
#                 talkies-package.json naming the paths below (talkies/package.py reads it)
#   bin/talkies-window
#                 the window's launcher: the system Python (python3-gi) running gnome_window.py.
#                 AppArmor's talkies-window profile attaches to it so WebKit's sandbox
#                 (bubblewrap) can create its user namespace on Ubuntu 24.04.
# and /usr/bin/talkies, the systemd user units (the daemon, and the top-bar icon, which runs
# under the system Python like the window), the app grid entry, the icon and the profile.
# Models are not bundled: the first run downloads them (talkies setup).
#
# Offline by default (uv --offline): everything comes from uv's cache and an installed
# uv-managed Python. TALKIES_PACKAGE_ONLINE=1 lets uv download what is missing.
#   TALKIES_PYTHON_VERSION  the uv-managed CPython to bundle (default: 3.12, else 3.13)
#   TALKIES_MAINTAINER      the control file's Maintainer (default: Talkies, at its GitHub address;
#                           never the name and email in git, which everybody could then read)
set -euo pipefail

cd "$(dirname "$0")/.."
REPO="$PWD"
PREFIX=/opt/talkies
COMMAND=/usr/bin/talkies
LAUNCHER="$PREFIX/bin/talkies-window"
DESKTOP_ID=dev.talkies.Window
UNIT=/usr/lib/systemd/user/talkies.service
TRAY_UNIT=/usr/lib/systemd/user/talkies-tray.service
PROFILE=/etc/apparmor.d/talkies-window

[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || {
  echo "package-linux.sh builds an amd64 .deb: run it on x86_64 Linux" >&2
  exit 1
}
for tool in uv dpkg-deb cc; do
  command -v "$tool" >/dev/null || { echo "package-linux.sh needs $tool" >&2; exit 1; }
done
OFFLINE=(--offline)
[[ "${TALKIES_PACKAGE_ONLINE:-0}" == 1 ]] && OFFLINE=()

VERSION="$(scripts/build-id.sh)"
MAINTAINER="${TALKIES_MAINTAINER:-Talkies <hmishra2250@users.noreply.github.com>}"

# -- the Python: uv's python-build-standalone, which finds its own files wherever it is copied
# (--system: never the checkout's .venv, which uv would otherwise find first)
find_python() {
  uv python find --managed-python --system --no-project "$1" "${OFFLINE[@]}" 2>/dev/null
}
if [[ -n "${TALKIES_PYTHON_VERSION:-}" ]]; then
  SOURCE_PYTHON="$(find_python "$TALKIES_PYTHON_VERSION")" || {
    echo "No uv-managed CPython $TALKIES_PYTHON_VERSION: uv python install $TALKIES_PYTHON_VERSION" >&2
    exit 1
  }
else
  SOURCE_PYTHON="$(find_python 3.12 || find_python 3.13)" || {
    echo "No uv-managed CPython 3.12 or 3.13: uv python install 3.12 (about 30 MB)" >&2
    exit 1
  }
fi
SOURCE_PREFIX="$(cd "$(dirname "$SOURCE_PYTHON")/.." && pwd -P)"
PY_VERSION="$("$SOURCE_PYTHON" -I -B -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
printf 'Bundling CPython %s from %s\n' "$("$SOURCE_PYTHON" -I -V | cut -d' ' -f2)" "$SOURCE_PREFIX"

BUILD="$REPO/build/deb"
ROOT="$BUILD/root"
OUT="$REPO/dist/talkies_${VERSION}_amd64.deb"
rm -rf "$BUILD"
mkdir -p "$ROOT/DEBIAN" "$ROOT$PREFIX/bin" "$REPO/dist"
umask 022

STAGED="$ROOT$PREFIX/python"
"$SOURCE_PYTHON" -I -B scripts/stage-python.py "$SOURCE_PREFIX" "$STAGED"
PY="$STAGED/bin/python$PY_VERSION"
STDLIB="$STAGED/lib/python$PY_VERSION"
# Not needed to run Talkies: pip (nothing installs into a package's files), IDLE, headers.
rm -rf "$STAGED/bin/"{pip,pip3,"pip$PY_VERSION",idle3,"idle$PY_VERSION",pydoc3,"pydoc$PY_VERSION"} \
  "$STAGED/bin/"python*-config "$STDLIB/site-packages/"pip "$STDLIB/site-packages/"pip-*.dist-info \
  "$STDLIB/ensurepip" "$STDLIB/idlelib" "$STAGED/include" "$STAGED/share"

# -- Talkies and its locked dependencies, into that Python
echo "Installing Talkies and its locked dependencies…"
uv build --wheel "${OFFLINE[@]}" --out-dir "$BUILD/wheel" --quiet
uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements-txt \
  --output-file "$BUILD/requirements.txt" --quiet
PIP=(uv pip install "${OFFLINE[@]}" --python "$PY" --break-system-packages --link-mode copy --quiet)
if ! "${PIP[@]}" -r "$BUILD/requirements.txt" "$BUILD"/wheel/talkies_local-*.whl; then
  [[ ${#OFFLINE[@]} -gt 0 ]] || exit 1
  # Offline, uv's cache may hold other versions than uv.lock's: take the newest it has that
  # pyproject.toml allows, and say which (TALKIES_PACKAGE_ONLINE=1 fetches the locked ones).
  echo "uv.lock's versions aren't all in uv's cache: resolving from the cache instead" >&2
  "${PIP[@]}" "$BUILD"/wheel/talkies_local-*.whl
fi
uv pip freeze --python "$PY" | grep -v '^talkies-local' > "$BUILD/installed.txt"
if ! diff -q <(grep -v '^ *#' "$BUILD/requirements.txt" | sed 's/ *;.*//' | sort) \
  <(sort "$BUILD/installed.txt") >/dev/null; then
  # Only what was bundled and isn't uv.lock's: a locked line alone is for another platform or
  # Python (numpy has one per Python), or a command-line package trimmed below.
  differ=$(diff <(grep -v '^ *#' "$BUILD/requirements.txt" | sed 's/ *;.*//' | sort) \
    <(sort "$BUILD/installed.txt") | grep '^>' || true)
  if [[ -n "$differ" ]]; then
    echo "Bundled versions that aren't uv.lock's:"
    echo "$differ"
  fi
fi
SITE="$STDLIB/site-packages"
[[ -f "$SITE/talkies/gnome_window.py" ]] || { echo "talkies did not install" >&2; exit 1; }
# Which build this is (talkies.build(), `talkies --version`).
printf '%s\n' "$VERSION" > "$SITE/talkies/BUILD"

# -- what Talkies never runs
# shellcheck source=scripts/trim-site-packages.sh
source "$REPO/scripts/trim-site-packages.sh"
trim_site_packages "$SITE"
stub_gpl_encoders "$SITE"
forget_build_machine "$STAGED" "$PREFIX/python"
# The python executable has the interpreter linked in; nothing loads the shared copy (32 MB).
# The dependencies' own commands go too: Talkies runs as /usr/bin/talkies.
rm -f "$STAGED/lib/libpython$PY_VERSION.so"* "$STAGED/lib/libpython3.so" \
  "$STDLIB/config-$PY_VERSION"-*/libpython*
find "$STAGED/bin" -mindepth 1 ! -name "python*" -delete
rm -rf "$STDLIB/pydoc_data" "$STAGED/lib/pkgconfig"
# Symbols only a debugger reads (about 50 MB). Dynamic symbols stay, so every library links
# and loads as before; the check below imports them all. A file strip warns about is left as
# it was: GNU strip breaks ELF files patchelf has rearranged, such as the python executable
# ("allocated section not in segment"), which is why that is never stripped.
if command -v strip >/dev/null; then
  find "$STAGED/lib" -type f \( -name "*.so" -o -name "*.so.*" \) -print0 |
    while IFS= read -r -d '' lib; do
      if [[ -z "$(strip --strip-unneeded -o "$lib.stripped" "$lib" 2>&1)" ]]; then
        chmod --reference="$lib" "$lib.stripped" && mv "$lib.stripped" "$lib"
      else
        rm -f "$lib.stripped"
      fi
    done
else
  echo "No strip (binutils): bundling the libraries with their symbols" >&2
fi
uv pip freeze --python "$PY" | grep -v '^talkies-local' > "$BUILD/installed.txt"
echo "Checking that every module Talkies runs still imports…"
mkdir -p "$BUILD/home"
HOME="$BUILD/home" "$PY" -I -B - <<'EOF' || { echo "the trimmed Python is missing a module" >&2; exit 1; }
import importlib, pkgutil
import talkies
for name in ("ctranslate2", "faster_whisper", "onnx_asr", "sherpa_onnx", "onnxruntime", "av",
             "huggingface_hub", "hf_xet", "tokenizers", "numpy", "tkinter"):
    importlib.import_module(name)
for module in pkgutil.iter_modules(talkies.__path__):
    # The Mac's need PyObjC.
    if module.name not in ("__main__", "macos_copies", "macos_overlay", "macos_question", "macos_reader", "macos_recall"):
        importlib.import_module(f"talkies.{module.name}")
EOF

# All of it compiled once, Python's own library too: nobody but root can write under $PREFIX, so
# what isn't compiled here is compiled again by every command (3 of the 5 seconds
# `talkies --version` took on a busy machine). Compiled files name their source: where it will be,
# not the folder it was built in.
"$PY" -I -W ignore -m compileall -q -f -j 0 --invalidation-mode unchecked-hash \
  -s "$ROOT" -p / "$STDLIB" >/dev/null ||
  echo "Some files weren't compiled: they are compiled when imported instead" >&2

if leaks="$(names_build_machine "$ROOT" "$BUILD" "$SOURCE_PREFIX")"; then
  printf 'Files still naming the build folder:\n%s\n' "$leaks" >&2
  exit 1
fi

cat > "$STAGED/talkies-package.json" <<EOF
{
  "version": "$VERSION",
  "prefix": "$PREFIX/python",
  "command": "$COMMAND",
  "window": "$LAUNCHER",
  "unit": "$UNIT",
  "tray_unit": "$TRAY_UNIT",
  "desktop": "/usr/share/applications/$DESKTOP_ID.desktop"
}
EOF

# -- the commands
mkdir -p "$ROOT/usr/bin"
cat > "$ROOT$COMMAND" <<EOF
#!/bin/sh
# Talkies, in its own Python under $PREFIX (isolated: no PYTHONPATH, user site or current folder).
exec $PREFIX/python/bin/python$PY_VERSION -I -m talkies "\$@"
EOF
cat > "$ROOT$LAUNCHER" <<EOF
#!/bin/sh
# The Talkies window: GTK 4, libadwaita and WebKit from the system Python (python3-gi).
# AppArmor's talkies-window profile attaches to this file, and the Python it runs inherits it,
# so WebKit's sandbox can create its user namespace on Ubuntu 24.04.
exec /usr/bin/python3 -I $PREFIX/python/lib/python$PY_VERSION/site-packages/talkies/gnome_window.py "\$@"
EOF
chmod 0755 "$ROOT$COMMAND" "$ROOT$LAUNCHER"

# -- the user units, app grid entry and icon, written by Talkies' own code
mkdir -p "$ROOT$(dirname "$UNIT")" "$ROOT/usr/share/applications" \
  "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/etc/apparmor.d" \
  "$ROOT/usr/share/doc/talkies"
"$PY" -I -B - "$COMMAND" "$ROOT$UNIT" "$ROOT$TRAY_UNIT" \
  "$ROOT/usr/share/applications/$DESKTOP_ID.desktop" <<'EOF'
import sys
from pathlib import Path

from talkies.install import desktop_entry_text, service_text, tray_service_text

command, unit, tray_unit, desktop = sys.argv[1:]
Path(unit).write_text(service_text([command]), encoding="utf-8")
Path(tray_unit).write_text(tray_service_text([command]), encoding="utf-8")
Path(desktop).write_text(desktop_entry_text([command]), encoding="utf-8")
EOF
cp "$SITE/talkies/assets/icon.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/$DESKTOP_ID.svg"
cp LICENSE "$ROOT/usr/share/doc/talkies/copyright"
"$PY" -I -B scripts/licences.py "$SITE" "$ROOT/usr/share/doc/talkies/THIRD-PARTY-LICENCES.txt"

# -- AppArmor: user namespaces for the window's launcher only (as Ubuntu does for Epiphany)
cat > "$ROOT$PROFILE" <<EOF
# Lets the Talkies window's web view sandbox its pages: WebKit starts them in bubblewrap,
# which needs an unprivileged user namespace, and Ubuntu 24.04 allows those only to programs
# with a profile. Like Ubuntu's own browser profiles, this one confines nothing else.
abi <abi/4.0>,
include <tunables/global>

profile talkies-window $LAUNCHER flags=(unconfined) {
  userns,

  # Site-specific additions and overrides. See local/README for details.
  include if exists <local/talkies-window>
}
EOF
echo "$PROFILE" > "$ROOT/DEBIAN/conffiles"

# -- maintainer scripts
cat > "$ROOT/DEBIAN/postinst" <<EOF
#!/bin/sh
set -e
if [ "\$1" = configure ]; then
  # Load the window's AppArmor profile now, where AppArmor is on (it loads at boot after).
  if [ -x /usr/sbin/apparmor_parser ] && aa-enabled --quiet 2>/dev/null; then
    apparmor_parser -r -T -W $PROFILE ||
      echo "talkies: could not load $PROFILE; the window will run without WebKit's sandbox" >&2
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
  fi
fi
exit 0
EOF
cat > "$ROOT/DEBIAN/prerm" <<EOF
#!/bin/sh
set -e
# Unload the window's AppArmor profile when Talkies is removed (not on an upgrade).
if [ "\$1" = remove ] && [ -x /usr/sbin/apparmor_parser ] && aa-enabled --quiet 2>/dev/null; then
  apparmor_parser -R $PROFILE 2>/dev/null || true
fi
exit 0
EOF
cat > "$ROOT/DEBIAN/postrm" <<EOF
#!/bin/sh
set -e
case "\$1" in
  remove|purge)
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
      gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
    if command -v update-desktop-database >/dev/null 2>&1; then
      update-desktop-database -q /usr/share/applications || true
    fi
    ;;
esac
if [ "\$1" = purge ]; then
  rm -f $PROFILE /etc/apparmor.d/local/talkies-window
  rm -f /var/cache/apparmor/*/talkies-window 2>/dev/null || true
fi
exit 0
EOF
chmod 0755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm" "$ROOT/DEBIAN/postrm"

# -- control
# Apparent sizes: strip leaves holes in the files it writes, which take no disk here but do
# once dpkg unpacks them.
INSTALLED_KB="$(du -sk --apparent-size --exclude=DEBIAN "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: talkies
Version: $VERSION
Architecture: amd64
Maintainer: $MAINTAINER
Installed-Size: $INSTALLED_KB
Section: sound
Priority: optional
Depends: libc6 (>= 2.35), ca-certificates, python3 (>= 3.11), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), gir1.2-webkit-6.0, bubblewrap, ffmpeg, pulseaudio-utils, xclip, xdotool, x11-utils, x11-xserver-utils, xinput, libnotify-bin
Recommends: apparmor, gir1.2-atspi-2.0, gnome-terminal | x-terminal-emulator, wamerican | wordlist
Description: dictation, voice notes and meetings, transcribed on this computer
 Hold a key, speak, and the text is pasted at your cursor. Talkies also records
 voice notes and meetings and transcribes them with local speech models
 (Parakeet and Whisper): nothing leaves the computer.
 .
 This build is for GNOME, on Xorg or Wayland (on Wayland the hold key needs the
 input group, and GNOME asks once to allow pasting). It brings its
 own Python under /opt/talkies; the speech models (about 1.6 GB with Parakeet v3;
 up to 2.5 GB with Whisper large-v3-turbo, on an NVIDIA GPU) are downloaded the
 first time each user runs it.
EOF

# Root owns everything; nothing is writable but by root.
chmod -R u+rwX,go+rX,go-w "$ROOT"
echo "Building $OUT…"
# xz at its strongest (-9e): 5% smaller than dpkg-deb's default xz level, and about two seconds
# more to unpack on install. zstd unpacks in one second but is 12% larger (measured: 89, 94 and
# 101 MB).
dpkg-deb --root-owner-group -Zxz -z9 -Sextreme --build "$ROOT" "$OUT" >/dev/null
printf 'Built %s (%s, %s MB installed)\n' "$OUT" "$(du -h "$OUT" | cut -f1)" \
  "$((INSTALLED_KB / 1024))"
