#!/usr/bin/env bash
# Check a disk image package-macos.sh made, as someone who downloads it would find it: it opens,
# the app in it is whole and signed, and its own Python runs. Nothing is installed, and what it
# runs gets a home folder of its own, never this user's.
#
#   scripts/check-dmg.sh dist/Talkies-<build>-arm64.dmg
set -euo pipefail

die() { printf 'check-dmg: %s\n' "$*" >&2; exit 1; }
RELEASE=false
if [[ "${1:-}" == --release ]]; then
  RELEASE=true
  shift
fi
DMG="${1:?check-dmg.sh needs a disk image}"
[[ $# -eq 1 ]] || die "give exactly one disk image"
if [[ "$RELEASE" == true && "$DMG" == *-adhoc.dmg ]]; then
  die "a release requires Developer ID signing and notarization; this image is ad hoc"
fi
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
WORK="$(mktemp -d)"
VOLUME="$WORK/volume"
mkdir -p "$VOLUME" "$WORK/home"
cleanup() {
  hdiutil detach -quiet "$VOLUME" 2>/dev/null || hdiutil detach -quiet -force "$VOLUME" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$VOLUME" "$DMG"
APP="$VOLUME/Talkies.app"
[[ -d "$APP" ]] || die "no Talkies.app in it"
[[ "$(readlink "$VOLUME/Applications")" == /Applications ]] || die "no link to Applications to drag to"

codesign --verify --deep --strict "$APP" || die "the signature is broken"
if [[ "$DMG" == *-adhoc.dmg ]]; then
  echo "Signed ad hoc: macOS will warn whoever opens it"
else
  identity="$(codesign --display --verbose=2 "$APP" 2>&1)" || die "cannot read its signing identity"
  grep -q '^Authority=Developer ID Application: ' <<<"$identity" || die "no Developer ID Application signature"
  grep -Eq '^TeamIdentifier=[A-Z0-9]{10}$' <<<"$identity" || die "no Apple developer team"
  # What Gatekeeper says of a download, and the ticket that lets it say so offline.
  said="$(spctl -a -vv -t exec "$APP" 2>&1)" || die "Gatekeeper refuses it: $said"
  grep -q "source=Notarized Developer ID" <<<"$said" || die "not notarized: $said"
  xcrun stapler validate -q "$APP" || die "Talkies.app has no notarization ticket stapled"
  xcrun stapler validate -q "$DMG" || die "the disk image has no notarization ticket stapled"
fi

BUILD="$(/usr/libexec/PlistBuddy -c "Print :TalkiesBuild" "$APP/Contents/Info.plist")"
[[ "$(basename "$DMG")" == "Talkies-$BUILD-arm64"*.dmg ]] || die "its name doesn't match its build, $BUILD"
for item in "MacOS/Talkies" "Resources/THIRD-PARTY-LICENCES.txt"; do
  [[ -e "$APP/Contents/$item" ]] || die "Contents/$item is missing"
done

talkies() {
  env -i HOME="$WORK/home" PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$WORK" LANG=en_GB.UTF-8 \
    XDG_CONFIG_HOME="$WORK/home/config" XDG_DATA_HOME="$WORK/home/data" \
    XDG_STATE_HOME="$WORK/home/state" XDG_RUNTIME_DIR="$WORK/home/run" \
    "$APP/Contents/Resources/python/bin/python3.12" -I -B "$@"
}
said="$(talkies -m talkies --version)" || die "its Python doesn't run"
[[ "$said" == *"$BUILD"* ]] || die "talkies --version says $said, not $BUILD"
# One for every Swift file the app itself carries, by the list the build uses.
talkies "$HERE/build-mac-helpers.py" --check "$APP" || die "a helper is missing, unsigned or broken"
# The libraries that do the work load from the read-only, signed copy, and HTTPS has certificates.
talkies - <<'PYTHON' || die "a library doesn't load (above)"
import ssl

import av, ctranslate2, mlx.core, onnxruntime, parakeet_mlx, sherpa_onnx  # noqa: E401, F401
import talkies.daemon, talkies.macos_app  # noqa: E401, F401

assert ssl.create_default_context().get_ca_certs(), "no certificates to check HTTPS against"
PYTHON
printf 'Talkies %s: %s to download, %s MB installed. Runs, whole and signed.\n' "$BUILD" \
  "$(du -h "$DMG" | cut -f1 | tr -d ' ')" "$(du -sm "$APP" | cut -f1)"
