"""Whether the keyboard is still where a dictation started ("Only paste where I started").

Three answers, and only the first lets a paste through by itself:

- SAME: the window and a field that takes text were read both times, and they are the same.
- MOVED: something read both times is different: the app, the window, the field, what the field
  is called (a chat app keeps one box and renames it "Message #general"), or the tmux pane.
- UNKNOWN: they couldn't be told apart. Two tabs of a browser that shows no fields, a page whose
  title changed around the same field, a terminal with ssh in it. Never taken for a match.

The cursor's position isn't compared: moving it inside the field is not leaving.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .injector import Destination

SAME, MOVED, UNKNOWN = "same", "moved", "unknown"

# Terminal windows that hold one terminal each, without tabs: the window is the field, also
# where the app shows none. (X11 classes, folded.)
ONE_TERMINAL = frozenset({"xterm", "uxterm", "alacritty"})


def settled_title(title: str) -> str:
    """A title without what changes on its own: counts of unread messages, "edited" marks,
    spinners. "(3) general - Acme" and "* general - Acme" are one place."""

    title = re.sub(r"[(\[]\d+\+?[)\]]", " ", title)
    title = re.sub(r"\b(?:edited|modified|unsaved)\b", " ", title, flags=re.IGNORECASE)
    return " ".join(re.findall(r"\w+", title.casefold()))


def compare(
    start: Destination, now: Destination, same: Callable[[object, object], bool] | None = None
) -> str:
    """SAME, MOVED or UNKNOWN, from what was read of the two places. ``same`` compares the
    platform's window and field objects (equality without it)."""

    same = same or (lambda first, second: first == second)
    if not start.target or start.target != now.target:
        return MOVED if start.target and now.target else UNKNOWN
    for before, after, equal in (
        (start.window, now.window, same),
        (start.window_number, now.window_number, lambda a, b: a == b),
        (start.field, now.field, same),
        (start.label or None, now.label or None, lambda a, b: a == b),
        (start.inside, now.inside, lambda a, b: a == b),
    ):
        if before is not None and after is not None and not equal(before, after):
            return MOVED
    if start.terminal:
        # A terminal's title is whatever runs in it: a spinner, a folder. The panes inside it
        # are what tell two places apart, when they can be asked.
        if start.inside is None or now.inside is None:
            return UNKNOWN
        read = start.single or (start.field is not None and now.field is not None)
        return SAME if read else UNKNOWN
    if start.field is None or now.field is None or not (start.writable and now.writable):
        return UNKNOWN
    if settled_title(start.title) != settled_title(now.title):
        return UNKNOWN
    return SAME
