"""What the user typed to look for something in History, taken apart.

People remember two words and roughly when, not a sentence. So every word has to be there, in any
order and anywhere in the item: "launch priya" finds the meeting with Priya in which the launch
was talked about. Quotes keep words together, and a minus leaves out what has the word.

A few filters can be typed too: ``in:slack`` (the app, or a folder), ``with:priya`` (who was in a
meeting), ``before:``, ``after:`` and ``on:`` with a day. A day can be 2026-12-24, 2026-12,
today, yesterday, a weekday (the last one) or a month (the last one). One that can't be read as a
filter is looked for as it is written: "error in: parser" is what somebody said.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .fold import fold

# A quoted phrase or a run without spaces, either with a minus or a filter's name before it.
_PIECE = re.compile(
    r"""(?P<minus>-)?(?:(?P<name>in|with|before|after|on):)?(?:"(?P<quoted>[^"]*)"?|(?P<bare>\S+))""",
    re.IGNORECASE | re.VERBOSE,
)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)  # fmt: skip
MAX_WORDS = 12  # a pasted page is no search, and each word is looked for in all of History


@dataclass(frozen=True)
class Looking:
    words: tuple[str, ...] = ()  # each has to be there: a word, or a phrase that was in quotes
    without: tuple[str, ...] = ()
    places: tuple[str, ...] = ()  # an app or a folder
    people: tuple[str, ...] = ()
    since: date | None = None  # from the start of this day
    until: date | None = None  # to the end of the day before this one

    def __bool__(self) -> bool:
        return self != Looking()

    @property
    def filtered(self) -> bool:
        return bool(self.places or self.people or self.since or self.until)


def looking(typed: str, *, today: date | None = None) -> Looking:
    """``typed`` taken apart. Nothing in it that can be looked for: a Looking that is false."""

    today = today or datetime.now().astimezone().date()
    words: list[str] = []
    without: list[str] = []
    places: list[str] = []
    people: list[str] = []
    since: date | None = None
    until: date | None = None
    for piece in _PIECE.finditer(typed):
        name = (piece["name"] or "").lower()
        quoted = piece["quoted"] is not None
        said = " ".join((piece["quoted"] if quoted else piece["bare"]).split())
        whole = piece.group().strip('"') if not quoted else said
        if name in {"before", "after", "on"} and not piece["minus"]:
            if days := day_or_month(said, today):
                first, end = days
                if name == "before":
                    until = min(until, first) if until else first
                elif name == "after":
                    since = max(since, end) if since else end
                else:
                    since, until = first, end
                continue
        elif name and said and not piece["minus"]:
            (places if name == "in" else people).append(said)
            continue
        elif piece["minus"] and not name and said and (quoted or said[0].isalnum()):
            without.append(said)
            continue
        if whole:
            words.append(whole)
    if not words and not (places or people or since or until) and without:
        # A minus alone leaves out nothing from nothing: "-5" is looked for as it is written.
        words, without = [f"-{word}" for word in without], []
    kept = tuple(dict.fromkeys(word for word in words if fold(word)))[:MAX_WORDS]
    if words and not kept:
        return Looking()
    return Looking(
        words=kept,
        without=tuple(dict.fromkeys(word for word in without if fold(word)))[:MAX_WORDS],
        places=tuple(places),
        people=tuple(people),
        since=since,
        until=until,
    )


def day_or_month(said: str, today: date) -> tuple[date, date] | None:
    """The first day of what ``said`` names, and the day after its last. None: not a day."""

    said = said.strip().lower()
    one = timedelta(days=1)
    if said == "today":
        return today, today + one
    if said == "yesterday":
        return today - one, today
    if len(said) >= 3:
        for number, name in enumerate(_WEEKDAYS):
            if name.startswith(said):
                day = today - timedelta(days=(today.weekday() - number) % 7)
                return day, day + one
        for number, name in enumerate(_MONTHS, start=1):
            if name.startswith(said):
                return _month(today.year - (number > today.month), number)
    if found := re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", said):
        year, month, day = (int(part) if part else 0 for part in found.groups())
        try:
            if day:
                first = date(year, month, day)
                return first, first + one
            return _month(year, month) if month else (date(year, 1, 1), date(year + 1, 1, 1))
        except (ValueError, OverflowError):
            return None
    return None


def _month(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year + month // 12, month % 12 + 1, 1)
