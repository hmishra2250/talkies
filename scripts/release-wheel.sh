#!/usr/bin/env bash
# For release.yml: Talkies as a Python package, the way the previews offered it. The wheel, and
# Talkies-constraints.txt: the versions of its libraries that uv.lock names, which are the ones
# the tests ran with. Then the two are installed as the release notes say, with pip, in an
# environment that is deleted afterwards.
#
#   scripts/release-wheel.sh FOLDER
set -euo pipefail
cd "$(dirname "$0")/.."

FOLDER="${1:?release-wheel.sh needs a folder}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$FOLDER"
uv build --wheel --quiet --out-dir "$WORK/wheel"
uv export --frozen --no-dev --no-emit-project --no-hashes --no-annotate --no-header \
  --format requirements-txt --quiet --output-file "$WORK/Talkies-constraints.txt"
[[ -s "$WORK/Talkies-constraints.txt" ]] || { echo "uv.lock names no libraries" >&2; exit 1; }
cp "$WORK"/wheel/talkies_local-*.whl "$WORK/Talkies-constraints.txt" "$FOLDER/"

uv venv --seed --python 3.12 --quiet "$WORK/env"
"$WORK/env/bin/python" -m pip install --quiet --disable-pip-version-check \
  -c "$FOLDER/Talkies-constraints.txt" "$FOLDER"/talkies_local-*.whl
"$WORK/env/bin/python" -m pip check
# From an empty folder, with nothing of whoever runs this in reach.
said="$(cd "$WORK/env" && env -i HOME="$WORK/home" PATH=/usr/bin:/bin "$WORK/env/bin/talkies" --version)"
wheel="$(cd "$FOLDER" && echo talkies_local-*.whl)"
[[ "$wheel" == "talkies_local-$said-"* ]] || { echo "talkies --version says $said, in $wheel" >&2; exit 1; }
printf 'Built %s and Talkies-constraints.txt (%s libraries); they install together.\n' "$wheel" \
  "$(grep -c '==' "$FOLDER/Talkies-constraints.txt")"
