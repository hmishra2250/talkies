"""Learning from fixes made where a dictation was pasted: the text field itself.

Correcting a dictation in History already suggests dictionary entries (text.learn_corrections).
Most people fix it where it landed instead: in the message, the email, the document. A few
seconds after a paste, and again when the focus leaves that field, Talkies reads the field once
more (macOS Accessibility, AT-SPI on Linux), finds the dictation in it between the text that was
around it, and compares the two. A word fixed by hand is offered as a dictionary entry, for the
user to add or not.

Only the dictation is compared. The rest of the field is read to find it, in memory, and never
kept, logged or sent; nor is the edited dictation. Password fields are never read. The watch
ends after a minute, when the focus moves, or when the next dictation starts.

This module needs only the standard library: the Linux helper (linux_context.py, run by the
system Python for AT-SPI) imports it too.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

ANCHOR = 40  # characters each side of the dictation that find it again
WATCH_SECONDS = 60.0  # after a paste, at most
FIRST_LOOK = 4.0  # seconds after the paste: a quick fix is seen even if the focus stays
POLL = 1.0  # how often the focus is checked
SETTLE = 0.4  # for the paste to land before the field is read the first time


@dataclass(frozen=True, slots=True)
class Anchor:
    """Where a dictation sits in a field: the text just before and after it."""

    before: str
    after: str
    start: int
    length: int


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


def watch(
    field: Field,
    pasted: str,
    on_region: Callable[[str], None],
    stop: threading.Event,
    *,
    seconds: float = WATCH_SECONDS,
    first_look: float = FIRST_LOOK,
    poll: float = POLL,
    settle: float = SETTLE,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Find ``pasted`` in ``field``, then hand ``on_region`` the dictation as it stands a few
    seconds later, when the focus leaves the field, when ``stop`` is set, and at the end, each
    time it has changed. Returns when there is nothing more to watch."""

    if stop.wait(settle):
        return
    value = field.read()
    anchor = locate(value or "", pasted, field.cursor())
    if anchor is None:
        return
    began = clock()
    last = pasted

    def look() -> None:
        nonlocal last
        region = edited_region(field.read() or "", anchor)
        if region is not None and region != last:
            last = region
            on_region(region)

    looked = False
    while True:
        stopped = stop.wait(poll)
        now = clock()
        gone = stopped or not field.focused() or now - began >= seconds
        if gone or (not looked and now - began >= first_look):
            look()
            looked = True
        if gone:
            return
