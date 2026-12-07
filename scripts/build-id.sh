#!/usr/bin/env bash
# Print this build's identity: the version and the commit it is built from, as
# 0.1.0+412.g1a2b3c4d5 (412 commits, the 412th being 1a2b3c4d5), with .dirty<UTC time> after it
# when tracked files have changes not committed. The packages carry it (talkies/BUILD, the .deb's
# version, Talkies.app's Info.plist) so two builds of one version are told apart: a packaged
# install sets itself up again when the build changes (install.user_setup_needed), and apt
# installs a newer build over an older one instead of calling it the same version.
#   --number   only the commit count (Talkies.app's CFBundleVersion, which must be a number)
#   TALKIES_BUILD_ID  used as it is, instead
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/talkies/__init__.py)"
[[ -n "$VERSION" ]] || { echo "no __version__ in src/talkies/__init__.py" >&2; exit 1; }
if count="$(git rev-list --count HEAD 2>/dev/null)"; then
  id="$VERSION+$count.g$(git rev-parse --short=9 HEAD)"
  if [[ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]]; then
    id="$id.dirty$(date -u +%Y%m%d%H%M%S)"
  fi
else
  count=0  # not a git checkout (an archive): told apart by when it was built
  id="$VERSION+0.$(date -u +%Y%m%d%H%M%S)"
fi
id="${TALKIES_BUILD_ID:-$id}"
# What dpkg allows in a version after the epoch, and nothing to quote in JSON or a plist.
[[ "$id" =~ ^[0-9][A-Za-z0-9.+~-]*$ ]] || { echo "not a usable build id: $id" >&2; exit 1; }
if [[ "${1:-}" == --number ]]; then
  echo "$count"
else
  echo "$id"
fi
