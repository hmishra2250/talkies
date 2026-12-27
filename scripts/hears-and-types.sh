#!/usr/bin/env bash
# Talkies on Linux, from the talk key to the words: its real service, in a desktop of its own, hears
# a known recording through a virtual microphone and types it into real windows. Fails when the
# words don't arrive, or when what was copied before isn't on the clipboard again.
#
#   scripts/hears-and-types.sh x11       Xvfb and Openbox: Ubuntu 24.04, as a user who may sudo,
#                                        or root in a container
#   scripts/hears-and-types.sh wayland   GNOME Shell without a screen, and its own portal, whose
#                                        dialog is answered as a person would: only as root in a
#                                        container, as in .github/workflows/dictation.yml
#
# TALKIES=/usr/bin/talkies tries an installed package instead of the checkout's code. HF_HOME says
# where the speech model (670 MB) is kept between runs. Nothing touches the desktop, microphone,
# clipboard or Talkies of whoever runs it.
set -euo pipefail

cd "$(dirname "$0")/.."
DESKTOP="${1:-x11}"
SPEECH="$PWD/tests/data/speech"
MODEL=parakeet-tdt-0.6b-v3
COPIED="copied before"
export HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
step() { printf '\n==> %s (%s s)\n' "$*" "$SECONDS"; }

case "$DESKTOP" in
  x11) ;;
  wayland)
    if [[ "$(id -u)" != 0 || ! -f /.dockerenv ]]; then
      echo "wayland starts a system bus and a GNOME Shell: only as root in a container" >&2
      exit 2
    fi
    ;;
  *) echo "Which desktop: x11 or wayland?" >&2; exit 2 ;;
esac

step "What Talkies needs, and a desktop, sound and windows to try it with"
packages=(ca-certificates curl ffmpeg pulseaudio pulseaudio-utils xclip xdotool x11-utils
  libnotify-bin python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-atspi-2.0 at-spi2-core
  wamerican dbus procps)
if [[ "$DESKTOP" == x11 ]]; then
  packages+=(xinput x11-xserver-utils xvfb openbox xterm)
else
  packages+=(gnome-shell gnome-session-bin xdg-desktop-portal xdg-desktop-portal-gnome
    xdg-desktop-portal-gtk xwayland mutter-common gsettings-desktop-schemas dconf-cli
    dconf-gsettings-backend gnome-settings-daemon-common pipewire wireplumber adwaita-icon-theme
    fonts-dejavu-core libgl1-mesa-dri libegl1 libglib2.0-bin foot)
fi
sudo=(); [[ "$(id -u)" == 0 ]] || sudo=(sudo)
"${sudo[@]}" apt-get update -qq
"${sudo[@]}" env DEBIAN_FRONTEND=noninteractive \
  apt-get install -y -qq --no-install-recommends "${packages[@]}" >/dev/null
if [[ -z "${TALKIES:-}" ]]; then
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null 2>&1
  uv sync --locked --no-dev --quiet
  TALKIES="$PWD/.venv/bin/talkies"
fi

MINE="$(mktemp -d)"
started=()
finish() {
  code=$?
  trap - EXIT
  ((code == 0)) || { tail -n 30 "$MINE"/*.log 2>/dev/null || true; }
  for ((i = ${#started[@]} - 1; i >= 0; i--)); do kill "${started[i]}" 2>/dev/null || true; done
  wait 2>/dev/null || true
  rm -rf "$MINE"
  exit "$code"
}
trap finish EXIT
begin() { local log="$MINE/$1.log"; shift; "$@" >"$log" 2>&1 & started+=($!); }
until_ok() { # seconds, what is waited for, command...
  local end=$((SECONDS + $1)) what="$2"; shift 2
  until "$@" >/dev/null 2>&1; do
    ((SECONDS < end)) || { echo "Gave up waiting for $what" >&2; return 1; }
    sleep 0.1
  done
}
for name in $(compgen -e | grep -E '^(XDG_|DBUS_|PULSE_|WAYLAND|GNOME|TALKIES_)' || true); do
  unset "$name"
done
export HOME="$MINE" XDG_RUNTIME_DIR="$MINE/run" XDG_SESSION_TYPE="$DESKTOP" TALKIES_DASHBOARD_PORT=0
export DBUS_SESSION_BUS_ADDRESS="unix:path=$MINE/run/bus" PULSE_SERVER="unix:$MINE/run/sound"
mkdir -p "$XDG_RUNTIME_DIR" "$MINE/.config/talkies"; chmod 700 "$XDG_RUNTIME_DIR"

step "The speech model"
"$TALKIES" download-model "$MODEL" 2>/dev/null | tail -1
export HF_HUB_OFFLINE=1

step "A desktop of its own ($DESKTOP)"
begin bus dbus-daemon --session --nofork "--address=$DBUS_SESSION_BUS_ADDRESS"
until_ok 10 "the session bus" test -S "$XDG_RUNTIME_DIR/bus"
begin pulse pulseaudio -n --daemonize=no --exit-idle-time=-1 --use-pid-file=no \
  -L "module-native-protocol-unix socket=$MINE/run/sound" \
  -L "module-null-sink sink_name=mic rate=48000 channels=1"
until_ok 30 "the sound server" pactl info
# A microphone never stops: silence under the speech, at a low latency.
begin silence pacat --playback --device=mic --latency-msec=20 --format=s16le --rate=48000 \
  --channels=1 /dev/zero

x11_desktop() {
  Xvfb -displayfd 3 -screen 0 1280x800x24 -nolisten tcp 3>"$MINE/display" 2>/dev/null &
  started+=($!)
  until_ok 30 "the screen" test -s "$MINE/display"
  DISPLAY=":$(cat "$MINE/display")"; export DISPLAY
  begin openbox openbox
}

wayland_desktop() {
  export XDG_CURRENT_DESKTOP=GNOME WAYLAND_DISPLAY=wayland-0 GSETTINGS_BACKEND=dconf
  rm -rf /run/systemd/seats # no logind in a container: GNOME Shell then uses its stand-in
  mkdir -p /run/dbus /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix
  system_bus() {
    gdbus call --system --timeout 2 -d org.freedesktop.DBus -o / -m org.freedesktop.DBus.GetId
  }
  if ! system_bus >/dev/null 2>&1; then
    begin system-bus dbus-daemon --system --nofork --nopidfile
    until_ok 10 "the system bus" system_bus
  fi
  begin pipewire pipewire
  begin wireplumber wireplumber
  gsettings set org.gnome.shell welcome-dialog-last-shown-version 9999
  begin gnome-shell gnome-shell --headless --wayland --virtual-monitor 1280x800
  until_ok 60 "GNOME Shell" test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
  until_ok 30 "Xwayland" grep -q "public X11 display" "$MINE/gnome-shell.log"
  DISPLAY="$(sed -n 's/.*public X11 display \(:[0-9]*\).*/\1/p' "$MINE/gnome-shell.log" | head -1)"
  export DISPLAY
  XAUTHORITY="$(compgen -G "$XDG_RUNTIME_DIR/.mutter-Xwaylandauth.*")"; export XAUTHORITY
  # What gnome-session does at a login: the session's environment, for what D-Bus starts.
  dbus-update-activation-environment DISPLAY XAUTHORITY WAYLAND_DISPLAY \
    XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_RUNTIME_DIR HOME PULSE_SERVER
  # GNOME asks "Allow remote interaction?" as Talkies starts. This allows it, as a person would.
  begin dialog /usr/bin/python3 -I scripts/e2e/allow_remote_interaction.py
}
"${DESKTOP}_desktop"

step "Talkies"
cat >"$MINE/.config/talkies/config.toml" <<TOML
[audio]
microphone = "mic.monitor"
[transcription]
model = "$MODEL"
[behavior]
meeting_detection = "off"
TOML
begin daemon "$TALKIES" daemon
until_ok 240 "the speech model" grep -q " Loaded $MODEL" "$MINE/daemon.log"
if [[ "$DESKTOP" == x11 ]]; then
  until_ok 30 "the talk key" pgrep -x xinput
else
  until_ok 60 "GNOME's permission to paste" test -s "$MINE/.local/state/talkies/wayland-portal-token"
fi
sleep 1

# Two windows that keep what is typed: a plain text field, and a terminal running cat. xterm is told
# to paste with Ctrl+Shift+V, as others do; foot does, and never says which app it is.
cat >"$MINE/field.py" <<'PY'
import sys, gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
window, field = Gtk.Window(title="field"), Gtk.Entry()
def keep(entry):
    with open(sys.argv[1], "w") as file:
        file.write(entry.get_text())
field.connect("changed", keep)
window.add(field); window.show_all(); Gtk.main()
PY
field=(/usr/bin/python3 -I "$MINE/field.py" "$MINE/field")
keeps=(sh -c "stty -icanon; exec cat >'$MINE/terminal'")
if [[ "$DESKTOP" == x11 ]]; then
  terminal=(xterm -title terminal -xrm
    'XTerm.vt100.translations: #override Ctrl Shift <Key>V: insert-selection(CLIPBOARD)'
    -e "${keeps[@]}")
  in_front() { # the window's title
    until_ok 30 "the $1 window" xdotool search --name "^$1\$"
    timeout 20 xdotool search --name "^$1\$" windowactivate --sync
  }
else
  field=(env GDK_BACKEND=wayland "${field[@]}")
  terminal=(foot "${keeps[@]}")
  in_front() {
    # GNOME shows its overview once it has started. Without that a new window gets the focus;
    # which one has it, nobody can be asked.
    until_ok 30 "GNOME's desktop" gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell \
      -m org.freedesktop.DBus.Properties.Set org.gnome.Shell OverviewActive "<false>"
    sleep 4
  }
fi
# On Wayland too, through Xwayland: wl-copy would need the keyboard, which the window has.
copy() { timeout 5 xclip -selection clipboard -in >/dev/null 2>&1; }
copied() { timeout 5 xclip -selection clipboard -out; }
came_back() { [[ "$(copied)" == "$COPIED" ]]; }
press() { if [[ "$1" == hold ]]; then xdotool "$2" Control_R; else "$TALKIES" toggle >/dev/null; fi; }

hears_and_types() { # the window, the recording, how (hold or toggle), which recording it is
  local said typed="$MINE/$1" from window
  said="$(sed -n "s/^$2 //p" "$SPEECH/said.txt")"
  local -n opens="$1"
  begin "$1" "${opens[@]}"
  window=$!
  in_front "$1"
  printf %s "$COPIED" | copy
  ffmpeg -nostdin -loglevel error -y -i "$SPEECH/$2.flac" "$MINE/said.wav"
  press "$3" keydown
  until_ok 20 "the microphone" sh -c \
    "find '$MINE/.local/share/talkies/recordings' -name '*.wav' -size +8k | grep -c . | grep -qx $4"
  paplay --device=mic --latency-msec=200 "$MINE/said.wav"
  sleep 0.2
  from=$(date +%s%N)
  press "$3" keyup
  until_ok 60 "words in the $1" test -s "$typed"
  echo "$(((($(date +%s%N) - from)) / 1000000)) ms after the key: $(cat "$typed")"
  sleep 1
  python3 -I - "$PWD/scripts" "$said" "$typed" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from hears import WRONG, errors, words
missed = errors(words(sys.argv[2]), words(open(sys.argv[3]).read()))
sys.exit(f"{missed} words differ from: {sys.argv[2]}" if missed > WRONG else 0)
PY
  until_ok 10 "what was copied before" came_back
  kill "$window" 2>/dev/null || true
  sleep 1
}

if [[ "$DESKTOP" == x11 ]]; then first=hold; else first=toggle; fi # no keyboard to hold a key on
step "Into a text field ($first)"
hears_and_types field 5764-299665-0027 "$first" 1
step "Into a terminal (toggle)"
hears_and_types terminal 2300-131720-0040 toggle 2
step "Talkies heard and typed both"
