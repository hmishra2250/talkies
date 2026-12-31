#!/bin/sh
set -eu
script_directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! xcode_version=$(xcodebuild -version 2>/dev/null); then
    echo 'Building Talkies for iPhone requires full Xcode 16 or later and its iOS SDK.' >&2
    echo 'Install Xcode from Apple, complete its first launch, then set DEVELOPER_DIR to Xcode.app/Contents/Developer.' >&2
    exit 1
fi
xcode_major=$(printf '%s\n' "$xcode_version" | awk '/^Xcode / {split($2, version, "."); print version[1]; exit}')
case "$xcode_major" in
    ''|*[!0-9]*) echo 'Could not determine the Xcode version.' >&2; exit 1 ;;
esac
if [ "$xcode_major" -lt 16 ]; then
    echo 'Talkies uses Xcode 16 buildable folders. Select Xcode 16 or later.' >&2
    exit 1
fi
exec xcodebuild \
    -project "$script_directory/Talkies.xcodeproj" \
    -scheme Talkies \
    -configuration Debug \
    -destination 'generic/platform=iOS Simulator' \
    -derivedDataPath "$script_directory/build" \
    CODE_SIGNING_ALLOWED=NO \
    "$@" \
    build
