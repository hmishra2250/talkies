#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ "$(uname -s)" == "Darwin" ]]; then
  exec "$REPO_ROOT/scripts/install-macos.sh" "$@"
fi

# Every package the .deb depends on (scripts/package-linux.sh's Depends; tests/test_packaging.py
# keeps the two lists in step), and what this install needs besides: the window is GTK 4,
# libadwaita and WebKitGTK 6 through the system Python (python3-gi), WebKit's sandbox is
# bubblewrap, and the pill and the top-bar icon are GTK 3.
APT_PACKAGES=(
  ca-certificates
  curl
  ffmpeg
  libglib2.0-bin
  libnotify-bin
  pulseaudio-utils
  python3
  python3-gi
  python3-gi-cairo
  gir1.2-atspi-2.0
  gir1.2-gtk-3.0
  gir1.2-gtk-4.0
  gir1.2-adw-1
  gir1.2-webkit-6.0
  bubblewrap
  x11-utils
  x11-xserver-utils
  xclip
  xdotool
  xinput
)

# The .deb's minimum versions (its Depends line): an older one installed is upgraded.
declare -A MINIMUM_VERSIONS=([gir1.2-adw-1]=1.5 [python3]=3.11)

# Installed, and at least its minimum version.
package_ok() {
  [[ "$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null)" == installed ]] || return 1
  local minimum="${MINIMUM_VERSIONS[$1]:-}"
  [[ -z "$minimum" ]] ||
    dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$1")" ge "$minimum"
}

# Missing a package, not only a command: the window's libraries have no command to look for.
missing_packages=()
if command -v dpkg-query >/dev/null 2>&1; then
  for package in "${APT_PACKAGES[@]}"; do
    package_ok "$package" || missing_packages+=("$package")
  done
else
  for command in curl ffmpeg pactl xclip xdotool xprop xinput xmodmap notify-send; do
    if ! command -v "$command" >/dev/null 2>&1; then
      missing_packages=("${APT_PACKAGES[@]}")
      break
    fi
  done
fi

# The system's list of words, by which Talkies tells a name from an ordinary word. Any language's
# will do; Ubuntu's desktop has one, a small install has none.
[[ -e /usr/share/dict/words ]] || missing_packages+=(wamerican)

if [[ ${#missing_packages[@]} -gt 0 ]]; then
  if ! command -v apt-get >/dev/null 2>&1; then
    printf 'Talkies currently supports automatic dependency installation on Debian/Ubuntu.\n' >&2
    printf 'Install these, then rerun this script: ffmpeg pactl xclip xdotool xprop notify-send,\n' >&2
    printf 'and for the window GTK 4, libadwaita and WebKitGTK 6 with their GObject introspection data.\n' >&2
    exit 1
  fi
  # Said before sudo asks for a password and other packages are installed for nothing.
  for package in "${!MINIMUM_VERSIONS[@]}"; do
    candidate="$(apt-cache policy "$package" 2>/dev/null | sed -n 's/^ *Candidate: //p')"
    if [[ -n "$candidate" && "$candidate" != "(none)" ]] &&
      dpkg --compare-versions "$candidate" lt "${MINIMUM_VERSIONS[$package]}"; then
      printf 'Talkies needs %s %s or newer, and this system offers %s.\n' \
        "$package" "${MINIMUM_VERSIONS[$package]}" "$candidate" >&2
      printf 'It runs on Ubuntu 24.04 or Debian 13, or newer. Nothing was installed.\n' >&2
      exit 1
    fi
  done
  printf 'Installing required Ubuntu/Debian packages: %s\n' "${missing_packages[*]}"
  # A source of the user's own that is gone fails the update; the packages may be had all the same.
  sudo apt-get update || true
  if ! sudo apt-get install -y "${missing_packages[@]}"; then
    printf "\nThe packages couldn't be installed. If sudo is missing or refused you, as on a Debian set\n" >&2
    printf 'up with a root password, run this as root (su -), then this script again as yourself:\n' >&2
    printf '  apt-get install %s\n' "${missing_packages[*]}" >&2
    if [[ "${XDG_SESSION_TYPE:-}" == wayland ]]; then
      printf '  usermod -aG input %s    # to hold a key to talk; then log out and back in\n' "$(id -un)" >&2
    fi
    exit 1
  fi
  for package in "${!MINIMUM_VERSIONS[@]}"; do
    if ! package_ok "$package"; then
      printf 'Talkies needs %s %s or newer; this system has an older one.\n' \
        "$package" "${MINIMUM_VERSIONS[$package]}" >&2
      exit 1
    fi
  done
fi

path_before="$PATH"
if ! command -v uv >/dev/null 2>&1; then
  printf 'Installing uv…\n'
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

for command in uv ffmpeg pactl xclip xdotool xprop xinput xmodmap systemctl gsettings notify-send; do
  if ! command -v "$command" >/dev/null 2>&1; then
    printf 'Missing required command: %s\n' "$command" >&2
    exit 1
  fi
done

printf 'Installing Talkies in an isolated environment…\n'
scripts/install-tool.sh
TALKIES_BIN="$(uv tool dir)/talkies-local/bin/talkies"
if [[ ! -x "$TALKIES_BIN" ]]; then
  TALKIES_BIN="${HOME}/.local/bin/talkies"
fi

printf 'Preparing the local speech model (one-time download when missing)…\n'
model=here
if ! "$TALKIES_BIN" download-model auto; then
  model=missing
  printf "\nThe speech model couldn't be downloaded. The rest is installed all the same, and Talkies'\n" >&2
  printf 'setup offers the download again: open Talkies from your apps.\n\n' >&2
fi

if [[ "${XDG_SESSION_TYPE:-}" == wayland ]]; then  # before Talkies starts: that is when GNOME asks
  printf '\nAs Talkies starts, GNOME asks once to allow remote interaction, so that it can paste. Turn on\n'
  printf 'Allow Remote Interaction, leave the other two on, then choose Share. If the question has gone,\n'
  printf "Talkies' setup asks it again: open Talkies from your apps.\n\n"
fi
"$TALKIES_BIN" install --hotkey "${TALKIES_HOTKEY:-<Control><Super>space}"
if [[ "${XDG_SESSION_TYPE:-}" == wayland ]] && ! id -nG | tr ' ' '\n' | grep -qx input; then
  if id -nG "$(id -un)" | tr ' ' '\n' | grep -qx input; then  # since this login
    printf 'To hold a key (Right Ctrl), log out and back in: you are in the input group now.\n'
  else
    printf 'To hold a key (Right Ctrl), let Talkies read the keyboards, then log out and back in:\n'
    printf '  sudo usermod -aG input $USER\n'
  fi
  printf 'Until then, Ctrl+Super+Space starts and stops.\n'
fi
checked=ok
"$TALKIES_BIN" doctor || [[ "$model" == missing ]] || checked=failed

if [[ "$model" == missing ]]; then
  printf '\nTalkies is installed. Once it has its speech model, press Ctrl+Super+Space to start,\n'
  printf 'speak, then press it again.\n\n'
elif [[ "$checked" == failed ]]; then
  printf "\nTalkies is installed, but not all it needs is there: see each ✗ above. 'talkies doctor'\n"
  printf 'checks again.\n\n'
else
  printf '\nTalkies is ready. Press Ctrl+Super+Space to start, speak, then press it again.\n'
  printf 'To test the microphone and choose your talk key, open Talkies from your apps.\n\n'
fi

# Claude Code, Codex and others on this computer can read Talkies once connected: asked for each.
"$TALKIES_BIN" mcp install || true

# On a new account ~/.local/bin is on nobody's PATH yet: the shell looks for it as it starts.
if ! (PATH="$path_before"; command -v talkies >/dev/null 2>&1); then
  printf '\nOpen a new terminal to use the talkies command. If it is not found there either, log\n'
  printf 'out and back in once.\n'
fi
[[ "$checked" == ok ]]
