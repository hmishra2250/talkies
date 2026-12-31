#!/usr/bin/env bash
# For release.yml: put the Developer ID certificate and the notary's password, both from secrets in
# the environment, in a new keychain at PATH, and print what package-macos.sh needs as
# "identity=..." and "keychain=...". With none of the secrets set it prints nothing, and the build
# is signed ad hoc for manual rehearsals; tag builds require signing. With only some
# secrets, it fails and names the missing ones.
#
# It changes the keychain search list of the account it runs in, so it runs in GitHub's throwaway
# machines alone. On your own Mac the login keychain holds these (docs/distribution.md).
set -euo pipefail

KEYCHAIN="${1:?release-keychain.sh needs a path for the keychain}"
missing=()
for name in CERTIFICATE CERTIFICATE_PASSWORD APPLE_ID APPLE_TEAM_ID APPLE_APP_PASSWORD; do
  [[ -n "${!name:-}" ]] || missing+=("$name")
done
if [[ ${#missing[@]} -eq 5 ]]; then
  if [[ "${GITHUB_REF_TYPE:-}" == tag ]]; then
    echo "Tagged releases require all five signing secrets in the release environment" >&2
    exit 1
  fi
  echo "No signing secrets: signing ad hoc" >&2
  exit 0
fi
if [[ ${#missing[@]} -gt 0 ]]; then
  echo "Some signing secrets are set, but not: ${missing[*]}" >&2
  exit 1
fi
[[ "${GITHUB_ACTIONS:-}" == true ]] || { echo "release-keychain.sh is for GitHub's runners" >&2; exit 1; }

password="$(openssl rand -hex 24)"
certificate="$(mktemp)"
trap 'rm -f "$certificate"' EXIT
printf '%s' "$CERTIFICATE" | base64 --decode > "$certificate"
{
  security create-keychain -p "$password" "$KEYCHAIN"
  security set-keychain-settings -lut 21600 "$KEYCHAIN"
  security unlock-keychain -p "$password" "$KEYCHAIN"
  # codesign alone may use the key without asking (not every program: never -A).
  security import "$certificate" -k "$KEYCHAIN" -f pkcs12 -P "$CERTIFICATE_PASSWORD" -T /usr/bin/codesign
  security set-key-partition-list -S apple-tool:,apple: -s -k "$password" "$KEYCHAIN"
  # shellcheck disable=SC2046  # one argument for each keychain already listed
  security list-keychains -d user -s "$KEYCHAIN" $(security list-keychains -d user | tr -d '"')
  xcrun notarytool store-credentials talkies-notary --apple-id "$APPLE_ID" \
    --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD" --keychain "$KEYCHAIN"
} >&2
identity="$(security find-identity -v -p codesigning "$KEYCHAIN" |
  sed -n "s/.*\"\(Developer ID Application: .*($APPLE_TEAM_ID)\)\"$/\1/p" | head -1)"
[[ -n "$identity" ]] || {
  echo "The certificate isn't a Developer ID Application one for team $APPLE_TEAM_ID" >&2
  exit 1
}
printf 'identity=%s\nkeychain=%s\n' "$identity" "$KEYCHAIN"
