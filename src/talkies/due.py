"""The day a to-do is due, read from its own words: "Send Priya the numbers by Thursday".

A wrong day is worse than none, so this reads only what names one day and leaves the rest alone:

- The day counts from the one the meeting was held on, where this computer is. "By Thursday" said
  on a Thursday is a week later: nobody calls today by its name.
- Where people don't mean the same day by the same words, there is none. "Next Friday" on a
  Tuesday is three days away to some and ten to others; on a Friday it is one day to everybody.
  After midnight "tomorrow" is as unsure, so there a day has to be the same from both dates.
- A day in the words isn't always when it is due. "Thursday's numbers", "move it to Friday", "ask
  Bo whether it ships by Friday", "the call on Monday" say something else. Neither is one of two
  days ("Monday or Tuesday"), and two deadlines in one line are left to whoever reads it.

The user's own word goes before all of this: a day set or taken away in To-dos is kept with the
meeting (``due`` in its metadata, by the to-do's words, as ``ticked`` is). English, and the plain
forms of German ("bis Donnerstag", "bis Ende der Woche").
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

NIGHT = 4  # a meeting before this hour belongs, to those in it, to the day before
ROLLED = 200  # days: "by December 1", said on the 24th, isn't a date in eleven months
_ONE = timedelta(days=1)
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_FRIDAY, _SUNDAY = 4, 6
_NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

# Short names only as they are written with a capital: "sat", "sun", "may" and "march" are words.
_WD = (
    r"(?:(?i:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun)\b\.?)"
)
_MONTH = (
    r"(?:(?i:january|february|april|june|july|august|september|october|november|december)"
    r"|March|May|(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?)"
)
_NTH = r"\d{1,2}(?i:st|nd|rd|th)"
_DATE = (
    rf"(?:{_MONTH} (?:the )?\d{{1,2}}(?i:st|nd|rd|th)?\b"
    rf"|(?:the )?\d{{1,2}}(?i:st|nd|rd|th)?(?: of)? {_MONTH})"
    r"(?:,? \d{4}\b)?"
)
_END = r"(?i:(?:the )?(?:very )?end of)"
_DAY = "|".join(
    (
        r"(?P<iso>\d{4}-\d{2}-\d{2})\b",
        rf"(?i:next week)(?:,| on)? (?P<then>{_WD})",
        rf"(?:(?P<which>(?i:this coming|the coming|coming|this|next)) )?(?P<weekday>{_WD})"
        rf"(?:,? \(?(?P<dated>{_DATE}|the {_NTH}|{_NTH})\)?"
        r"|(?:,| of| in)? (?P<week>(?i:next|this) (?i:week)))?",
        rf"(?P<date>{_DATE})",
        rf"(?P<nth>the {_NTH})",
        rf"{_END} (?P<ended>{_MONTH})(?: (?P<ended_year>\d{{4}})\b)?",
        rf"(?P<end>{_END} (?i:the |this |next )?(?i:week|month|year)|EOW|EOM"
        r"|(?i:(?:the )?last day of (?:the |this |next )?month)"
        r"|(?i:(?:the )?(?:month|year)[- ]end))\b",
        r"(?P<rel>(?i:(?:the )?day after tomorrow|tomorrow|today|tonight"
        r"|this (?:morning|afternoon|evening)|EOD|COB"
        r"|(?:the )?(?:end|close) of (?:the |this )?(?:day|business)))\b",
        r"(?i:in|within) (?P<count>\d{1,2}|(?i:a|" + "|".join(_NUMBERS) + r"))"
        r" (?P<unit>(?i:day|week)s?)(?:'s?)?(?i: time)?\b",
        r"(?P<weekend>(?i:(?:this|the) weekend))\b",
        r"(?P<span>(?i:this|next) (?i:week))\b",
    )
)
_LEAD = (
    r"(?:(?P<by>(?i:by|no later than|not later than|due by|due on|due|deadline))"
    r"|(?P<before>(?i:before|ahead of|prior to|in time for))"
    r"|(?P<on>(?i:on|over|during)))\b:? (?i:at (?:the )?latest |latest |the latest )?"
)
# "by EOD Thursday", "by 3pm on Friday", "by the end of Monday", "first thing tomorrow"
_HOUR = (
    r"(?:(?:(?i:(?:the )?(?:end|close) of (?:the )?(?:day|business)|EOD|COB|noon|midday|lunch"
    r"|first thing)|\d{1,2}(?::\d\d)?(?: ?(?i:am|pm))?)(?:,| on)? |"
    + _END
    + r" (?=(?i:mon|tue|wed|thu|fri|sat|sun|tomorrow|today)))"
)
_MENTION = re.compile(
    rf"(?<![\w'-])(?:{_LEAD})?{_HOUR}?(?:{_DAY})(?![\w-])"
    r"(?:,? (?i:EOD|COB|(?:end|close) of (?:the )?(?:day|business))\b)?"
)

# What a call or a date is about, not when a to-do is due: "the call on Monday".
_EVENT = (
    r"(?:stand-?ups?|calls?|meetings?|demos?|reviews?|launch(?:es)?|syncs?|workshops?|sessions?"
    r"|interviews?|lunch|dinner|breakfast|visits?|releases?|events?|appointments?|slots?|trips?"
    r"|flights?|presentations?|retros?|kick-?offs?|check-?ins?|conversations?|boards?|off-?sites?"
    r"|conferences?|webinars?|trainings?|class(?:es)?|parties|party|deadlines?|plannings?|dates?)"
)
_AT_EVENT = re.compile(rf"(?:'s)?(?: [\w-]+){{0,2}}? {_EVENT}\b", re.IGNORECASE)
_AFTER_EVENT = re.compile(rf"\b{_EVENT}$", re.IGNORECASE)
_AFTER_PAST = re.compile(
    r"\b(?:\w{2,}ed|said|sent|met|shown|seen|made|given|done|taken|held|found|left|spoke|talked"
    r"|came|went|written|wrote|got|had|told|brought|known|built|ran"
    r"|(?:expir|end|start|begin|happen|land|launch|com|go)ing|expires|ends|starts|begins)$",
    re.IGNORECASE,
)
_NOT_WHEN = re.compile(
    r"\b(?:not|never|don't|every|each|last|past|previous|from|since|after|until|till|to|for|of"
    r"|about|or|and|between|than|vs|except|the|a|an|our|your|their|his|her|its|my|early|late"
    r"|mid|around|as|with|through|regarding|like|per|week|cancel|confirm|plan|skip|move|keep"
    r"|book|block|maybe|perhaps|possibly|either|both)$",
    re.IGNORECASE,
)
_NOT = re.compile(r"\b(?:not|never|don't|won't|earlier|later|sooner|from)$", re.IGNORECASE)
# Another day beside it: "Thursday or Friday", "Monday to Wednesday", "the 12th/13th".
_ONE_OF = re.compile(
    r"[,(]?\s*\(?(?:\b(?:or|and|to|through|till|until)\b|[/–—-])\s*"
    r"(?:(?:by|on|the|next|this|maybe) )*"
    rf"(?:{_WD}|{_MONTH}|(?i:tomorrow|today|later|so|two|three)\b|\d)"
)
_OR_LATER = re.compile(r",? (?:at (?:the )?earliest|onwards?)\b", re.IGNORECASE)
_GOES_ON = re.compile(
    r"\s*(?:$|[.,;:!?)\]–—]|- |(?:at|by|morning|afternoon|evening|night|noon|midday|midnight|eod"
    r"|cob|latest|first thing|and|so|then|if|when|once|to|with|for|because|unless|before|after"
    r"|via|as|but|using|from|or|while|in|on|instead|\d{1,2}(?::\d\d)? ?(?:am|pm)?)\b)",
    re.IGNORECASE,
)
_LATEST = re.compile(r",? (?:at (?:the )?latest|the latest|latest)\b", re.IGNORECASE)
# Before the day, a part of the line with somebody else's doing in it: the day may be of that.
_THEIRS = re.compile(
    r"\b(?:that|which|who|whom|whose|what|where|how|we|they|he|she|you|i|is|are|was|were|will"
    r"|would|has|(?<!to )have|had|can|could|if|whether|when|once|after|because|until|why)"
    r"(?:'\w+)?\b"
    r"|\bit (?!across|as|plus|this|less)\w+s\b"  # "it expires"
    r"|\b(?:ask|tell|remind|invite|nudge|request|expect|allow|want|warn)\b.*\bto\b",
    re.IGNORECASE,
)
# "Archive everything before January 1" says which, not when.
_SORTS_OUT = re.compile(
    r"(?:archive|delete|remove|export|list|find|clean|purge|drop|keep|collect|count|check)\b",
    re.IGNORECASE,
)
_NUMBER = re.compile(r" \d{1,2}(?![\d:]| ?(?:am|pm|h)\b)", re.IGNORECASE)
_NOT_TO = re.compile(r"\b(?:do not|don't|never|must not|won't)\b(?! forget)", re.IGNORECASE)
# "Book a table on Friday", "back on Monday": the day of the table, not of the booking.
_OF_THE_THING = re.compile(
    r"(?:(?:re)?book|reserve|(?:re)?schedule|arrange|organi[sz]e|set up|plan|cancel|confirm|move"
    r"|postpone|push|shift|announce|invite|buy|block|find (?:a )?time|be|out|off|away|back)\b"
    r"(?! (?:to|in touch|in contact)\b)",
    re.IGNORECASE,
)
_EVERY = re.compile(r"\b(?:each|every)\b|\bof (?:the )?month\b", re.IGNORECASE)
_O_CLOCK = re.compile(r" (?:at \d|(?:morning|afternoon|evening|noon)\b)", re.IGNORECASE)
_SEND_IT = re.compile(r"\b(?:it|them|me|us|back|out|over)$", re.IGNORECASE)
_OWNER = re.compile(
    r"^(?:[^:.]{1,40}:\s+)?(?:(?:[A-Z][\w'-]*|you|we|I)(?: and [A-Z][\w'-]*)? "
    r"(?:to|will|should|must|needs? to|(?:is|are) to|agreed to|promised to|offered to) )?"
)
_SEEN_TO = re.compile(r"^(?:please )?(?:make sure|ensure|see to it|be sure)\b", re.IGNORECASE)
_TIMES = re.compile(r"\s*[\[(]\d{1,2}(?::\d{2}){1,2}[\])]")


@dataclass(frozen=True, slots=True)
class Due:
    day: date  # the last on which it is in time
    week: bool = False  # "next week": no one day of it was named, and ``day`` is its Friday


def read(text: str, held: datetime, until: datetime | None = None) -> Due | None:
    """When ``text``, a to-do of a meeting held then (and over at ``until``), is due; None where
    its words don't say so for certain."""

    text = _TIMES.sub("", " ".join(text.replace("’", "'").replace("\u00a0", " ").split()))
    text = _in_english(re.sub(r"\*+|[\"“”]", "", text))
    day = held.date()
    found = _read(text, day)
    if found and held.hour < NIGHT and _read(text, day - _ONE) != found:
        return None
    if found and until and until.date() > day and _read(text, until.date()) != found:
        return None
    return found


def _read(text: str, said: date) -> Due | None:
    owner = _OWNER.match(text)
    begins = owner.end() if owner else 0
    found: set[Due] = set()
    for mention in _MENTION.finditer(text, begins):
        before = re.split(r"[.;!?] ", text[begins : mention.start()])[-1].rstrip()
        after = text[mention.end() :]
        if _NOT.search(before) or _NOT_TO.search(before):
            return None
        if _ONE_OF.match(after) or _OR_LATER.match(after) or _EVERY.search(after):
            return None
        if mention["weekday"] and not mention["dated"] and _NUMBER.match(after):
            return None  # "Thursday 31"
        if not _is_when(mention, before, after):
            continue
        due = _worked_out(mention, after, said)
        if due is None or due.day < said:
            return None
        found.add(due)
    return found.pop() if len(found) == 1 else None


def _is_when(mention: re.Match[str], before: str, after: str) -> bool:
    """Whether the day is when the to-do is due, not something its words are about."""

    if not _SEEN_TO.match(before) and _THEIRS.search(before):
        return False
    if mention["before"] and _SORTS_OUT.match(before):
        return False
    if re.match(r" week\b", after):  # "Thursday week"
        return False
    at_event = bool(_AT_EVENT.match(after))
    apart = not before or before[-1] in ",.(–—-:"
    if re.match(r"due|deadline", mention["by"] or "", re.IGNORECASE) and not apart:
        return False  # "the invoice due Friday"
    theirs = after.startswith("'")
    if mention["by"] or mention["before"]:
        numbered = mention["nth"] or mention["date"]  # "by the 3rd review" is no third of a month
        if at_event and not numbered:
            return True
        loose = mention["before"] or numbered or mention["ended"]
        return not theirs and bool(not loose or _GOES_ON.match(after))
    if theirs or not _GOES_ON.match(after):
        return False
    if _LATEST.match(after) and not mention["on"]:
        return True
    words = before.rstrip(" ,(–—-:")
    if (
        _OF_THE_THING.match(before)
        or _AFTER_EVENT.search(words)
        or _AFTER_PAST.search(before)
        or _NOT_WHEN.search(before)
    ):
        return False
    if mention["on"]:
        return not mention["span"]
    if mention["end"] or mention["ended"]:
        return True
    if apart and (mention["weekday"] or mention["date"] or mention["iso"] or mention["then"]):
        return bool(before and re.match(r"\)|\.?$|,", after))
    plain = (
        mention["date"] or mention["iso"] or mention["nth"] or mention["weekend"] == "the weekend"
    )
    if mention["weekday"] and not (mention["which"] or mention["week"]):
        plain = not _O_CLOCK.match(after) and not _SEND_IT.search(before)
    if plain:
        return False
    return apart or len(before.split()) >= 2


def _worked_out(mention: re.Match[str], after: str, said: date) -> Due | None:
    named = _named(mention, said)
    if named and mention["on"] and mention["date"] and (named.day - said).days > ROLLED // 3:
        return None  # "update the page on May 5": what the page is about, more likely
    if named is None or not mention["before"]:
        return named
    if named.week:
        return None
    ends = mention["end"] or mention["ended"] or mention["weekend"]
    if ends or (mention["rel"] and "of" in mention["rel"]) or _AT_EVENT.match(after):
        return named  # "before the end of the week", "before Friday's call": that day will do
    return Due(named.day - _ONE)


def _named(mention: re.Match[str], said: date) -> Due | None:
    part = mention.groupdict()
    if part["iso"]:
        try:
            return Due(date.fromisoformat(part["iso"]))
        except ValueError:
            return None
    if part["weekday"] or part["then"]:
        day = _weekday(part, said)
    elif part["date"] or part["nth"]:
        day = _date(part["date"] or part["nth"], said)
    elif part["ended"]:
        day = _month_end(_month(part["ended"]), part["ended_year"], said)
    elif part["end"]:
        day = _end(part["end"].lower(), said)
    elif part["rel"]:
        rel = part["rel"].lower()
        day = said + _ONE * (2 if "after tomorrow" in rel else rel == "tomorrow")
    elif part["count"]:
        count = part["count"].lower()
        many = 1 if count == "a" else int(count) if count.isdigit() else _NUMBERS.index(count) + 1
        day = said + _ONE * many * (7 if part["unit"].lower().startswith("week") else 1)
    elif part["weekend"]:
        friday = _this(_FRIDAY, said)
        after = mention["by"] is None and mention["before"] is None
        day = friday + 2 * _ONE if friday and after else friday
    else:
        return _span(part["span"].lower(), mention, said)
    return Due(day) if day else None


def _span(span: str, mention: re.Match[str], said: date) -> Due | None:
    """ "This week" and "next week": a week to do it in. "By next week" is its Monday to some."""

    if mention["by"]:
        return None
    day = _this(_FRIDAY, said) if span.startswith("this") else _next(_FRIDAY, said)
    return Due(day, week=True) if day else None


def _this(weekday: int, said: date) -> date | None:
    """That day of the same week, today or later. On a weekend, "this week" may be the next."""

    ahead = weekday - said.weekday()
    return said + ahead * _ONE if ahead >= 0 and said.weekday() <= _FRIDAY else None


def _next(weekday: int, said: date) -> date | None:
    """That day of the next week. A Sunday is the last of its week to some, and the first of the
    next to others."""

    return None if said.weekday() == _SUNDAY else said + (7 - said.weekday() + weekday) * _ONE


def _weekday(part: dict[str, str | None], said: date) -> date | None:
    short = str(part["weekday"] or part["then"])[:3].title()
    weekday = next(number for number, name in enumerate(_DAYS) if name.startswith(short))
    nearest = said + ((weekday - said.weekday()) % 7 or 7) * _ONE
    which = (part["which"] or "").lower()
    if part["dated"]:
        day = _date(str(part["dated"]), said, today=True)
        return day if day and day.weekday() == weekday else None
    if part["then"] or (part["week"] or "").lower().startswith("next"):
        return _next(weekday, said)
    if which == "next":
        return nearest if nearest == _next(weekday, said) else None
    if which == "this" or part["week"]:
        return nearest if (nearest - said).days < 7 - said.weekday() else None
    return nearest


def _month(name: str) -> int:
    return list(calendar.month_abbr).index(name[:3].title())


def _date(words: str, said: date, *, today: bool = False) -> date | None:
    """ "the 12th", "January 12", "12 Jan 2027". ``today``: "Thursday the 24th" may be today."""

    number = int(re.search(r"\d{1,2}", words)[0])
    month = re.search(_MONTH, words)
    year = re.search(r"\b\d{4}$", words)
    try:
        if month:
            day = date(int(year[0]) if year else said.year, _month(month[0]), number)
            if day < said and not year:
                day = day.replace(year=said.year + 1)
                return day if (day - said).days <= ROLLED else None
            return day
        if number == said.day:
            return said if today else None  # today, or a month from now
        if number > said.day:
            return said.replace(day=number)
        return (said.replace(day=1) + 31 * _ONE).replace(day=number)
    except ValueError:  # there is no such day: "the 31st" in November
        return None


def _month_end(month: int, year: str | None, said: date) -> date | None:
    which = int(year) if year else said.year + (month < said.month)
    day = date(which, month, calendar.monthrange(which, month)[1])
    return day if year or (day - said).days <= ROLLED or which == said.year else None


def _end(words: str, said: date) -> date | None:
    after = "next" in words
    if "week" in words or words == "eow":
        return _next(_FRIDAY, said) if after else _this(_FRIDAY, said)
    if "year" in words:
        return None if after else date(said.year, 12, 31)
    first = (said.replace(day=1) + 31 * _ONE).replace(day=1) if after else said
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


# ---- German: its plain forms, put into the English ones -----------------------------------------

_GERMAN_DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_GERMAN = re.compile(
    r"\b(?P<lead>bis(?: spätestens)?|spätestens|vor)(?: (?:zum|am|kommenden|diesen|dem))? "
    r"(?:(?P<day>" + "|".join(_GERMAN_DAYS) + r")|(?P<rel>übermorgen|morgen|heute)"
    r"|(?:Ende|zum Ende) (?P<end>der Woche|dieser Woche|des Monats|nächster Woche|des Jahres)"
    r"|(?P<nth>\d{1,2})\.(?= |$))(?=$|[ .,;:)!])",
    re.IGNORECASE,
)
_GERMAN_ENDS = {
    "der woche": "the week",
    "dieser woche": "this week",
    "nächster woche": "next week",
    "des monats": "the month",
    "des jahres": "the year",
}
_GERMAN_THEIRS = re.compile(
    r"\b(?:dass|ob|wir|sie|er|weil|wenn|was|wer|wie|nicht|bitten|fragen)\b", re.IGNORECASE
)
_GERMAN_MONTH = re.compile(
    r"\s*(?:\d|jan|feb|mär|apr|mai|jun|jul|aug|sep|okt|nov|dez|oder|und|[-–/])", re.IGNORECASE
)


def _in_english(text: str) -> str:
    found = _GERMAN.search(text)
    if not found or _GERMAN_THEIRS.search(text[: found.start()]):
        return text
    if _GERMAN_MONTH.match(text[found.end() :]):  # "bis zum 12. Januar", "bis Montag oder ..."
        return text
    if day := found["day"]:
        said = _DAYS[_GERMAN_DAYS.index(day.lower())]
    elif rel := found["rel"]:
        said = {"heute": "today", "morgen": "tomorrow"}.get(rel.lower(), "the day after tomorrow")
    elif end := found["end"]:
        said = f"the end of {_GERMAN_ENDS[end.lower()]}"
    else:
        said = f"the {found['nth']}th"
    return f"{'before' if found['lead'].lower() == 'vor' else 'by'} {said}"


# ---- for the window, the menu and an assistant ---------------------------------------------------


def of(text: str, row: dict[str, Any], metadata: dict[str, Any]) -> tuple[Due | None, bool]:
    """When a to-do of a meeting (a history row) is due, and whether the user said so."""

    kept = metadata.get("due")
    if isinstance(kept, dict) and text in kept:
        try:
            return Due(date.fromisoformat(str(kept[text]))), True
        except ValueError:
            return None, True  # taken away
    try:
        saved = datetime.fromisoformat(str(row.get("created_at") or "")).astimezone()
        # A meeting is in History from when it ended.
        held = saved - timedelta(seconds=float(row.get("duration_seconds") or 0))
    except (ValueError, OverflowError, TypeError):
        return None, False
    return read(text, held, saved), False


def shown(due: Due, today: date) -> dict[str, Any]:
    """``due`` for whoever shows it: {"day", "when", "says"}. ``when`` is "today", "late" or
    "later"; ``says`` the same in words, "Due Friday"."""

    when, says = _said(due, today)
    return {"day": due.day.isoformat(), "when": when, "says": says}


def _said(due: Due, today: date) -> tuple[str, str]:
    away = (due.day - today).days
    if due.week:
        weeks = (due.day - due.day.weekday() * _ONE - today + today.weekday() * _ONE).days // 7
        if weeks > 0:
            return "later", "Due next week" if weeks == 1 else f"Due in {weeks} weeks"
        if weeks == 0:
            return ("later" if away > 0 else "today"), "Due this week"
        return "late", "Was due last week" if weeks == -1 else f"Was due {-weeks} weeks ago"
    if away == 0:
        return "today", "Due today"
    if abs(away) == 1:
        return ("later", "Due tomorrow") if away > 0 else ("late", "Was due yesterday")
    name = _DAYS[due.day.weekday()] if abs(away) < 7 else f"{due.day:%B} {due.day.day}"
    if abs(away) > ROLLED:
        name += f", {due.day.year}"
    return ("later", f"Due {name}") if away > 0 else ("late", f"Was due {name}")


def first(item: dict[str, Any]) -> tuple[bool, int]:
    """To sort to-dos by: what is due today, then what is late, the latest first, then the rest as
    they are."""

    due = item.get("due") or {}
    if due.get("when") not in {"today", "late"}:
        return True, 0
    return False, -date.fromisoformat(due["day"]).toordinal()
