#!/usr/bin/env bash
# Refuse a release tag that doesn't name this version: vX.Y.Z, or vX.Y.Z-preview.N for a preview,
# where X.Y.Z is what the code says it is (talkies.__version__ and pyproject.toml).
#
#   scripts/release-tag.sh v0.2.0
set -euo pipefail
cd "$(dirname "$0")/.."

TAG="${1:?release-tag.sh needs a tag}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/talkies/__init__.py)"
PROJECT="$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -1)"
[[ "$VERSION" == "$PROJECT" ]] || {
  echo "talkies/__init__.py says $VERSION, pyproject.toml $PROJECT" >&2
  exit 1
}
[[ "$TAG" == "v$VERSION" || "$TAG" =~ ^v${VERSION//./\\.}-[0-9A-Za-z]+(\.[0-9]+)?$ ]] || {
  echo "$TAG isn't this version: tag it v$VERSION (or v$VERSION-preview.1), or change the version first" >&2
  exit 1
}
echo "$TAG is Talkies $VERSION"
