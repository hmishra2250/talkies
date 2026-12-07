#!/usr/bin/env bash
# Print this build's identity: the version and the commit it is built from, as
# 0.1.0+412.g1a2b3c4d5 (412 commits, the 412th being 1a2b3c4d5), with .dirty<UTC time> after it
# when tracked files have changes not committed. The packages carry it (talkies/BUILD, the .deb's
# version, Talkies.app's Info.plist) so two builds of one version are told apart: a packaged
# install sets itself up again when the build changes (install.user_setup_needed), and apt
# installs a newer build over an older one instead of calling it the same version.
#
# The commit count orders builds, so it needs the whole history: a shallow clone, or a copy that
# isn't a git checkout, is refused unless both of these are set by hand:
#   TALKIES_BUILD_ID      the identity, e.g. 0.1.0+412.ci7 (a Debian version, without a hyphen)
#   TALKIES_BUILD_NUMBER  a whole number that grows with each build (Talkies.app's
#                         CFBundleVersion); used for the count in the identity too
#   --number   print only the build number
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/talkies/__init__.py)"
[[ -n "$VERSION" ]] || { echo "no __version__ in src/talkies/__init__.py" >&2; exit 1; }
count="${TALKIES_BUILD_NUMBER:-}"
id="${TALKIES_BUILD_ID:-}"
if [[ -z "$count" || -z "$id" ]]; then
  if ! git rev-parse --git-dir >/dev/null 2>&1; then
    echo "not a git checkout: set TALKIES_BUILD_ID and TALKIES_BUILD_NUMBER" >&2
    exit 1
  fi
  if [[ "$(git rev-parse --is-shallow-repository)" == true ]]; then
    echo "a shallow clone counts too few commits: git fetch --unshallow, or set TALKIES_BUILD_ID and TALKIES_BUILD_NUMBER" >&2
    exit 1
  fi
  count="${count:-$(git rev-list --count HEAD)}"
  if [[ -z "$id" ]]; then
    id="$VERSION+$count.g$(git rev-parse --short=9 HEAD)"
    if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
      id="$id.dirty$(date -u +%Y%m%d%H%M%S)"
    fi
  fi
fi
# A Debian upstream version with no revision (so no hyphen), and nothing to quote in JSON or a
# plist; the number, digits only.
[[ "$id" =~ ^[0-9][A-Za-z0-9.+~]*$ ]] || { echo "not a usable build id: $id" >&2; exit 1; }
[[ "$count" =~ ^[0-9]+$ ]] || { echo "not a usable build number: $count" >&2; exit 1; }
if [[ "${1:-}" == --number ]]; then
  echo "$count"
else
  echo "$id"
fi
