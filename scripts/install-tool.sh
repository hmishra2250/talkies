#!/usr/bin/env bash
# Install this checkout's Talkies as a uv tool, for install.sh and install-macos.sh, with the
# versions of its libraries that uv.lock names: the ones its tests ran with. `uv tool install`
# alone reads only pyproject.toml, so each install got whatever was newest that day.
#
#   scripts/install-tool.sh [uv tool install options...]
set -euo pipefail
cd "$(dirname "$0")/.."

# macOS 14 is the oldest that MLX and ONNX Runtime are built for on Apple silicon. Said here, before
# anything is changed: uv would name a library and its wheels.
mac="" chip=""
if [[ "$(uname -s)" == Darwin ]]; then
  mac="$(sw_vers -productVersion)" chip="$(uname -m)"
  if [[ "$chip" == arm64 && "${mac%%.*}" -lt 14 ]]; then
    echo "Talkies needs macOS 14 or later on a Mac with Apple silicon; this one has $mac." >&2
    exit 1
  fi
fi

locked="$(mktemp)"
trap 'rm -f "$locked"' EXIT
constraints=(--constraints "$locked")
if [[ "$chip" == x86_64 ]]; then
  # ONNX Runtime stopped building for Intel Macs, so uv.lock's version of it has nothing for them.
  echo "An Intel Mac: installing the newest libraries that are still made for it, which Talkies hasn't been tested with." >&2
  constraints=()
else
  uv export --frozen --no-dev --no-emit-project --no-hashes --format requirements-txt \
    --quiet --output-file "$locked"
  [[ -s "$locked" ]] || { echo "uv.lock names no libraries" >&2; exit 1; }
fi
# Pin a Python that faster-whisper and onnxruntime publish wheels for; uv would otherwise pick the
# newest release, which can be ahead of them. uv keeps the constraints with the install.
uv tool install --force "$@" --python "${TALKIES_PYTHON_VERSION:-3.12}" \
  --reinstall-package talkies-local ${constraints[@]+"${constraints[@]}"} .
