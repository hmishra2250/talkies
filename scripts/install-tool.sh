#!/usr/bin/env bash
# Install this checkout's Talkies as a uv tool, for install.sh and install-macos.sh, with the
# versions of its libraries that uv.lock names: the ones its tests ran with. `uv tool install`
# alone reads only pyproject.toml, so each install got whatever was newest that day.
#
#   scripts/install-tool.sh [uv tool install options...]
set -euo pipefail
cd "$(dirname "$0")/.."

locked="$(mktemp)"
trap 'rm -f "$locked"' EXIT
uv export --frozen --no-dev --no-emit-project --no-hashes --format requirements-txt \
  --quiet --output-file "$locked"
[[ -s "$locked" ]] || { echo "uv.lock names no libraries" >&2; exit 1; }
# Pin a Python that faster-whisper and onnxruntime publish wheels for; uv would otherwise pick the
# newest release, which can be ahead of them. uv keeps the constraints with the install.
uv tool install --force "$@" --python "${TALKIES_PYTHON_VERSION:-3.12}" \
  --reinstall-package talkies-local --constraints "$locked" .
