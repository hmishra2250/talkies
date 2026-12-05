#!/usr/bin/env bash
# Run the GitHub CI checks (lint + tests on Linux, Python 3.11 and 3.12) in Docker.
#
# Checks exactly what would be committed: the staged tree (git index), or a ref given as
# the first argument (e.g. `scripts/ci-linux.sh HEAD`). Unstaged edits are ignored.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
tree="${1:-$(git write-tree)}"
pythons="${PYTHONS:-3.11 3.12}"

for python in $pythons; do
  printf '== Linux, Python %s ==\n' "$python"
  # Like setup-uv in CI, force the matrix Python over .python-version.
  git archive "$tree" | docker run --rm -i \
    -e "UV_PYTHON=${python}" -e UV_PYTHON_DOWNLOADS=never \
    "ghcr.io/astral-sh/uv:python${python}-bookworm-slim" \
    sh -euc 'mkdir /src && cd /src && tar -x \
      && uv sync --locked --group dev --quiet \
      && uv run ruff check . \
      && uv run pytest -q'
done
