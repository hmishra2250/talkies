"""Have an installed Talkies fetch a speech model and write down two known sentences.

    python3 scripts/hears.py tests/data/speech parakeet-tdt-0.6b-v3 talkies

What follows the model is the command that starts Talkies. A package can install and answer and
still fail to hear if a library is missing or a model no longer loads. Both sentences are
transcribed offline so that no other model is fetched in place of one that doesn't load.
Whisper small.en can hear "to where the" as "toward a". Check a second speaker too and
require at most three edits across 31 words, so a short phrase alone can't decide the release.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

SENTENCES = ("5764-299665-0027", "2300-131720-0040")
WRONG = 3


def words(text: str) -> list[str]:
    return re.sub(r"[^\w' ]+", " ", text.casefold()).split()


def errors(said: list[str], heard: list[str]) -> int:
    """Words put in, left out or changed."""

    row = list(range(len(heard) + 1))
    for at, one in enumerate(said, 1):
        before, row = row, [at]
        for to, other in enumerate(heard, 1):
            row.append(min(before[to] + 1, row[-1] + 1, before[to - 1] + (one != other)))
    return row[-1]


def spoken(speech: Path) -> dict[str, str]:
    """What is said in each recording of the folder."""

    lines = (speech / "said.txt").read_text(encoding="utf-8").splitlines()
    return dict(line.split(" ", 1) for line in lines)


def main(speech: str, model: str, *talkies: str) -> int:
    started = time.monotonic()
    subprocess.run([*talkies, "download-model", model], check=True)
    fetched = time.monotonic()
    references = spoken(Path(speech))
    wrong = 0
    for name in SENTENCES:
        done = subprocess.run(
            [*talkies, "transcribe", "--model", model, str(Path(speech, f"{name}.flac"))],
            env={**os.environ, "HF_HUB_OFFLINE": "1"},
            stdout=subprocess.PIPE,
            encoding="utf-8",
            check=True,
        )
        heard = done.stdout.strip()
        missed = errors(words(references[name]), words(heard))
        print(f"{name}: {missed} words wrong: {heard}")
        wrong += missed
    print(
        f"{model}: {fetched - started:.0f} s to fetch, {time.monotonic() - fetched:.0f} s to "
        f"load and hear, {wrong} words wrong in total"
    )
    return int(wrong > WRONG)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
