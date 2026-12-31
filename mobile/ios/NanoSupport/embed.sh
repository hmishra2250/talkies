#!/bin/bash
# Xcode Run Script phase. The normal build does not bundle Nano.
set -euo pipefail
if [ "${NANO_ENABLED:-NO}" != YES ]; then
    exit 0
fi
support="${SRCROOT}/NanoSupport"
framework="${support}/Artifacts/TranscribeCpp.xcframework/${NANO_SLICE}/CTranscribe.framework"
model="${support}/Artifacts/nano.gguf"
if [ ! -d "$framework" ] || [ ! -f "$model" ]; then
    echo 'error: Run mobile/ios/prepare-nano.sh before building with Nano.xcconfig.' >&2
    exit 1
fi
frameworks="${TARGET_BUILD_DIR}/${FRAMEWORKS_FOLDER_PATH}"
resources="${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}"
mkdir -p "$frameworks" "$resources/Nano-Licenses"
ditto "$framework" "$frameworks/CTranscribe.framework"
cp "$model" "$resources/nano.gguf"
cp "$support/"LICENSE.* "$resources/Nano-Licenses/"
cp "$support/Artifacts/TranscribeCpp.xcframework/"LICENSE* "$resources/Nano-Licenses/"
if [ "${CODE_SIGNING_ALLOWED:-NO}" = YES ] && [ -n "${EXPANDED_CODE_SIGN_IDENTITY:-}" ]; then
    /usr/bin/codesign --force --sign "$EXPANDED_CODE_SIGN_IDENTITY" --preserve-metadata=identifier,entitlements "$frameworks/CTranscribe.framework"
fi
