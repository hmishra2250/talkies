#!/bin/bash
# Host-side policy, file integrity, queue and transfer tests. Never opens the microphone.
set -euo pipefail
ios=$(cd "$(dirname "$0")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cd "$ios"
run_test() {
    local suite="$1"
    shift
    swiftc -swift-version 5 -warnings-as-errors "$@" "Tests/$suite.swift" -o "$scratch/$suite"
    "$scratch/$suite"
}
run_test LibraryTests Talkies/Library.swift
run_test RecordingIntentsTests Talkies/RecordingIntents.swift
run_test RecordingStopTests Talkies/RecordingStop.swift
run_test RecordingRemoteTests Talkies/RecordingRemote.swift
run_test AutoDraftsTests Talkies/{Library,AutoDrafts,TinyASR,Nano}.swift
run_test WatchTransferTests Talkies/Library.swift Watch/Transfer{Payload,Record}.swift
run_test WatchInboxTests Talkies/{Library,WatchInbox}.swift
