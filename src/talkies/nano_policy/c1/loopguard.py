"""Decoder-loop check for one recognized chunk (Run 11; protocol nano-follow-up.md).

Ported from Run 11's harness/loopguard.py (candidate nano-full-c1) with the algorithm unchanged:
only the imports, the data file's place (beside this file) and the line layout differ.

check(text, seconds, cfg) -> None if the chunk looks like speech, else a dict naming the trigger.
Words are compared casefolded with punctuation dropped (talkies.benchmark._tokens).

T1 one word repeated back to back at least cfg["word_run"] times (b b b b ...)
T2 a phrase of 2-8 words repeated back to back at least cfg["phrase_reps"] times, covering at least
   cfg["phrase_words"] words (thank you thank you ... as a loop, not a short real repetition)
T3 more than cfg["chars_per_s"] characters per second of audio once the chunk has at least
   cfg["min_chars"] characters (a loop writes far faster than anyone talks)
T4 one written token of cfg["long_token"]+ characters made of a unit of at most 4 characters
   repeated (bbbbbbbb..., hahahaha...)

Thresholds live in loopguard.json, set on development audio and frozen before evaluation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

CFG_PATH = Path(__file__).resolve().parent / "loopguard.json"


def words(text: str) -> list[str]:
    from ...benchmark import _tokens

    return _tokens(text or "", "word")


def stats(text: str, seconds: float) -> dict:
    w = words(text)
    run = best = 1 if w else 0
    for a, b in zip(w, w[1:], strict=False):
        run = run + 1 if a == b else 1
        best = max(best, run)
    phrase = (0, 0, 0)  # (reps, n, words covered)
    for n in range(2, 9):
        i = 0
        while i + 2 * n <= len(w):
            reps = 1
            while w[i + reps * n : i + (reps + 1) * n] == w[i : i + n]:
                reps += 1
            if reps > 1 and reps * n > phrase[2]:
                phrase = (reps, n, reps * n)
            i += max(1, (reps - 1) * n) if reps > 1 else 1
    long_tok = max(
        (len(t) for t in re.findall(r"\S+", text or "") if re.fullmatch(r"(.{1,4}?)\1+\W*", t)),
        default=0,
    )
    return {
        "words": len(w),
        "word_run": best,
        "phrase_reps": phrase[0],
        "phrase_n": phrase[1],
        "phrase_words": phrase[2],
        "chars": len(text or ""),
        "chars_per_s": len(text or "") / seconds if seconds > 0 else 0.0,
        "long_token": long_tok,
    }


def load_cfg() -> dict:
    return json.loads(CFG_PATH.read_text())["thresholds"]


def check(text: str, seconds: float, cfg: dict | None = None) -> dict | None:
    cfg = cfg or load_cfg()
    s = stats(text, seconds)
    why = []
    if s["word_run"] >= cfg["word_run"]:
        why.append("T1")
    if s["phrase_reps"] >= cfg["phrase_reps"] and s["phrase_words"] >= cfg["phrase_words"]:
        why.append("T2")
    if s["chars"] >= cfg["min_chars"] and s["chars_per_s"] > cfg["chars_per_s"]:
        why.append("T3")
    if s["long_token"] >= cfg["long_token"]:
        why.append("T4")
    return {"triggers": why, **s} if why else None
