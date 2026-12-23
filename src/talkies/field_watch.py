"""Learning from fixes made where a dictation was pasted: the text field itself.

Correcting a dictation in History already suggests dictionary entries (text.learn_corrections).
Most people fix it where it landed instead: in the message, the email, the terminal. After a
paste Talkies reads that field again each second (macOS Accessibility, AT-SPI on Linux), finds
the dictation in it between the text that was around it, and compares the two. A word fixed by
hand is offered as a dictionary entry, for the user to add or not.

In a terminal the field is the whole screen. A coding agent's input box breaks the dictation over
lines and draws a frame around it, so both are read without line breaks and frames. Once the
message is sent it is gone from there: what counts is how it stood the second before.

Only the dictation is compared. The rest of the field is read to find it, in memory, and never
kept, logged or sent; nor is the edited dictation. Password fields are never read. The watch
ends after a minute, when the dictation is no longer there, when the focus moves, or when the
next dictation starts.

This module needs only the standard library: the Linux helper (linux_context.py, run by the
system Python for AT-SPI) imports it too.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Protocol

ANCHOR = 40  # characters each side of the dictation that find it again
WATCH_SECONDS = 60.0  # after a paste, at most
POLL = 1.0  # how often the field is read: a fix is often sent a second or two later
SETTLE = 0.4  # for the paste to land before the field is read the first time
GONE = 2  # looks in a row without the dictation: it was sent, or cleared

# Line breaks, and the lines and blocks that programs in a terminal draw around their input.
_FRAME = re.compile(r"[\s\u2500-\u259f]+")


@dataclass(frozen=True, slots=True)
class Anchor:
    """Where a dictation sits in a field: the text just before and after it."""

    before: str
    after: str
    start: int
    length: int


def flat(value: str) -> str:
    """The text on one line, without a terminal program's frames."""

    return _FRAME.sub(" ", value)


def locate(value: str, pasted: str, cursor: int | None = None) -> Anchor | None:
    """The pasted text in the field's ``value``: the copy ending nearest the cursor (just after
    a paste, the cursor is at its end). None when it isn't there (the app changed it as it
    went in, or the field isn't the one pasted into)."""

    if not pasted or not value:
        return None
    starts = []
    at = value.find(pasted)
    while at >= 0:
        starts.append(at)
        at = value.find(pasted, at + 1)
    if not starts:
        return None
    end = len(value) if cursor is None else cursor
    start = min(starts, key=lambda s: abs(s + len(pasted) - end))
    return Anchor(
        before=value[max(0, start - ANCHOR) : start],
        after=value[start + len(pasted) : start + len(pasted) + ANCHOR],
        start=start,
        length=len(pasted),
    )


def edited_region(value: str, anchor: Anchor) -> str | None:
    """What stands between the dictation's neighbours now: the dictation as the user left it.

    None when its neighbours are gone (the field was cleared, sent, or rewritten around it), or
    when what lies between has grown out of all proportion: that is new writing, not a fix.
    """

    if anchor.before:
        found = [i for i in _all(value, anchor.before)]
        if not found:
            return None
        begin = min(found, key=lambda i: abs(i + len(anchor.before) - anchor.start))
        begin += len(anchor.before)
    else:
        begin = 0
    if anchor.after:
        end = value.find(anchor.after, begin)
        if end < 0:
            return None
    else:
        end = len(value)
    region = value[begin:end]
    if len(region) > 2 * anchor.length + 200:
        return None
    return region


def _all(value: str, piece: str) -> list[int]:
    found = []
    at = value.find(piece)
    while at >= 0:
        found.append(at)
        at = value.find(piece, at + 1)
    return found


class Field(Protocol):
    """The text field a dictation was pasted into (macOS AX or AT-SPI)."""

    def read(self) -> str | None:
        """Its whole text now; None when it can't be read (or is a password field)."""

    def cursor(self) -> int | None:
        """The cursor's offset in its text, if the app says."""

    def focused(self) -> bool:
        """Whether it still has the keyboard focus."""


def as_left(pasted: str, region: str) -> str | None:
    """The dictation as it stands in ``region``, without what was typed after it. None when the
    region is something else: the dictation was sent or cleared, and this is what came there."""

    old, new = pasted.split(), region.split()
    if not old or not new:
        return None
    steps = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    same = sum(i2 - i1 for tag, i1, i2, _, _ in steps if tag == "equal")
    if len(old) - same > max(3, 0.4 * len(old)):
        return None
    if not same and SequenceMatcher(None, "".join(old), "".join(new)).ratio() < 0.5:
        return None
    tag, i1, i2, j1, j2 = steps[-1]
    if tag == "insert":
        new = new[:j1]
    elif tag == "replace":  # the last word was fixed, and more was typed after it
        new = new[: min(j2, j1 + i2 - i1 + 1)]
    return " ".join(new)


# How a watch ended, for the log: never the words.
UNREADABLE = "the field can't be read"
NOT_THERE = "the dictation isn't in the field as it was pasted"
UNCHANGED = "left as it was"
CHANGED = "changed"


def watch(
    field: Field,
    pasted: str,
    on_region: Callable[[str], None],
    stop: threading.Event,
    *,
    seconds: float = WATCH_SECONDS,
    poll: float = POLL,
    settle: float = SETTLE,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Find ``pasted`` in ``field``, then hand ``on_region`` the dictation as the user left it: once
    a change has stood for two looks, so never a word half typed, and at the end as it was last
    seen. Ends when it is gone from the field, the focus leaves, ``stop`` is set or the time is
    up, and returns how."""

    if stop.wait(settle):
        return UNCHANGED
    value, cursor = field.read(), field.cursor()
    if value is None:
        return UNREADABLE
    dictated = flat(pasted).strip()
    at = None if cursor is None else len(flat(value[:cursor]))
    anchor = locate(flat(value), dictated, at)
    if anchor is None:
        return NOT_THERE
    began = clock()
    reported = seen = dictated  # what was handed on last, and how the dictation stood last
    missing = 0
    while True:
        stopped = stop.wait(poll)
        over = stopped or not field.focused() or clock() - began >= seconds
        region = edited_region(flat(field.read() or ""), anchor)
        now = as_left(dictated, region) if region is not None else None
        missing = 0 if now is not None else missing + 1
        over = over or missing >= GONE
        if now is not None:
            stood, seen = now == seen, now
        if seen != reported and (over or (now is not None and stood)):
            reported = seen
            on_region(seen)
        if over:
            return UNCHANGED if reported == dictated else CHANGED
