"""Have Parakeet v3 transcribe eight public sentences, as Talkies does on Linux.

    uv run talkies download-model parakeet-tdt-0.6b-v3
    uv run python scripts/check-linux-speech.py

With an empty cache this is what somebody new to Talkies goes through: the model is fetched, loads
and hears. The tests never do that, so nobody noticed when the model could no longer be downloaded.
Fails when a sentence comes out empty, or more than one word in twenty is wrong.
"""

from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

from hears import errors, spoken, words

from talkies.config import TranscriptionConfig
from talkies.parakeet import ParakeetTranscriber

SPEECH = Path(__file__).resolve().parent.parent / "tests/data/speech"
MODEL = "parakeet-tdt-0.6b-v3"
WRONG = 0.05


def main() -> int:
    transcriber = ParakeetTranscriber(replace(TranscriptionConfig(), model=MODEL, offline=True))
    transcriber.load()
    wrong = total = empty = 0
    for name, said in spoken(SPEECH).items():
        started = time.perf_counter()
        heard, _about = transcriber.transcribe(SPEECH / f"{name}.flac")
        missed = errors(words(said), words(heard))
        wrong, total = wrong + missed, total + len(words(said))
        empty += not words(heard)
        print(f"{missed:2} wrong, {time.perf_counter() - started:4.1f} s  {heard}")
    print(f"{wrong} of {total} words wrong, {empty} sentences empty ({transcriber.backend})")
    return int(empty > 0 or wrong > WRONG * total)


if __name__ == "__main__":
    sys.exit(main())
