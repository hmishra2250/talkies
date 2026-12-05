#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! command -v ffmpeg >/dev/null 2>&1; then
  if ! command -v brew >/dev/null 2>&1; then
    printf 'Talkies needs ffmpeg. Install Homebrew (https://brew.sh) or ffmpeg, then rerun.\n' >&2
    exit 1
  fi
  printf 'Installing ffmpeg with Homebrew…\n'
  brew install ffmpeg
fi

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
# Pin a Python that faster-whisper and onnxruntime publish wheels for; uv would
# otherwise pick the newest release, which can be ahead of them.
uv tool install --force --managed-python --python "${TALKIES_PYTHON_VERSION:-3.12}" --reinstall-package talkies-local .
TALKIES_BIN="$(uv tool dir)/talkies-local/bin/talkies"
if [[ ! -x "$TALKIES_BIN" ]]; then
  TALKIES_BIN="${HOME}/.local/bin/talkies"
fi

printf 'Preparing the local speech model (one-time download when missing)…\n'
"$TALKIES_BIN" download-model small.en

# Builds ~/Applications/Talkies.app, opens it at login (replacing the older background agent),
# and opens it now.
"$TALKIES_BIN" install
sleep 4
"$TALKIES_BIN" doctor || true

cat <<'MESSAGE'

Talkies is in your menu bar and opens when you log in.

macOS asks for three permissions, each for "Talkies":
  • Input Monitoring  (hearing the hold key)
  • Accessibility     (pasting, and keeping fn and Esc to Talkies while you dictate)
  • Microphone        (asked on your first recording)
The Talkies menu bar menu shows which are missing and opens the right System Settings pane.
After allowing Input Monitoring or Accessibility, run
  talkies restart

Hold fn, speak, and let go to paste. Press fn+Space for hands-free and fn to finish; Esc cancels.
Control+Command+V pastes the last transcript again, Control+Command+C copies it.
Open Talkies… in the menu bar (or `talkies dashboard`) for history, corrections and settings.
MESSAGE
