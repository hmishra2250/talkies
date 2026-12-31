#!/bin/bash
# Native smoke check on macOS with the exact released framework and model.
set -euo pipefail
support="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [ "$#" -ne 1 ]; then
    echo 'Usage: NanoSupport/test.sh /path/to/16k-mono-pcm16-fixture.wav' >&2
    exit 2
fi
cache="${TALKIES_NANO_CACHE:-$HOME/Library/Caches/Talkies/mobile-nano}"
mkdir -p "$cache"
working="$(mktemp -d "$cache/smoke.XXXXXX")"
trap 'rm -rf "$working"' EXIT
framework="$support/Artifacts/TranscribeCpp.xcframework/macos-arm64_x86_64"
cat "$support/../Talkies/Nano.swift" "$support/Smoke.swift" > "$working/main.swift"
swiftc -swift-version 5 -O -D TALKIES_NANO -F "$framework" -framework CTranscribe "$working/main.swift" -o "$working/check"
DYLD_FRAMEWORK_PATH="$framework" "$working/check" "$support/Artifacts/nano.gguf" "$1" "$working"
