"""What the user typed to look for something in History, taken apart.

People remember two words and roughly when, not a sentence. So every word has to be there, in any
order and anywhere in the item: "launch priya" finds the meeting with Priya in which the launch
was talked about. Quotes keep words together, and a minus leaves out what has the word.

A few filters can be typed too: ``in:slack`` (the app, or a folder), ``with:priya`` (who was in a
meeting), ``before:``, ``after:`` and ``on:`` with a day. A day can be 2026-12-24, 2026-12,
today, yesterday, a weekday (the last one) or a month (the last one). One that can't be read as a
filter is looked for as it is written: "error in: parser" is what somebody said.

Nobody guesses that ``on:``. So a day written plainly, before or after the words, is understood too
(``by_day``): "pricing tuesday", "dec 22", "standup last week". Tuesday can also be a word somebody
said, so whoever searches looks for the words first, and for the day when nobody said them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from .fold import fold
from .terms import stem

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


def other_forms(looked: Looking) -> Looking | None:
    """The same search for other forms of its words: "pricing" finds the call about the price.
    None where none of them has another. A phrase in quotes is meant as it is written."""

    def begins(word: str) -> str:
        start = stem(fold(word)) if word.isascii() and word.isalpha() and len(word) > 4 else ""
        return start if len(start) > 3 and fold(word).startswith(start) else word

    words = tuple(begins(word) for word in looked.words)
    if all(fold(a) == fold(b) for a, b in zip(words, looked.words, strict=True)):
        return None
    return replace(looked, words=words)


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


_DAY_WORDS = (
    r"today|yesterday|(?:the )?day before yesterday|\d{1,2} days? ago"
    r"|(?:this|last) (?:week|month|year)"
    r"|\d{4}-\d{1,2}(?:-\d{1,2})?"
    r"|(?:last |this )?(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?"
    r"|(?:MONTH)\.?(?: \d{1,2}(?:st|nd|rd|th)?)?|\d{1,2}(?:st|nd|rd|th)? (?:of )?(?:MONTH)\.?"
).replace("MONTH", "|".join(f"{name[:3]}(?:{name[3:]})?" for name in _MONTHS) + "|sept")
_DAY_FIRST = re.compile(
    rf"(?:(?:on|from|in) )?(?P<day>{_DAY_WORDS})(?: (?P<rest>.+))?", re.IGNORECASE
)
_DAY_LAST = re.compile(rf"(?P<rest>.+?) (?:(?:on|from|in) )?(?P<day>{_DAY_WORDS})", re.IGNORECASE)


@dataclass(frozen=True)
class ByDay:
    """What was typed, read as words and a day."""

    looked: Looking
    typed: str  # the same with the filters written out: "pricing on:2026-12-22"
    name: str  # "Tuesday, December 22"


def by_day(typed: str, *, today: date | None = None) -> ByDay | None:
    """``typed`` with a day written plainly at its end or its beginning; None without one, and when
    a filter for days is there already."""

    today = today or datetime.now().astimezone().date()
    typed = " ".join(typed.split())
    if re.search(r"(?:^|\s)(?:on|before|after):", typed, re.IGNORECASE):
        return None
    alone = _DAY_FIRST.fullmatch(typed)
    found = alone if alone and not alone["rest"] else _DAY_LAST.fullmatch(typed) or alone
    days = _plain_days(found["day"], today) if found else None
    if not found or not days or days[0] > today:
        return None
    first, end = days
    one = timedelta(days=1)
    written = f"on:{first}" if end - first == one else f"after:{first - one} before:{end}"
    whole = f"{found['rest'] or ''} {written}".strip()
    looked = looking(whole, today=today)
    return ByDay(looked, whole, _named(first, end - one, today)) if looked else None


def _plain_days(said: str, today: date) -> tuple[date, date] | None:
    said = said.lower().rstrip(".")
    one = timedelta(days=1)
    if said.endswith("day before yesterday"):
        return today - 2 * one, today - one
    if ago := re.fullmatch(r"(\d+) days? ago", said):
        first = today - int(ago[1]) * one
        return first, first + one
    if span := re.fullmatch(r"(this|last) (week|month|year)", said):
        last = span[1] == "last"
        if span[2] == "week":
            monday = today - today.weekday() * one - (7 * one if last else 0 * one)
            return monday, monday + 7 * one
        if span[2] == "year":
            return date(today.year - last, 1, 1), date(today.year - last + 1, 1, 1)
        before = today.replace(day=1) - one if last else today
        return _month(before.year, before.month)
    said = re.sub(r"^(?:last|this) ", "", said)
    number = re.search(r"\b\d{1,2}(?=st|nd|rd|th|\b)", said)
    month = next((n for n, name in enumerate(_MONTHS, 1) if name[:3] in said), 0)
    if number and month and not re.match(r"\d{4}-", said):
        for year in (today.year, today.year - 1):
            try:
                first = date(year, month, int(number[0]))
            except ValueError:
                continue
            if first <= today:
                return first, first + one
        return None
    return day_or_month(re.sub(r"^sept$", "sep", said), today)


def _named(first: date, last: date, today: date) -> str:
    def one(day: date, *, weekday: bool = False) -> str:
        name = f"{_MONTHS[day.month - 1].capitalize()} {day.day}"
        name = f"{_WEEKDAYS[day.weekday()].capitalize()}, {name}" if weekday else name
        return name if day.year == today.year else f"{name}, {day.year}"

    if first == last:
        return one(first, weekday=True)
    if (first, last + timedelta(days=1)) == _month(first.year, first.month):
        month = _MONTHS[first.month - 1].capitalize()
        return month if first.year == today.year else f"{month} {first.year}"
    return f"{one(first)} to {one(last)}"


def _month(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year + month // 12, month % 12 + 1, 1)
