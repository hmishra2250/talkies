#!/usr/bin/env bash
# Open Talkies from its disk image as someone who has just downloaded it does, and wait until it
# answers: the launcher, the menu bar app and the service behind it all started. check-dmg.sh
# looks at the same image without opening the app.
#
#   scripts/open-mac-app.sh dist/Talkies-<build>-arm64.dmg      (on a GitHub runner only)
#
# With SPEECH set to tests/data/speech it also has the app fetch Whisper small.en (490 MB) and write
# down a known sentence. Not Parakeet, which a Mac uses by itself: that needs the Mac's GPU, and
# whether MLX runs on the one a runner's virtual Mac has was never tried.
#
# It copies Talkies.app to /Applications and starts it as whoever runs this, so it refuses to run
# anywhere but on a GitHub runner, which is thrown away afterwards. A first start downloads
# nothing: with no speech model, Talkies offers one and waits.
set -euo pipefail

die() { printf 'open-mac-app: %s\n' "$*" >&2; exit 1; }
DMG="${1:?open-mac-app.sh needs a disk image}"
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] ||
  die "this installs and opens Talkies, so it only runs on a GitHub runner"
APP="${TALKIES_OPEN_APP:-/Applications/Talkies.app}"
WAIT="${TALKIES_OPEN_WAIT:-90}"
[[ ! -e "$APP" ]] || die "$APP is already there"

VOLUME="$(mktemp -d)"
trap 'hdiutil detach -quiet -force "$VOLUME" 2>/dev/null || true' EXIT
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$VOLUME" "$DMG"
ditto "$VOLUME/Talkies.app" "$APP"

TALKIES=("$APP/Contents/Resources/python/bin/python3.12" -I -B -m talkies)
talkies() { "${TALKIES[@]}" "$@"; }
answers() {
  for ((waited = 0; waited < WAIT; waited += 3)); do
    # `talkies status` only asks: it never starts a Talkies that isn't running.
    if said="$(talkies status 2>&1)"; then return 0; fi
    sleep 3
  done
  return 1
}
trouble() {
  printf '%s\n' "--- the app's logs" >&2
  tail -n 60 "$HOME"/Library/Logs/talkies/*.log >&2 || true
  die "$1"
}

open "$APP" || trouble "macOS wouldn't open it"
answers || trouble "it didn't answer within $WAIT s: $said"
printf 'It answers: %s\n' "$said"
sleep "${TALKIES_OPEN_SETTLE:-10}"
said="$(talkies status 2>&1)" || trouble "it started, then stopped: $said"
printf 'Still answering: %s\n' "$said"
if [[ -n "${SPEECH:-}" ]]; then
  python3 "$(dirname "$0")/hears.py" "$SPEECH" whisper:small.en "${TALKIES[@]}" ||
    trouble "it doesn't write down what is said"
fi
