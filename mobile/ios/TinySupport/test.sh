#!/bin/bash
# Run on a Mac with the verified native library. The optional input is the scripted meeting fixture.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
ios=$(dirname "$here")
assets="$here/Artifacts"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
if [ "$#" -eq 0 ]; then
    say -r 165 -o "$scratch/speech.aiff" "Thanks for joining the team today. We need to review the Atlas project before releasing it. We will check the test results on Thursday. Thank you for your time."
    afconvert -f WAVE -d LEI16@16000 -c 1 "$scratch/speech.aiff" "$scratch/speech.wav"
    wav="$scratch/speech.wav"
else
    wav="$1"
fi
flags=(-swift-version 5 -warnings-as-errors -O -D TALKIES_TINYASR -I "$assets/include"
       -L "$assets/macos" -ltinyasr "$ios/Talkies/Nano.swift" "$ios/Talkies/TinyASR.swift")
swiftc "${flags[@]}" "$here/Smoke.swift" -o "$scratch/draft"
swiftc "${flags[@]}" "$ios/Talkies/LiveCaptions.swift" "$ios/Tests/LiveCaptionsTests.swift" -o "$scratch/live"
for test in draft live; do
    "$scratch/$test" "$assets/model.tzf" "$assets/silero_vad.onnx" "$wav"
done
