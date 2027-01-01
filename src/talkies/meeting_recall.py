"""What recent meetings decided and left to do, for Home.

Read from the write-ups already in History with the same parser as the brief before a meeting
(brief.sections): no model runs, and nothing is stored again. Private meetings are left out, as
they are from the brief and from Ask about your meetings; so are discarded ones. An action item
ticked in the write-up is done and left out; ticking one on Home (brief.tick) changes that one
line of the write-up, so the meeting, its Markdown note and later briefs all agree.

Whose an item is comes from its own words: "You: send it", as write-ups call whoever records, or
the user's name, where a calendar said which of those invited they are. One that begins with
nobody's name is nobody's here: Talkies doesn't guess.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any

from . import brief, due, notefile, own_todos

# Older than this, a decision is history rather than news, and an item nobody ticked is noise.
RECENT_DAYS = 30
MAX_DECISIONS = 5
MAX_ACTIONS = 6

YOU, OTHERS, NOBODY = "you", "others", ""
_YOU = {"you", "me", "i", "myself"}
_AND = re.compile(r"\s*(?:[,/&+]|\band\b)\s*")
# "You to send it", "You will send it": an owner without a colon.
_TO_DO_IT = r"(?:to|will|should|must|needs? to|(?:is|are) to)\b"


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _title(row: dict[str, Any], metadata: dict[str, Any]) -> str:
    calendar = metadata.get("calendar")
    named = metadata.get("title") or (calendar.get("title") if isinstance(calendar, dict) else "")
    title = " ".join(str(named or "").split())
    return title or (f"{row['app_name']} call" if row.get("app_name") else "Meeting")


def _when(row: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(row.get("created_at") or "")).astimezone()
    except ValueError:
        return None


def period(now: datetime | None = None) -> datetime:
    """Since when Home looks: RECENT_DAYS before ``now``."""

    return (now or datetime.now().astimezone()) - timedelta(days=RECENT_DAYS)


def _calendar(metadata: dict[str, Any]) -> dict[str, Any]:
    calendar = metadata.get("calendar")
    return calendar if isinstance(calendar, dict) else {}


def _name(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def people(metadata: dict[str, Any]) -> set[str]:
    """Everybody a meeting names: invited, or a voice in it."""

    _emails, names = brief.people_of(metadata)
    return names


def your_names(metadatas: Iterable[dict[str, Any]]) -> set[str]:
    """The user's full names, as their calendar gave them for these meetings (calendars.as_meta).
    None where it didn't say which of those invited is the user."""

    names = {_name(_calendar(metadata).get("you")) for metadata in metadatas}
    return {name for name in names if name and "@" not in name}


def whose(text: str, names: set[str], others: set[str]) -> str:
    """YOU, OTHERS or NOBODY, from how an item begins. ``names``: the user's; a first name alone
    is theirs unless one of ``others``, the people of that meeting, has it too. "Mic", heard on
    the user's microphone while the call was silent, may be the user: NOBODY says so."""

    taken = {name.split()[0] for name in others - names if name}
    yours = _YOU | names | ({name.split()[0] for name in names} - taken)
    label, colon, _rest = text.partition(":")
    if colon and (brief.is_name(label) or re.fullmatch(r"Speaker \d+", label)):
        owners = [_name(re.sub(r"\([^)]*\)", "", one)) for one in _AND.split(label)]
        if yours.intersection(owners):
            return YOU
        return NOBODY if owners == ["mic"] else OTHERS
    begins = "|".join(re.escape(name) for name in sorted(yours, key=len, reverse=True))
    return YOU if re.match(rf"(?:{begins}) {_TO_DO_IT}", _name(text)) else NOBODY


def without_you(text: str, names: set[str] = frozenset()) -> str:
    """One of the user's own items as their own list says it: "You: send it" is "Send it"."""

    label, colon, rest = text.partition(":")
    if colon and rest.strip() and _name(re.sub(r"\([^)]*\)", "", label)) in _YOU | names:
        text = rest.strip()
        return text[:1].upper() + text[1:]
    return text


# What "You said you'd ..." can go on with. Anything else is quoted as it was written.
_VERB = re.compile(
    r"(?:add|ask|book|bring|build|buy|call|change|check|clean|close|collect|compare|"
    r"confirm|create|decide|deploy|document|draft|email|explain|file|find|finish|"
    r"fix|follow|forward|get|give|help|invite|join|let|look|make|measure|meet|"
    r"merge|move|open|order|organise|organize|pay|pick|plan|prepare|publish|push|"
    r"put|read|release|remove|renew|reply|report|review|run|schedule|send|set|"
    r"share|ship|show|sign|speak|start|switch|take|talk|tell|test|try|turn|"
    r"update|upload|warn|watch|write)\b",
    re.IGNORECASE,
)
_OWED = re.compile(r"(?:send|give|get|bring|forward) (?P<who>[^\W\d_]\w*) (?P<what>(?!to\b).+)")


def worth_knowing(brief_: dict[str, Any], event: dict[str, Any]) -> dict[str, Any] | None:
    """The one line of a brief to read before going in, and the meeting it is from: what the user
    owes somebody who will be there ("You owe Priya the runbook"), else what they said they would
    do, else what one of the others did, else what was decided last. None: nothing to say."""

    you = {name for name in [_name(event.get("you"))] if name}
    there = {_name(person.get("name")) for person in event.get("attendees") or []} - {""}
    firsts = {name.split()[0] for name in there}
    yours: list[tuple[bool, str, dict[str, Any]]] = []
    theirs: list[tuple[str, dict[str, Any]]] = []
    for item in brief_.get("actions") or []:
        text = str(item.get("text") or "")
        owner = whose(text, you, there)
        label, _colon, rest = text.partition(":")
        rest = rest.strip()
        if owner == YOU and rest:
            words = {_name(word.strip(".,;:!?'’\"()")) for word in rest.split()}
            yours.append((bool(words & firsts), rest[:1].lower() + rest[1:], item))
        elif owner == OTHERS and rest and _name(label).split()[0] in firsts:
            said = f"{label} was going to {rest[:1].lower()}{rest[1:]}"
            theirs.append((said if _VERB.match(rest) else f"Still open: {text}", item))
    yours.sort(key=lambda found: not found[0])  # stable: the latest meeting's first
    if yours:
        _named, rest, item = yours[0]
        owed = _OWED.fullmatch(rest)
        if owed and _name(owed["who"]) in firsts:
            text = f"You owe {owed['who']} {owed['what']}"
        elif _VERB.match(rest):
            text = f"You said you’d {rest}"
        else:
            text = f"Still open for you: {rest}"
    elif theirs:
        text, item = theirs[0]
    elif decisions := brief_.get("decisions") or []:
        item = decisions[0]
        text = f"Decided last time: {str(item['text'])}"
    else:
        return None
    return {"text": text.rstrip("."), "meeting_id": int(item.get("meeting_id") or 0)}


def _shareable(rows: Iterable[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The meetings among history rows that may be shown here, each with its metadata."""

    found = []
    for row in rows:
        if row.get("mode") != "meeting" or row.get("status") in {"cancelled", "failed"}:
            continue
        metadata = _metadata(row)
        if not metadata.get("private"):
            found.append((row, metadata))
    return found


def _source(row: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "meeting_id": int(row.get("id") or 0),
        "title": _title(row, metadata),
        "created_at": str(row.get("created_at") or ""),
        # Its write-up is from before a name, a line or the notes were changed. What it says is
        # still shown, and said to be so: a promise that is out of the list is a promise lost.
        **({"stale": True} if notefile.summary_is_stale(row, metadata) else {}),
    }


# How long a meeting that ended is on Home, unless it is opened there or anywhere before.
JUST = timedelta(days=1)


def ended(rows: Iterable[dict[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]:
    """The meetings recorded here that ended in the last day, newest first, each with what it may
    need next: how many of its voices have no name yet, and whether it is written up."""

    now = (now or datetime.now()).astimezone()
    found = []
    for row, metadata in _shareable(rows):
        end = _when(row)  # a meeting's row is made as it stops
        if end is None or metadata.get("file"):  # a file added to be transcribed: no call ended
            continue
        if not timedelta(0) <= now - end <= JUST:
            continue
        voices = metadata.get("voices")
        working = metadata.get("voices_status") == "working"
        voices = voices.values() if isinstance(voices, dict) and not working else ()
        found.append(
            {
                **_source(row, metadata),
                "ended_at": end.isoformat(timespec="seconds"),
                "unnamed": sum(isinstance(one, dict) and not one.get("name") for one in voices),
                "written": bool(metadata.get("summary")),
            }
        )
    return found


def todos(
    rows: Iterable[dict[str, Any]],
    *,
    since: datetime,
    until: datetime | None = None,
    today: date | None = None,
    own: Iterable[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Every action item of the meetings in ``rows`` (history rows, newest first) from ``since``
    on, in that order: {"text", "say", "done", "whose", "meeting_id", "title", "created_at"}.
    ``say`` is the text for a list that is the user's own: without the "You:". One that several
    meetings have is the newest's: done there, it isn't still open from an older one. An open one
    with a day it is due has ``due`` (due.shown): from its words, or as the user set it. ``own``:
    those the user added by hand (own_todos.items), each at its place among them."""

    meetings = _shareable(rows)
    names = your_names(metadata for _row, metadata in meetings)
    today = today or datetime.now().astimezone().date()
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row, metadata in meetings:
        when = _when(row)
        summary = str(metadata.get("summary") or "")
        if not summary or when is None or when < since or (until and when >= until):
            continue
        others = people(metadata)
        ticked = metadata.get("ticked")
        ticked = ticked if isinstance(ticked, dict) else {}
        for text, done in brief.sections(summary)["actions"]:
            if text.casefold() in seen:
                continue
            seen.add(text.casefold())
            owner = whose(text, names, others)
            say = without_you(text, names) if owner == YOU else text
            item = {
                "text": text,
                "say": say,
                "done": done,
                "whose": owner,
                **_source(row, metadata),
            }
            if done and ticked.get(text):
                item["ticked"] = ticked[text]
                by = metadata.get("ticked_by")
                if isinstance(by, dict) and isinstance(by.get(text), dict):
                    item |= by[text]
            if not done and (when_due := due.of(text, row, metadata)[0]):
                item["due"] = due.shown(when_due, today)
            items.append(item)
    return own_todos.among(items, own)


def recall(
    rows: Iterable[dict[str, Any]],
    *,
    now: datetime | None = None,
    own: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Decisions and open action items of the meetings in ``rows`` (history rows, newest first):
    the user's own items first, then the others, each with what is due today or late first and
    then the newest. ``due``: how many of the user's own are due today, and how many are late.

    ``meetings`` and ``written`` say what there was to read, so an empty Home can tell "no
    meetings yet" from "none written up" from "nothing decided". They count shareable meetings
    only: that a private one exists isn't said either.
    """

    since = period(now)
    rows = list(rows)
    meetings = _shareable(rows)
    decisions: list[dict[str, Any]] = []
    written = 0
    seen: set[str] = set()
    for row, metadata in meetings:
        summary = str(metadata.get("summary") or "")
        when = _when(row)
        if not summary or when is None or when < since:
            continue
        written += 1
        for text, _done in brief.sections(summary)["decisions"]:
            if text.casefold() not in seen and len(decisions) < MAX_DECISIONS:
                decisions.append({"text": text, **_source(row, metadata)})
            seen.add(text.casefold())
    today = (now or datetime.now()).astimezone().date()
    actions = [item for item in todos(rows, since=since, today=today, own=own) if not item["done"]]
    # Stable: what isn't due yet stays newest first.
    actions.sort(key=lambda item: (item["whose"] != YOU, *due.first(item)))
    pressing = [item["due"]["when"] for item in actions if item["whose"] == YOU and "due" in item]
    latest = None
    if meetings:
        row, metadata = meetings[0]
        latest = {**_source(row, metadata), "written": bool(metadata.get("summary"))}
    return {
        "decisions": decisions,
        "actions": actions[:MAX_ACTIONS],
        "open_actions": len(actions),
        "yours": sum(item["whose"] == YOU for item in actions),
        "due": {when: pressing.count(when) for when in ("today", "late")},
        "meetings": len(meetings),
        "written": written,
        "latest": latest,
        "days": RECENT_DAYS,
    }
