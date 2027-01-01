#!/usr/bin/env bash
# Print draft release notes: what changed, and how to install each file. What changed is
# docs/releases/VERSION.md, where someone wrote it (a preview has its version's), else the subjects
# of the commits since the release before. The owner edits them on GitHub before publishing.
#
#   scripts/release-notes.sh TAG FOLDER      FOLDER: the release's files
set -euo pipefail
cd "$(dirname "$0")/.."

TAG="${1:?release-notes.sh needs a tag}"
FOLDER="${2:?release-notes.sh needs the folder of files}"
name() { (cd "$FOLDER" && find . -maxdepth 1 -name "$1" | sed 's|^\./||' | sort | head -1); }
signed="$(name "Talkies-*-arm64.dmg")"
adhoc="$(name "Talkies-*-arm64-adhoc.dmg")"
deb="$(name "talkies_*_amd64.deb")"
wheel="$(name "talkies_local-*.whl")"

version="${TAG#v}"
written="docs/releases/${version%%-*}.md"
if [[ -f "$written" ]]; then
  tail -n +2 "$written" | sed '/./,$!d'  # without its title, which the release has
else
  echo "## What changed"
  echo
  previous="$(git describe --tags --abbrev=0 --match 'v*' "$TAG^" 2>/dev/null || true)"
  if [[ -n "$previous" ]]; then
    git log --no-merges --reverse --format='- %s' "$previous..$TAG"
  else
    echo "The first release."
  fi
fi
echo
echo "## Installing"
if [[ -n "$signed" ]]; then
  printf '\n**Mac** (Apple Silicon, macOS 14.2 or later): download `%s`, open it, and drag Talkies to Applications.\n' "$signed"
  printf '\nIf you used an earlier ad hoc preview, quit Talkies before replacing it. Keep your existing data. Open the new copy from Applications and follow its access check. macOS may ask you to allow Microphone, Accessibility and Input Monitoring again for the new developer signature. Talkies cannot grant these permissions for you.\n'
elif [[ -n "$adhoc" ]]; then
  printf '\n**Mac** (Apple Silicon, macOS 14.2 or later): download `%s`, open it, and drag Talkies to Applications. ' "$adhoc"
  printf 'This build is not signed by a developer registered with Apple, so macOS blocks it the first time: click Done, then open System Settings, Privacy & Security, and click Open Anyway. It cannot update itself.\n'
fi
if [[ -n "$deb" ]]; then
  printf '\n**Ubuntu 24.04** (GNOME, x86_64): download `%s`, then run `sudo apt install ./%s` in the folder it is in.\n' "$deb" "$deb"
fi
if [[ -n "$wheel" ]]; then
  printf '\n**Python 3.12**, on a Mac or Linux, for the `talkies` command alone: download `%s` and `Talkies-constraints.txt` to a new folder and run this in it. Take both from this release: the wheel of every build of a version has the same name.\n' "$wheel"
  printf '\n```sh\npython3.12 -m venv talkies-env\ntalkies-env/bin/python -m pip install -c Talkies-constraints.txt ./%s\ntalkies-env/bin/talkies --version\n```\n' "$wheel"
fi
printf '\nThe first time, Talkies offers to download a speech model. After that, transcribing needs no internet.\n'
printf '\nTo check a download, compare `shasum -a 256 FILE` with `SHA256SUMS.txt`. `THIRD-PARTY-LICENCES-*.txt` lists what each package carries, and `sbom.cdx.json` the same for tools.\n'
