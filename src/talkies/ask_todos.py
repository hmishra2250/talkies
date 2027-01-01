"""Ask your meetings, asked what the user promised, owes or has to do.

Nobody says "I promise" on a call, so the lines nearest to "What did I promise Northwind?" are
seldom the promise. The write-ups have it: a to-do that begins with "You" (meeting_recall.py). Such
a question is answered from those, with no model and nothing sent: each to-do as it was written up,
with the line of the write-up and the line of the transcript it was matched to (outcomes.py), as
the citations of any other answer. Any other question, and one that no to-do of theirs fits, goes
on to the search through what was said (ask.py). English questions only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from . import brief, due, meeting_recall, outcomes, own_todos, proof
from .apart import Subject
from .ask import QUESTION_CHARS, evidence, source
from .passages import Line, meeting_lines, row_metadata
from .store import TranscriptStore
from .terms import question_words

MAX_TODOS = 20  # listed in one answer; the to-do list has the rest

_I = r"\bi(?:['’]ve|['’]d| have| had| did| do| am| was)?(?: (?:still|also|already|actually|ever))*"
_DO = r"(?:do|get done|deliver|finish|send|write|prepare|review|follow up|follow-up|answer)\b"
_WOULD = r"i(?:['’]d|['’]ll| would| will)(?: (?:do|send|deliver|write|finish|prepare|review)\b)?"
_MINE = re.compile(
    rf"{_I} (?:promised?|owed?|commit(?:ted)?(?: to)?|take on|taken on|took on|agreed? to)\b"
    rf"(?: {_DO})?"
    rf"|{_I} (?:have|had|got|need|needed|supposed|meant|left) to {_DO}"
    rf"|{_I} (?:say|said|tell \w+|told \w+)(?: that)? {_WOULD}"
    r"|\bmy (?:(?:own|open|outstanding|remaining|current|pending|latest) )*"
    r"(?:to[- ]?dos?|action (?:items?|points?)|tasks?|promises|commitments)\b(?: list)?"
    r"|\bon my plate\b",
    re.IGNORECASE,
)
# "When did I promise it?" and "Why do I have to do this?" ask for something said, not for a list.
_ASKS_FOR_THEM = re.compile(
    r"(?:(?:so|and|ok|okay|please|hey)[, ]+)*"
    r"(?:what|which|who|whom|did i|do i|have i|had i|am i|is there|are there|anything|list|show"
    r"|give me|tell me|remind me|my)\b(?! time\b)",
    re.IGNORECASE,
)
_NOT_ASKED = re.compile(r"\b(?:when|why|how)\b", re.IGNORECASE)
_BACK_THEN = re.compile(
    r"\b(?:did|had|was|promised|said|told|agreed|committed|took)\b", re.IGNORECASE
)
_PERIOD = re.compile(
    r"\b(?:(?:in|over|during|for|from|since) )?(?:the )?"
    r"(?:(?P<day>today|yesterday)"
    r"|(?P<which>this|last|past) (?:(?P<count>\d{1,3}) )?(?P<unit>day|week|month)s?)\b",
    re.IGNORECASE,
)
# What else such a question has in it that isn't its subject.
_ASIDE = re.compile(
    r"\b(?:any(?:one|body|thing)?|every(?:one|body|thing)|some(?:one|body|thing)|people|else|open"
    r"|still|so far|yet|team|folks|list|show|give|tell|remind|things?|stuff|meetings?|calls?"
    r"|due|left|all"
    r"|to[- ]?dos?|action items?|tasks?|promises?|commitments?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Asked:
    subject: str  # who or what they asked about: "Northwind"; "" for everything
    since: datetime
    until: datetime | None
    period: str  # as the answer says it: "this week"


def asked(question: str, now: datetime) -> Asked | None:
    """What a question about the user's own to-dos asks for; None for any other question."""

    question = " ".join(question.split())
    mine = _MINE.search(question)
    if not mine or not _ASKS_FOR_THEM.match(question) or _NOT_ASKED.search(question):
        return None
    since, until = meeting_recall.period(now), None
    period = f"the last {meeting_recall.RECENT_DAYS} days"
    rest = question[: mine.start()] + " " + question[mine.end() :]
    if named := _PERIOD.search(rest):
        rest = rest[: named.start()] + " " + rest[named.end() :]
        # "What do I have to do this week?" is about when it is due, which a write-up says in
        # words: all that is open is the answer to that.
        if _BACK_THEN.search(question):
            since, until, period = _dates(named, now)
    telling = question_words(_ASIDE.sub(" ", rest))
    return Asked(" ".join(word.written for word in telling), since, until, period)


def _dates(named: re.Match[str], now: datetime) -> tuple[datetime, datetime | None, str]:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if day := named["day"]:
        if day.casefold() == "today":
            return today, None, "today"
        return today - timedelta(days=1), today, "yesterday"
    which, unit, count = named["which"].casefold(), named["unit"].casefold(), named["count"]
    if count or which == "past" or unit == "day":
        days = int(count or 1) * {"day": 1, "week": 7, "month": 30}[unit]
        return now - timedelta(days=days), None, f"the last {days} day{'' if days == 1 else 's'}"
    begins = today - timedelta(days=now.weekday()) if unit == "week" else today.replace(day=1)
    if which == "this":
        return begins, None, f"this {unit}"
    before = begins - timedelta(days=1)
    return (
        (begins - timedelta(days=7) if unit == "week" else before.replace(day=1)),
        begins,
        f"last {unit}",
    )


def answer(
    store: TranscriptStore, question: Any, *, now: datetime | None = None
) -> dict[str, Any] | None:
    """The answer to a question about the user's own to-dos, as ask.ask_meetings gives one, with
    ``todos``: how many are listed, of how many, from when. None: not such a question, or none of
    theirs fits it, so that what was said is searched."""

    question = " ".join(str(question or "").split())
    now = now or datetime.now().astimezone()
    if len(question) > QUESTION_CHARS or not (wanted := asked(question, now)):
        return None
    rows = store.written_since(wanted.since)
    today = now.astimezone().date()
    kept = own_todos.rows(store)
    own = own_todos.items(kept, since=wanted.since, until=wanted.until, today=today)
    items = [
        item
        for item in meeting_recall.todos(
            rows, since=wanted.since, until=wanted.until, today=today, own=own
        )
        if item["whose"] == meeting_recall.YOU
    ]
    full = {int(row["id"]): row for row in _whole(store, items)}
    lines = {number: _lines(row, kept) for number, row in full.items()}
    # One missing here was made private, deleted or written up again meanwhile.
    theirs = [
        (item, found or ())
        for item in items
        if (found := lines.get(item["meeting_id"], {}).get(item["text"].casefold()))
        or item.get("own")
    ]
    if wanted.subject:
        texts = [
            [
                item["text"],
                item["title"],
                *_with(full.get(item["meeting_id"], {})),
                *(x.text for x in found),
            ]
            for item, found in theirs
        ]
        subject = Subject.among(wanted.subject, texts)
        theirs = [one for one, about in zip(theirs, texts, strict=True) if subject.fits(*about)]
    fits = [one for one in theirs if not one[0]["done"]]
    fits.sort(key=lambda one: due.first(one[0]))  # due today or late first, then the newest
    done = len(theirs) - len(fits)
    if not fits:
        return None
    shown = fits[:MAX_TODOS]
    meetings = {
        number: f"M{at}"
        for at, number in enumerate(
            dict.fromkeys(item["meeting_id"] for item, _ in shown if item["meeting_id"] in full), 1
        )
    }
    leads = _leads(
        wanted, len(fits), len(shown), done, own=any(item.get("own") for item, _ in shown)
    )
    said: list[str] = []
    citations: list[dict[str, Any]] = []
    for item, found in shown:
        refs = []
        for line in found:
            refs.append(f"L{len(citations) + 1}")
            number = item["meeting_id"]
            citations.append(evidence(refs[-1], line, meetings[number], number))
        cites = " ".join(f"[{ref}]" for ref in refs)
        says = str((item.get("due") or {}).get("says") or "")
        when = f", {says[0].lower()}{says[1:]}" if says else ""
        origin = _uncited(item["title"]) or f"added by {item.get('added_by') or 'you'}"
        old = ", notes out of date" if item.get("stale") else ""
        said.append(f"- {_plain(item['text'])} ({origin}{when}{old}) {cites}".rstrip())
    return {
        "ok": True,
        "question": question,
        "model": None,
        "consent": "",
        "searched": len(rows),
        "loose": False,
        "answer": "\n".join([leads, "", *said]),
        "cited": list(meetings.values()),
        "citations": citations,
        "invented": [],
        "supported": True,
        "sources": [
            {
                **source(ref, full[number], [one for one in citations if one["id"] == number]),
                "rank": rank,
                "cited": True,
            }
            for rank, (number, ref) in enumerate(meetings.items())
        ],
        "todos": {"shown": len(shown), "of": len(fits), "done": done, "period": wanted.period},
    }


def _leads(wanted: Asked, count: int, shown: int, done: int, *, own: bool = False) -> str:
    origin = f"the write-ups of {wanted.period}" + (" and those you added" if own else "")
    about = f" about {wanted.subject}" if wanted.subject else ""
    what = "One to-do" if count == 1 else f"{count} to-dos"
    text = f"{what} of yours{about} still open, from {origin}"
    text += f". The first {shown}:" if shown < count else ":"
    return text if not done else f"{text[:-1]} ({done} more ticked as done):"


def _whole(store: TranscriptStore, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The meetings of ``items`` with what was said in them, as Ask may read them."""

    return store.askable(list(dict.fromkeys(item["meeting_id"] for item in items)))


def _with(row: dict[str, Any]) -> list[str]:
    """Who the meeting was with, if with one person: what is promised there is promised to them.
    In a larger one the to-do itself has to name them."""

    names = meeting_recall.people(row_metadata(row))
    return list(names) if len(names) == 1 else []


def _lines(row: dict[str, Any], own: list[dict[str, Any]]) -> dict[str, tuple[Line, ...]]:
    """For each to-do of a meeting, its line of the write-up, and the line of the transcript that
    has most of its words, if any has enough; for one the user made of a line, that line."""

    metadata = row_metadata(row)
    summary = str(metadata.get("summary") or "")
    written = summary.splitlines()
    items = brief.actions(summary)
    spoken = meeting_lines(row, metadata)
    before = proof.first_words(metadata)  # what the user has corrected is where it was said
    said = [before.get(text.strip()) or text for _number, text, _done in items]
    places = outcomes.places(said, spoken)
    found: dict[str, tuple[Line, ...]] = {}
    for (number, text, _done), place in zip(items, places, strict=True):
        note = Line(written[number].strip(), "notes")
        found.setdefault(text.casefold(), (note,) if place is None else (note, spoken[place]))
    for one in own:
        at = one["start"]
        line = at is not None and next(
            (x for x in spoken if x.start is not None and x.start <= at < (x.end or 0)), None
        )
        if one["id"] == row["id"] and line:
            found[one["text"].casefold()] = (line,)
    return found


def _plain(text: str) -> str:
    """The to-do without whose it is, which the answer says, and without the times it was written
    up with."""

    label, colon, rest = text.partition(":")
    text = rest.strip() if colon and label.casefold() in {"you", "me"} else text
    text = _uncited(re.sub(r"\s*[\[(]\d{1,2}(?::\d{2}){1,2}[\])]", "", text))
    return text[:1].upper() + text[1:]


def _uncited(text: str) -> str:
    """Without anything the window would show as a citation: only the answer's own are."""

    return re.sub(r"\[([LM]\d+|no source)\]", r"(\1)", text)
