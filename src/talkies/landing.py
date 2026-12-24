"""Where a dictation lands: the field it started in, an app it names, or held until you say.

finishing.py calls these at the one place that decides where text goes. A dictation follows the
keyboard into whatever is in front, unless Settings says otherwise (``behavior.paste_where``):

- "follow": pasted where the keyboard is when it is ready.
- "ask": pasted only while the keyboard is still in the field it started in. Otherwise nothing
  is pasted and the pill asks: here, or back there.
- "return": as "ask", but Talkies first goes back to that field by itself, when it is one that
  can be told from another, and pastes once it has seen that it is there.

A dictation that wasn't pasted is ``Held``: saved in History, and pasted once at most.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import Future
from concurrent.futures import TimeoutError as NotReady
from dataclasses import dataclass
from threading import Thread
from typing import Any

from . import apps, cursor_fit, place, voice_route
from .injector import Destination, FocusChanged, NotWhereStarted, TextInjector

LOG = logging.getLogger(__name__)

FOLLOW, ASK, RETURN = "follow", "ask", "return"
START_SECONDS = 1.0  # what the paste waits for the start's field, if that is still being read
CANCELLED_PILL_MS = 4_000  # how long a cancelled dictation offers Undo
CANCELLED_LONG_PILL_MS = 8_000  # and one of more than LONG_SECONDS: there is more to regret
LONG_SECONDS = 30.0
HELD_PILL_MS = 60_000  # then the pill goes; the words stay in History
FIRST_WORDS = 40  # characters of them on the pill, cut at a word


# ---- the field it started in ---------------------------------------------------------------------


def unread(target: str | None) -> Future[Destination]:
    """The field when looking at it failed: not known, which isn't the same as not looked at."""

    found: Future[Destination] = Future()
    found.set_result(Destination(target))
    return found


def note_start(injector: TextInjector, target: str | None) -> Future[Destination]:
    """Read the field the keyboard is in, on a thread of its own: the recording doesn't wait."""

    found: Future[Destination] = Future()

    def read() -> None:
        try:
            found.set_result(injector.capture_place(target))
        except Exception:  # noqa: BLE001 - not known, which place.UNKNOWN then says
            LOG.debug("The field dictated into could not be read", exc_info=True)
            found.set_result(Destination(target))

    Thread(target=read, name="talkies-place", daemon=True).start()
    return found


def started(place_read: Future[Destination] | None, target: str | None) -> Destination:
    """The field read by note_start, or only the app when it wasn't read in time."""

    if place_read is not None:
        try:
            return place_read.result(timeout=START_SECONDS)
        except NotReady:
            LOG.info("The field dictated into was not read in time")
    return Destination(target)


def recognisable(injector: TextInjector, start: Destination | None) -> bool:
    """Whether going back to ``start`` could ever be verified: read again as it was, it has to
    count as the same field. Otherwise Talkies doesn't move the keyboard to find out."""

    return start is not None and injector.same_place(start, start) == place.SAME


# ---- pasting -------------------------------------------------------------------------------------


def paste_where_started(
    injector: TextInjector, text: str, start: Destination, *, submit: bool, back: bool
) -> bool:
    """TextInjector.inject, only in ``start``; with ``back``, after going back there. Raises
    NotWhereStarted with nothing pasted, and the keyboard where the user had it."""

    def paste() -> bool:
        return injector.inject(
            text, paste=True, target_window_id=start.target, submit=submit, only_in=start
        )

    try:
        return paste()
    except NotWhereStarted:
        if not back or not recognisable(injector, start):
            raise
    front = injector.capture_target()
    found = injector.go_back(start)
    if found == place.SAME:
        return paste()
    if front:
        apps.bring_forward(front, injector.capture_target)
    raise NotWhereStarted(found)


def paste_into_app(
    injector: TextInjector, text: str, target: str, *, submit: bool, strict: bool
) -> bool:
    """Bring the app ``target`` to the front and paste there; NotWhereStarted, with nothing
    pasted, when it doesn't come or the keyboard isn't in something that takes text. An app
    that shows no field is pasted into, being the one named, unless ``strict``."""

    if not apps.bring_forward(target, injector.capture_target):
        raise NotWhereStarted(place.MOVED)
    found = injector.capture_place(target)
    if not (found.writable or found.terminal) and (strict or found.field is not None):
        raise NotWhereStarted(place.UNKNOWN)
    try:
        return injector.inject(
            text, paste=True, target_window_id=target, submit=submit, same_target=True
        )
    except NotWhereStarted:
        raise
    except FocusChanged as exc:  # another app came forward before the paste key
        raise NotWhereStarted(place.MOVED) from exc


def fitted(
    injector: TextInjector,
    text: str,
    target: str | None,
    keep: list[str],
    *,
    followed: bool = False,
) -> str:
    """``text`` as it reads where the cursor is in ``target`` (cursor_fit); as it is when the
    field can't be read, and in a terminal. ``followed``: by more of what is pasted, so only its
    beginning meets the text there."""

    around = injector.around_cursor(target)
    if not around:
        return text
    return cursor_fit.fit(text, around[0], "" if followed else around[1], keep=keep)


# ---- "Type in Slack, ..." ------------------------------------------------------------------------


def aliases(line: str) -> dict[str, str]:
    """Settings' names for apps: "editor = Visual Studio Code, chat = Slack"."""

    pairs = (part.partition("=") for part in re.split(r"[,;\n]", line))
    return {said.strip(): app.strip() for said, _, app in pairs if said.strip() and app.strip()}


@dataclass(frozen=True, slots=True)
class Named:
    """The running app a dictation asked for, and the words that go there."""

    app: str
    target: str
    text: str


def named_app(heard: str, names: str) -> Named | voice_route.Ambiguous | None:
    """The app ``heard`` asks to be typed in. The apps running are listed only for a dictation
    that begins like that."""

    if not voice_route.asks(heard) or not apps.available():
        return None
    running = apps.running()
    found = voice_route.route(heard, running, aliases(names))
    if not isinstance(found, voice_route.Route):
        return found
    text = found.text
    if voice_route.is_terminal(found.app):
        text = voice_route.as_command(text)
    return Named(found.app, running[found.app], text)


# ---- held ----------------------------------------------------------------------------------------


@dataclass(slots=True)
class Held:
    """A dictation saved but not pasted, waiting for the user to say where."""

    transcript_id: int | None  # None: History couldn't be written
    text: str
    start: Destination | None  # where it belongs: the field it began in, or the app it named
    verdict: str  # place.MOVED or UNKNOWN
    app: str | None = None
    named: bool = False  # ``start`` is only the app it was said for ("Type in Slack, ...")
    copied: bool = False  # not in History, and left on the clipboard instead
    words_missing: bool = False  # some may be, which is said once it is pasted
    cancelled: bool = False  # by Esc or the pill: only its Undo pastes it
    look: bool = False  # it waits to be looked over first (look_over.py)

    @property
    def is_kept(self) -> str:
        """Where the words are when they aren't pasted, for the pill."""

        if self.transcript_id is not None:
            return "Saved in history"
        return "Left on the clipboard" if self.copied else "Not in History"

    @property
    def can_return(self) -> bool:
        return self.start is not None and bool(self.start.target) and apps.available()


def first_words(text: str, limit: int = FIRST_WORDS) -> str:
    words = " ".join(text.split())
    if len(words) <= limit:
        return words
    cut = words[: limit + 1].rsplit(" ", 1)[0]
    return (cut if len(cut) <= limit else words[:limit]).rstrip(",;:.") + "…"


def cancelled_pill(spoke_seconds: float) -> dict[str, Any]:
    """The pill of a cancelled dictation, with the way back for a slip of the finger."""

    long = spoke_seconds > LONG_SECONDS
    return {
        "kind": "quiet",
        "message": "Cancelled",
        "action": "bring_back",
        "auto_hide_ms": CANCELLED_LONG_PILL_MS if long else CANCELLED_PILL_MS,
    }


def held_pill(held: Held, *, can_return: bool | None = None) -> dict[str, Any]:
    """The pill that asks where a held dictation goes."""

    back = held.can_return if can_return is None else can_return
    return {
        "kind": "held",
        "message": f"“{first_words(held.text)}”",
        "detail": "You moved" if held.verdict == place.MOVED else "Couldn’t check the field",
        "action": "paste_here",
        "second_action": "paste_back" if back else "",
        "auto_hide_ms": HELD_PILL_MS,
    }


def paste_held(injector: TextInjector, held: Held, *, back: bool) -> None:
    """Paste a held dictation where the keyboard is now, or (``back``) in the field it belongs
    to, once that is seen to be in front: NotWhereStarted when it isn't, with nothing pasted."""

    if not back or held.start is None:
        injector.inject(held.text, paste=True, target_window_id=injector.capture_target())
        return
    if held.named:
        paste_into_app(injector, held.text, str(held.start.target), submit=False, strict=False)
        return
    found = injector.go_back(held.start)
    if found != place.SAME:
        raise NotWhereStarted(found)
    injector.inject(held.text, paste=True, target_window_id=held.start.target, only_in=held.start)
