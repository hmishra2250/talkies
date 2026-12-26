#!/usr/bin/env bash
# For release.yml: put the Ubuntu package of the latest published release other than TAG into
# FOLDER, for check-deb.sh to install first and then bring up to date. None is no fault: then
# FOLDER stays empty.
#
#   scripts/release-older-deb.sh TAG FOLDER
set -euo pipefail

TAG="${1:?}" FOLDER="${2:?}"
mkdir -p "$FOLDER"
# Newest first. Asked for on its own line, so that an answer that doesn't come stops the job.
published="$(gh release list --exclude-drafts --limit 30 --json tagName --jq '.[].tagName')"
for tag in $published; do
  [[ "$tag" != "$TAG" ]] || continue
  files="$(gh release view "$tag" --json assets --jq '.assets[].name')"
  if grep -q '^talkies_.*_amd64\.deb$' <<<"$files"; then
    gh release download "$tag" --pattern 'talkies_*_amd64.deb' --dir "$FOLDER"
    echo "The package of $tag, to be brought up to date"
    exit 0
  fi
done
echo "No release before this one has an Ubuntu package"
