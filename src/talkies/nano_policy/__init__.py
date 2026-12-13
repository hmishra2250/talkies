"""The text policy Cohere Transcribe 2 Nano's pieces go through (experimental; see nano.py).

For each piece Nano transcribes: ``check`` looks for a decoder loop (a piece that fires is
transcribed again by Parakeet v3), then ``format_text`` restores spellings and digits.

The policy is swappable: each one lives in a folder of its own (c1/: its code, thresholds and
dictionary), and this module picks the one in use. A revised policy (c2) goes in beside c1 and is
chosen here; nano.py only calls ``check`` and ``format_text`` and records ``NAME``.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from .c1 import loopguard as _loopguard
from .c1 import nano_format as _format

NAME = "c1"


@cache
def thresholds() -> dict[str, Any]:
    """The loop check's frozen thresholds (read once)."""

    return _loopguard.load_cfg()


def check(text: str, seconds: float) -> dict[str, Any] | None:
    """None when the piece's text looks like speech; else why it looks like a decoder loop:
    {"triggers": ["T1", ...], and counts (words, word_run, chars, ...)}, never the text."""

    return _loopguard.check(text, seconds, thresholds())


def format_text(text: str) -> tuple[str, list[dict[str, Any]]]:
    """The piece's text with the policy's spellings and digits, and each change made (the rule,
    the span before and after, and where: callers keep only the rules)."""

    return _format.format_text(text)
