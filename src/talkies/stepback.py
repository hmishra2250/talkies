"""Stepping back through what was said: the paste-last shortcut, pressed again while it is held.

⌃⌘V let go pastes the last dictation. With ⌃ and ⌘ kept down, each further V shows one before it
on a card where the pill is, ⇧V one after it, as ⌘Tab goes through apps; letting go pastes the one
shown, and Esc leaves without pasting. Nothing is pasted while a key of the shortcut is down, or
the app would get ⌃⌘V rather than ⌘V.

Here are the keys (``Chord``, on the Mac's event tap), what the service does with them
(``StepBack``) and what is on the card and where (``lay_out``). macos_recall.py draws it. Elsewhere
the shortcut is the desktop's, which doesn't say when its keys are let go, and pastes the last one
at once.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .question_card import Measure, wrap

LOG = logging.getLogger(__name__)

AT_MOST = 9
WITHIN = timedelta(hours=24)
PRIVATE = "Private dictation"
LANDED_SECONDS = 0.8  # a private one stopped at for this long shows its words
SHOWN_CHARACTERS = 400  # of a text: more than two lines hold, and no more than a pill needs

# The commands the keys become. The first press and its release are "paste_last", as ever.
PASTE_LAST = "paste_last"
BACK, FORWARD = "recall_back", "recall_forward"
PASTE, LEAVE = "recall_paste", "recall_leave"
COMMANDS = frozenset({BACK, FORWARD, PASTE, LEAVE})


class Chord:
    """The shortcut's keys as the event tap hears them. Each call returns the command to send, or
    "". Not thread-safe: only the tap's thread has it."""

    def __init__(self) -> None:
        self.down = False  # from the first press until its modifiers are all let go
        self.stepped = False

    def press(self, *, forward: bool = False) -> str:
        """The shortcut's letter went down with its modifiers (``forward``: and Shift)."""

        if not self.down:
            self.down, self.stepped = True, False
            return ""
        self.stepped = True
        return FORWARD if forward else BACK

    def let_go(self) -> str:
        """None of its modifiers is down any more."""

        if not self.down:
            return ""
        self.down = False
        return PASTE if self.stepped else PASTE_LAST

    def leave(self) -> str:
        """Esc: nothing is pasted, now or when the keys are let go."""

        if not self.down:
            return ""
        self.down = False
        return LEAVE if self.stepped else ""


# ---- the service's part --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Said:
    """One dictation to step to."""

    id: int
    text: str
    where: str  # "Slack, 18:46"
    private: bool


class StepBack:
    """The dictations being stepped through, from the first step until one is pasted or left.
    Called on the key listener's worker, one after another; the timer is another thread."""

    def __init__(
        self,
        rows: Callable[[datetime, int], list[dict[str, Any]]],
        show: Callable[[dict[str, Any] | None], None],
        *,
        is_private: Callable[[dict[str, Any]], bool],
        landed_seconds: float = LANDED_SECONDS,
    ) -> None:
        self._rows, self._show, self._is_private = rows, show, is_private
        self._landed_seconds = landed_seconds
        self._lock = threading.Lock()
        self._said: list[Said] = []
        self._at = 0
        self._landed: threading.Timer | None = None

    def step(self, by: int, now: datetime | None = None) -> dict[str, Any]:
        """Show the one ``by`` further back (or, less than 0, forward); round at the ends."""

        with self._lock:
            if not self._said:
                now = now or datetime.now().astimezone()
                self._said = [
                    Said(
                        id=int(row["id"]),
                        text=str(row["text"]),
                        where=whereabouts(row, now),
                        private=self._is_private(row),
                    )
                    for row in self._rows(now - WITHIN, AT_MOST)
                ]
                self._at = 0
            if not self._said:
                raise ValueError("No dictation to paste yet")
            self._at = (self._at + by) % len(self._said)
            self._put_up(words=False)
            return {"ok": True, "transcript_id": self._said[self._at].id, "at": self._at + 1}

    def take(self) -> Said | None:
        """The one shown, which is being pasted, and the card put away. None: nothing was."""

        with self._lock:
            shown = self._said[self._at] if self._said else None
            self._put_away()
            return shown

    def leave(self) -> None:
        with self._lock:
            self._put_away()

    def _put_up(self, *, words: bool) -> None:
        if self._landed is not None:
            self._landed.cancel()
            self._landed = None
        said = self._said[self._at]
        hidden = said.private and not words
        self._show(
            {
                "kind": "recall",
                "message": PRIVATE if hidden else " ".join(said.text.split())[:SHOWN_CHARACTERS],
                "detail": " · ".join(
                    part for part in (said.where, f"{self._at + 1} of {len(self._said)}") if part
                ),
            }
        )
        if hidden:
            timer = threading.Timer(self._landed_seconds, self._landed_on, (said,))
            timer.daemon = True
            self._landed = timer
            timer.start()

    def _landed_on(self, said: Said) -> None:
        """Stopped at a private one, rather than passing it: now its words are wanted."""

        with self._lock:
            if self._said and self._said[self._at] is said:
                self._put_up(words=True)

    def _put_away(self) -> None:
        if self._landed is not None:
            self._landed.cancel()
            self._landed = None
        if self._said:
            self._said = []
            self._show(None)


def whereabouts(row: dict[str, Any], now: datetime) -> str:
    """ "Slack, 18:46": the app it was said into, when that is known, and when."""

    app = str(row.get("app_name") or "").strip()
    try:
        then = datetime.fromisoformat(str(row.get("created_at"))).astimezone(now.tzinfo)
    except ValueError:
        return app
    time = then.strftime("%H:%M")
    days = (now.date() - then.date()).days
    if days == 1:
        time = f"yesterday {time}"
    elif days:
        time = f"{then.day} {then.strftime('%b')}, {time}"
    return f"{app}, {time}" if app else time[0].upper() + time[1:]


# ---- the card ------------------------------------------------------------------------------------

LINES = 2
HOW = "Let go to paste, Esc to leave"


@dataclass(frozen=True, slots=True)
class Card:
    text: str
    foot: str  # "Slack, 18:46 · 2 of 9"
    how: str = HOW

    @property
    def spoken(self) -> str:
        return f"{self.text[:80]}. {self.foot}"


def card(state: dict[str, Any]) -> Card | None:
    """What a normalised overlay state puts on the card; None when it is another's."""

    if state.get("kind") != "recall" or state.get("status") == "hidden":
        return None
    return Card(text=str(state.get("message") or ""), foot=str(state.get("detail") or ""))


@dataclass(frozen=True, slots=True)
class Laid:
    lines: tuple[str, ...]  # of the text, at most LINES
    foot: str
    how: str  # "" when there is no room beside the foot


def lay_out(
    card: Card, room: float, gap: float, *, measure_text: Measure, measure_quiet: Measure
) -> Laid:
    """The card is as wide and as tall for one word as for a hundred, so that it holds still
    under a hand that is stepping through them; only what is on it changes."""

    how = card.how
    beside = room - gap - measure_quiet(how)
    if measure_quiet(card.foot) > beside:
        how, beside = "", room
    foot = wrap(card.foot, beside, measure_quiet, 1)
    return Laid(
        lines=tuple(wrap(card.text, room, measure_text, LINES)),
        foot=foot[0] if foot else "",
        how=how,
    )
