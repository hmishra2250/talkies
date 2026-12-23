"""Does the microphone recorder lose anything? Records for a minute on this Mac with Talkies' own
helper, compares what it captured with the time it took, and deletes the recording.

    uv run --no-sync python scripts/check-microphone.py
    uv run --no-sync python scripts/check-microphone.py --recorder ffmpeg   the old way, to compare

It records the microphone chosen in Talkies' Settings, which it only reads. It opens that
microphone, so macOS may ask whether the terminal may use it. The audio goes to a temporary
folder, is never played or sent anywhere, and is deleted at the end, also after Ctrl-C or when the
terminal is closed. Talkies itself isn't touched and can go on running. The helper is built into
the same temporary folder.
"""

from __future__ import annotations

import argparse
import logging
import signal
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from talkies import audio, mic, systap
from talkies.audio import AudioError, AudioRecorder
from talkies.capture import PyAVRecorder
from talkies.config import AudioConfig, load_config
from talkies.shortfall import CaptureClock

RECORDERS = {"native": mic.NativeRecorder, "ffmpeg": AudioRecorder, "pyav": PyAVRecorder}
OPENING_SECONDS = 60  # for the user to answer macOS, and for a headset to switch on
IN_FLIGHT = 0.3  # seconds: a buffer or two is always under way at the stop
REFUSED = (
    "macOS doesn't let this terminal app use the microphone.\nTurn it on in System Settings › "
    "Privacy & Security › Microphone, then run this again."
)


def chosen_microphone() -> str:
    """The microphone Talkies would record with now, by its Settings."""

    chosen = load_config().audio.microphone or audio.DEFAULT_MICROPHONE
    if chosen != audio.AUTOMATIC_MICROPHONE:
        return chosen
    device, _why = audio.automatic_microphone(audio.input_devices())
    return str(device["value"]) if device else audio.DEFAULT_MICROPHONE


def build(folder: Path, *, generated: str | None) -> Path:
    source, helper = folder / "mic.swift", folder / "talkies-mic"
    source.write_bytes(mic._source())
    command = systap.compile_command("swiftc", source, helper)
    try:
        built = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        sys.exit("Building the helper needs Apple's developer tools: xcode-select --install")
    if built.returncode != 0:
        sys.exit(f"Could not build the helper:\n{built.stderr}")
    systap.launch_once(helper, "--list")  # opens nothing; a first launch can take seconds
    if generated is None:
        return helper
    wrapper = folder / "generated"
    wrapper.write_text(f'#!/bin/sh\nexec "{helper}" {generated}\n')
    wrapper.chmod(0o755)
    return wrapper


def wait_for_sound(path: Path, recorder: AudioRecorder) -> None:
    """Until there is audio in the file. The time macOS's question takes isn't recorded time."""

    deadline = time.monotonic() + OPENING_SECONDS
    while time.monotonic() < deadline and not recorder.endings:
        if path.exists() and path.stat().st_size > 128:  # more than a header
            return
        time.sleep(0.05)


def record(recorder: AudioRecorder, path: Path, seconds: float) -> CaptureClock:
    clock = CaptureClock(path, sample_rate=16000, channels=1)
    recorder.start(path)
    clock.start()
    try:
        wait_for_sound(path, recorder)
        if not recorder.endings:
            print(f"Recording for {seconds:g} seconds...", flush=True)
            time.sleep(seconds)
    finally:
        clock.stop()
        recorder.stop()
    return clock


def report(recorder: AudioRecorder, path: Path, clock: CaptureClock) -> int:
    """Say what was captured, in numbers and in words: 0 when nothing was lost."""

    if recorder.endings:
        print("\nThe microphone stopped by itself, so this says nothing. Please run it again.")
        return 1
    with wave.open(str(path)) as wav:
        captured = wav.getnframes() / wav.getframerate()
        silent = not any(wav.readframes(wav.getnframes()))
    lost = getattr(recorder, "lost_seconds", 0.0)
    expected = clock.seconds or 0.0
    missing = max(0.0, expected - captured) + lost
    print(f"\nseconds expected  {expected:8.2f}   (from the first sound the microphone gave)")
    print(f"seconds captured  {captured - lost:8.2f}")
    print(f"missing           {missing:8.2f}   ({100 * missing / max(expected, 0.01):.1f}%)\n")
    heard = getattr(recorder, "heard", None)
    if heard is not None and not any(one.began for one in heard):
        print("Talkies' own helper couldn't use this microphone: this is the fallback, PyAV.")
    if silent:
        print("The microphone gave nothing but silence. Is it muted?")
    elif missing > IN_FLIGHT:
        print("Sound was lost.")
    else:
        print("Nothing was lost.")
        return 0
    return 1


def explain(device: str) -> None:
    default = device == audio.DEFAULT_MICROPHONE
    named = "the one chosen in System Settings › Sound" if default else device
    print(f"This checks whether your microphone loses sound. Microphone: {named}.\n")
    print("1. If macOS asks whether this terminal app may use the microphone, choose Allow.")
    print("2. Leave the microphone connected and use the computer as usual for a minute.")
    print("   You needn't say anything.\n")
    print("No sound is played. The recording stays on this Mac and is deleted at the end.\n")


def closed(*_: Any) -> None:
    """The terminal's window was closed: end as Ctrl-C does, with the recording deleted."""

    for ending in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(ending, signal.SIG_IGN)  # the second must not interrupt the tidying up
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument(
        "--device", help='another microphone, by its name in Settings, or "default"'
    )
    parser.add_argument("--recorder", choices=RECORDERS, default="native")
    parser.add_argument(
        "--generated",
        nargs="?",
        const="--test tone",
        metavar="OPTIONS",
        help="generated sound instead of the microphone (the helper's --test options)",
    )
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("this checks the Mac's recorders")
    if args.generated and args.recorder != "native":
        parser.error("--generated goes with Talkies' own helper")
    if args.generated and "--test" not in args.generated.split():
        parser.error("--generated needs --test, or the helper would open the microphone")
    logging.getLogger("talkies").addHandler(logging.NullHandler())  # said here in plain words
    logging.getLogger("talkies").propagate = False
    for ending in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(ending, closed)

    if args.generated:
        device = "generated sound"
    else:
        device = args.device or chosen_microphone()
        explain(device)
    with tempfile.TemporaryDirectory(prefix="talkies-check-") as work:
        path = Path(work, "check.wav")
        if args.recorder == "native":
            print("Preparing...", flush=True)
            helper = build(Path(work), generated=args.generated)
            mic.ready = lambda: helper
        recorder = RECORDERS[args.recorder](AudioConfig(microphone=device))
        try:
            clock = record(recorder, path, args.seconds)
        except AudioError as exc:
            refused = isinstance(exc, mic.MicrophoneRefused) or getattr(recorder, "refusal", None)
            print(f"\nNothing was recorded. {REFUSED if refused else exc}")
            return 1
        code = report(recorder, path, clock)
    print("The recording has been deleted.")
    return code


if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        code = 130
        print("\nStopped. The recording has been deleted.")
    sys.exit(code)
