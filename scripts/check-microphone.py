"""Does the microphone recorder lose anything? Records for a minute on this Mac with Talkies' own
helper, compares what it captured with the time it took, and deletes the recording.

    uv run python scripts/check-microphone.py                  60 seconds, the system's microphone
    uv run python scripts/check-microphone.py --recorder ffmpeg   the old way, to compare

It opens the microphone, so macOS may ask whether the terminal may use it. The audio goes to a
temporary folder, is never played, read or sent anywhere, and is deleted at the end, also after
Ctrl-C. Talkies itself isn't touched and can go on running; use the computer meanwhile, a busy
one is the better test. The helper is built into the same temporary folder.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from talkies import mic, systap
from talkies.audio import AudioError, AudioRecorder
from talkies.capture import PyAVRecorder
from talkies.config import AudioConfig
from talkies.shortfall import CaptureClock

RECORDERS = {"native": mic.NativeRecorder, "ffmpeg": AudioRecorder, "pyav": PyAVRecorder}


def build(folder: Path, *, generated: bool) -> Path:
    source, helper = folder / "mic.swift", folder / "talkies-mic"
    source.write_bytes(mic._source())
    command = systap.compile_command("swiftc", source, helper)
    built = subprocess.run(command, capture_output=True, text=True, check=False)
    if built.returncode != 0:
        sys.exit(f"Could not build the helper:\n{built.stderr}")
    if not generated:
        systap.launch_once(helper, "--list")  # opens nothing; a first launch can take seconds
        return helper
    wrapper = folder / "generated"
    wrapper.write_text(f'#!/bin/sh\nexec "{helper}" --test tone\n')
    wrapper.chmod(0o755)
    return wrapper


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--device", default="default", help="a name from Talkies' Settings")
    parser.add_argument("--recorder", choices=RECORDERS, default="native")
    parser.add_argument(
        "--generated", action="store_true", help="a generated tone instead of the microphone"
    )
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("this checks the Mac's recorders")
    if args.generated and args.recorder != "native":
        parser.error("--generated goes with Talkies' own helper")

    with tempfile.TemporaryDirectory(prefix="talkies-check-") as work:
        folder, path = Path(work), Path(work, "check.wav")
        if args.recorder == "native":
            print("Building the helper...", flush=True)
            helper = build(folder, generated=args.generated)
            mic.ready = lambda: helper
        recorder = RECORDERS[args.recorder](AudioConfig(microphone=args.device))
        clock = CaptureClock(path, sample_rate=16000, channels=1)
        try:
            recorder.start(path)
        except AudioError as exc:
            print(f"Could not record: {exc}", file=sys.stderr)
            return 1
        clock.start()
        print(f"Recording for {args.seconds:g} seconds...", flush=True)
        try:
            try:
                time.sleep(args.seconds)
            finally:
                clock.stop()
                path = recorder.stop()
        except AudioError as exc:  # such as a no to macOS's question
            print(f"Nothing was recorded: {exc}", file=sys.stderr)
            return 1
        with wave.open(str(path)) as wav:
            captured = wav.getnframes() / wav.getframerate()
        lost = getattr(recorder, "lost_seconds", 0.0)
        ended = [ending["input"] for ending in recorder.endings]
    expected = clock.seconds or 0.0
    missing = max(0.0, expected - captured) + lost
    print(f"\nseconds expected  {expected:8.2f}   (from the first sound the microphone gave)")
    print(f"seconds captured  {captured - lost:8.2f}")
    print(f"missing           {missing:8.2f}   ({100 * missing / max(expected, 0.01):.1f}%)")
    if ended:
        print("The microphone stopped by itself during the recording.")
    print("The recording has been deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
