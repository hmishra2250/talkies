#!/usr/bin/env bash
# For release.yml: make a draft release of TAG on GitHub with every file in FOLDER, or bring the
# draft that is there up to date (the workflow run again). A release already published is never
# touched, and nothing is published here.
#
#   scripts/release-draft.sh TAG FOLDER NOTES
set -euo pipefail

TAG="${1:?}" FOLDER="${2:?}" NOTES="${3:?}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
python3 "$HERE/check-release.py" "$FOLDER" "$TAG" >&2
preview=()
title="Talkies ${TAG#v}"
if [[ "$TAG" == *-* ]]; then
  preview=(--prerelease)
  title="Talkies ${TAG%%-*}"
  title="${title/ v/ } ${TAG#*-}"
  title="${title/preview./preview }"
fi
if state="$(gh release view "$TAG" --json isDraft --jq .isDraft 2>/dev/null)"; then
  [[ "$state" == true ]] || { echo "$TAG is published already: its files stay as they are" >&2; exit 1; }
  # A package's name holds its commit, so after the tag was moved --clobber would leave the
  # earlier build's beside the new one. Anything else the owner added stays.
  assets="$(gh release view "$TAG" --json assets --jq '.assets[].name')"
  while IFS= read -r name; do
    case "$name" in
      Talkies-*.dmg | talkies_*.deb | talkies_local-*.whl)
        [[ -e "$FOLDER/$name" ]] || gh release delete-asset "$TAG" "$name" --yes ;;
    esac
  done <<<"$assets"
  # Only the files: the owner may have edited the notes.
  gh release upload "$TAG" --clobber "$FOLDER"/*
  echo "Updated the draft's files for $TAG"
else
  gh release create "$TAG" --draft --verify-tag ${preview[@]+"${preview[@]}"} \
    --title "$title" --notes-file "$NOTES" "$FOLDER"/*
  echo "Drafted $title. Read it, then publish it on GitHub."
fi
