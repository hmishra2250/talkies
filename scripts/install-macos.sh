#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! command -v uv >/dev/null 2>&1; then
  printf 'Installing uv…\n'
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

if ! xcode-select -p >/dev/null 2>&1; then
  printf 'Talkies.app needs the Xcode Command Line Tools to build its launcher.\n' >&2
  printf 'Run `xcode-select --install`, wait for it to finish, then rerun this script.\n' >&2
  xcode-select --install >/dev/null 2>&1 || true
  exit 1
fi

# Talkies.app runs this environment's Python. A uv-managed Python only changes when Talkies is
# reinstalled, whereas Homebrew's changes with every `brew upgrade`.
printf 'Installing Talkies in an isolated environment…\n'
scripts/install-tool.sh --managed-python
TALKIES_BIN="$(uv tool dir)/talkies-local/bin/talkies"
if [[ ! -x "$TALKIES_BIN" ]]; then
  TALKIES_BIN="${HOME}/.local/bin/talkies"
fi

printf 'Preparing the local speech model (one-time download when missing)…\n'
if ! "$TALKIES_BIN" download-model auto; then
  printf "\nThe speech model couldn't be downloaded. The rest is installed all the same, and Talkies'\n" >&2
  printf 'setup, which opens with it, offers the download again.\n\n' >&2
fi

# Builds ~/Applications/Talkies.app, opens it at login (replacing the older background agent),
# and opens it now.
"$TALKIES_BIN" install
sleep 4
"$TALKIES_BIN" doctor || true

cat <<'MESSAGE'

Talkies is in your menu bar and opens when you log in.

Open Talkies to check Accessibility for pasting, Input Monitoring if needed, and
Microphone when you test it or record. Approve each request in macOS.
After reinstalling, choose Fix access in the Talkies window. If Talkies is missing
from a keyboard permission list, choose Request again. Under “Can’t find Talkies?”
choose Show in Finder to locate this copy.
If the switch is already on, turn it off and on again, then choose Check again.

Hold fn, speak, and let go to paste. Press fn+Space for hands-free and fn to finish; Esc cancels.
Control+Command+V pastes the last transcript again, Control+Command+C copies it.
Open Talkies… in the menu bar (or `talkies dashboard`) for history, corrections and settings.

MESSAGE

# Claude Code, Codex and others on this Mac can read Talkies once connected: asked for each.
"$TALKIES_BIN" mcp install || true
