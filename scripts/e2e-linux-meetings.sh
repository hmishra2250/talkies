#!/usr/bin/env bash
# Meetings on Linux, end to end, in Docker: PulseAudio with a virtual microphone (440 Hz) and
# virtual speakers (880 Hz), and a stand-in call app (parec named "zoom") using the microphone.
# Checks call detection through `pactl -f json`, that Talkies' own ffmpeg isn't taken for a
# call, the monitor-source lookup, and a stereo recording with You left and Them right.
#
# Recording length isn't checked: PulseAudio's null sinks in a container lose time at the
# start, so it says nothing about a desktop. Checks the staged tree, like ci-linux.sh.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
tree="${1:-$(git write-tree)}"
git archive "$tree" | docker run --rm -i -e UV_PYTHON_DOWNLOADS=never \
  ghcr.io/astral-sh/uv:python3.12-bookworm-slim sh -euc '
    apt-get update -qq >/dev/null
    apt-get install -y -qq --no-install-recommends pulseaudio pulseaudio-utils ffmpeg >/dev/null 2>&1
    mkdir /src && cd /src && tar -x && uv sync --locked --quiet
    pulseaudio -D --exit-idle-time=-1 2>/dev/null || true
    sleep 1
    pactl load-module module-null-sink sink_name=mic >/dev/null
    pactl load-module module-null-sink sink_name=speakers >/dev/null
    pactl set-default-sink speakers
    pactl set-default-source mic.monitor
    ffmpeg -nostdin -loglevel error -re -f lavfi -i sine=f=440:d=60 -f pulse -device mic you &
    ffmpeg -nostdin -loglevel error -re -f lavfi -i sine=f=880:d=60 -f pulse -device speakers them &
    cp "$(command -v parec)" /usr/local/bin/zoom  # pacat picks its mode from its name
    zoom --record --device=mic.monitor >/dev/null &
    sleep 2
    uv run python scripts/e2e/linux_meeting.py'
