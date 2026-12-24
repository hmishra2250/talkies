"""Exercise the native callback watchdog without opening devices or requesting permission."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from talkies import systap


@pytest.mark.skipif(sys.platform != "darwin", reason="requires the installed macOS Swift toolchain")
def test_native_recovery_requires_missing_callbacks_and_has_a_lifetime_budget(tmp_path):
    if not systap._developer_tools() or not shutil.which("swiftc"):
        pytest.skip("no installed Swift compiler")
    native = Path(__file__).resolve().parents[1] / "src/talkies/native/systap.swift"
    policy = (
        native.read_text()
        .split("struct CallbackWatchdog {", 1)[1]
        .split("// ---- permission", 1)[0]
    )
    harness = tmp_path / "watchdog.swift"
    harness.write_text(
        "struct CallbackWatchdog {"
        + policy
        + """
var first = CallbackWatchdog()
// No callback yet can be an unanswered permission prompt. Do not restart it.
assert(!first.needsCheck(at: 10000))
assert(first.begin(at: 10000, authorized: true) == nil)

var silent = CallbackWatchdog()
// Even hours of zero-amplitude buffers still deliver regular callbacks.
for second in 0...7200 {
    silent.observed(at: Double(second))
    assert(!silent.needsCheck(at: Double(second) + 0.25))
}
assert(silent.attempts == 0)

var stalled = CallbackWatchdog()
stalled.observed(at: 1)
assert(!stalled.needsCheck(at: 3.999))
assert(stalled.begin(at: 4, authorized: true) == 1)
// Repeated timer events cannot overlap a pending recovery.
assert(stalled.begin(at: 50, authorized: true) == nil)
stalled.finished()
assert(stalled.begin(at: 13.999, authorized: true) == nil)
assert(stalled.begin(at: 14, authorized: true) == 2)
stalled.finished()
assert(stalled.begin(at: 33.999, authorized: true) == nil)
assert(stalled.begin(at: 34, authorized: true) == 3)
stalled.finished()
assert(!stalled.needsCheck(at: 10000))

var unauthorized = CallbackWatchdog()
unauthorized.observed(at: 0)
assert(unauthorized.begin(at: 3, authorized: false) == nil)
assert(unauthorized.attempts == 0)
assert(!unauthorized.needsCheck(at: 12.999))
assert(unauthorized.begin(at: 13, authorized: true) == 1)
unauthorized.finished()
// A restored callback postpones the next check, including after a route change.
unauthorized.observed(at: 100)
assert(!unauthorized.needsCheck(at: 102.999))
assert(unauthorized.needsCheck(at: 103))

// Silence: only after sound, only while something plays, and further apart each time.
var never = SilenceWatchdog()
assert(never.begin(at: 1000, playing: { 1 }) == nil)
var lost = SilenceWatchdog()
lost.heard(at: 100)
assert(lost.begin(at: 119.9, playing: { 1 }) == nil)
assert(lost.begin(at: 120, playing: { 0 }) == nil)
assert(lost.begin(at: 124, playing: { 2 }) == nil)  // asked again in 5 s, not at each tick
assert(lost.begin(at: 125, playing: { 2 }) == 2)
assert(lost.begin(at: 184, playing: { 2 }) == nil)
assert(lost.begin(at: 185, playing: { 2 }) == 2)
assert(lost.begin(at: 304, playing: { 2 }) == nil)
assert(lost.begin(at: 305, playing: { 2 }) == 2)
lost.heard(at: 400)
assert(lost.attempts == 0 && lost.begin(at: 419, playing: { 1 }) == nil)
assert(lost.begin(at: 420, playing: { 1 }) == 1)
print("watchdog checks passed")
"""
    )
    binary = tmp_path / "watchdog"
    subprocess.run(
        ["swiftc", "-O", str(harness), "-o", str(binary)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    result = subprocess.run(
        [str(binary)],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    assert result.stdout == "watchdog checks passed\n"
