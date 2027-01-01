#!/usr/bin/env bash
# Check a package package-linux.sh made, in a clean Ubuntu where it can be installed and removed:
# never on a machine that has Talkies. It installs with its dependencies, runs, upgrades an older
# package if given one, and leaves nothing behind but the user's own files.
#
#   docker run --rm -v "$PWD/dist:/debs:ro" -v "$PWD/scripts/check-deb.sh:/check-deb.sh:ro" \
#     ubuntu:24.04 bash /check-deb.sh /debs/talkies_<build>_amd64.deb [/debs/OLDER.deb]
#
# With tests/data/speech at /speech and scripts/hears.py at /hears.py it also fetches the speech
# model (about 670 MB) and has the package write down two known sentences. Mount the saved
# tests/fixtures/release-0.2.1/history.sqlite3 at /history.sqlite3 to check History survives too.
set -euo pipefail

NEW="${1:?check-deb.sh needs a package}"
OLD="${2:-}"
die() { printf 'check-deb: %s\n' "$*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
[[ -f /.dockerenv && "$(id -u)" == 0 ]] || die "run it as root in a throwaway container"

export DEBIAN_FRONTEND=noninteractive
useradd --create-home tester
mkdir -m 700 /tmp/run-tester && chown tester /tmp/run-tester
as_user() { runuser -u tester -- env HOME=/home/tester XDG_RUNTIME_DIR=/tmp/run-tester "$@"; }
install_deb() {
  local log
  log="$(mktemp)"
  apt-get install -y "$@" >"$log" 2>&1 || { tail -40 "$log"; die "apt could not install $*"; }
  grep -E "^Need to get|disk space will be used" "$log" || true
}
user_files() { as_user sh -c 'cd ~ && find .local .config -type f -exec sha256sum {} +' | sort; }
kept_user_files() {
  [[ "$(user_files)" == "$MINE" ]] || die "the user's recordings, settings or History changed"
}

step "A clean Ubuntu, and a user with recordings"
# The image is told to leave out documentation, which would look like a package missing files.
rm -f /etc/dpkg/dpkg.cfg.d/excludes
apt-get update -qq
as_user mkdir -p /home/tester/.local/share/talkies/recordings /home/tester/.config/talkies
as_user sh -c 'echo sound > ~/.local/share/talkies/recordings/a.wav; echo "[behavior]" > ~/.config/talkies/config.toml'
if [[ -f /history.sqlite3 ]]; then
  as_user mkdir -p /home/tester/.local/state/talkies
  as_user cp /history.sqlite3 /home/tester/.local/state/talkies/history.sqlite3
fi
MINE="$(user_files)"

if [[ -n "$OLD" ]]; then
  step "The older package"
  install_deb "$OLD"
  as_user talkies --version
  kept_user_files
fi

step "The package"
BUILD="$(dpkg-deb -f "$NEW" Version)"
install_deb "$NEW"
kept_user_files

step "Reinstalling the same build keeps the user's files"
install_deb --reinstall "$NEW"
kept_user_files
[[ "$(dpkg-query -W -f '${db:Status-Status} ${Version}' talkies)" == "installed $BUILD" ]] ||
  die "dpkg says $(dpkg-query -W -f '${db:Status-Status} ${Version}' talkies)"
[[ -z "$(dpkg -V talkies)" ]] || die "files differ from the package: $(dpkg -V talkies)"
left="$(comm -23 <(find /opt/talkies -type f | sort) <(dpkg -L talkies | sort))"
[[ -z "$left" ]] || die "files in /opt/talkies the package doesn't own: $left"
writable="$(find /opt/talkies ! -type l \( ! -user root -o -perm /022 \) | head -3)"
[[ -z "$writable" ]] || die "someone besides root can change $writable"

step "It runs, as the user"
# Compiled, all of it: the user can't write there, so a file that isn't is compiled every time.
said="$(as_user /opt/talkies/python/bin/python3 -I -v -m talkies --version 2>&1 |
  sed -n "s|^# code object from \(/.*\.py\)$|\1|p" | head -3 || true)"
[[ -z "$said" ]] || die "compiled again at each start: $said"
said="$(as_user talkies --version)"
[[ "$said" == *"$BUILD"* ]] || die "talkies --version says $said, not $BUILD"
as_user talkies uninstall --dry-run >/dev/null
as_user /opt/talkies/python/bin/python3 -I - <<'PYTHON'
import ssl
from pathlib import Path

import av, ctranslate2, faster_whisper, onnx_asr, onnxruntime, sherpa_onnx  # noqa: E401, F401
import talkies.daemon  # noqa: F401

# Ubuntu keeps its certificates in a folder, one file each, that OpenSSL reads when it needs one:
# get_ca_certs() names none of them. (On a Mac they are one file, and check-dmg.sh asks for that.)
certificates = Path(ssl.get_default_verify_paths().capath or "/nowhere")
assert any(certificates.glob("*.0")), "no certificates to check HTTPS against"
PYTHON
# The window and the top-bar icon run under the system's Python.
as_user /usr/bin/python3 -I - <<'PYTHON'
import gi

for name, version in (("Gtk", "4.0"), ("Adw", "1"), ("WebKit", "6.0")):
    gi.require_version(name, version)
from gi.repository import Adw, Gtk, WebKit  # noqa: E402, F401
PYTHON

if [[ -d /speech ]]; then
  step "It hears, with a model it fetches"
  # In a home of its own: what a download leaves behind isn't one of the files compared below.
  mkdir -m 700 /tmp/hears && chown tester /tmp/hears
  as_user env HOME=/tmp/hears python3 -I /hears.py /speech parakeet-tdt-0.6b-v3 talkies ||
    die "it doesn't write down what is said"
fi

step "Its service, menu entry and icon"
apt-get install -y -qq desktop-file-utils systemd >/dev/null 2>&1
desktop-file-validate /usr/share/applications/dev.talkies.Window.desktop
for unit in talkies.service talkies-tray.service; do
  # Only what is wrong with this unit: a container lacks others it is ordered after.
  wrong="$(as_user systemd-analyze verify --user "/usr/lib/systemd/user/$unit" 2>&1 | grep "$unit" || true)"
  [[ -z "$wrong" ]] || die "$unit: $wrong"
done
[[ -s /usr/share/icons/hicolor/scalable/apps/dev.talkies.Window.svg ]] || die "no icon"
[[ -s /usr/share/doc/talkies/THIRD-PARTY-LICENCES.txt ]] || die "no licences"

step "Removed, then purged"
apt-get remove -y -qq talkies >/dev/null
[[ ! -e /opt/talkies && ! -e /usr/bin/talkies ]] || die "remove left the program"
apt-get purge -y -qq talkies >/dev/null
left="$(find / -xdev \( -path /proc -o -path /home -o -path /debs -o -path /tmp \) -prune -o \
  -iname "*talkies*" -print | grep -v '^/check-deb.sh$' || true)"
[[ -z "$left" ]] || die "purge left $left"
kept_user_files

printf '\nTalkies %s: %s MB to download, %s MB installed. Installs%s, runs, and leaves nothing behind.\n' \
  "$BUILD" "$(($(stat -c %s "$NEW") / 1000000))" "$(($(dpkg-deb -f "$NEW" Installed-Size) / 1000))" \
  "${OLD:+ over the older package}"
