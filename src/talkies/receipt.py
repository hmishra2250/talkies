"""A receipt for one meeting: what Talkies has written down of where that call went.

For somebody who asks "did our call go anywhere?". It says when the call was and how long, which
models worked on it and where, whether "Never send anything" was on, every line about it in the
record of what left this computer (ledger.py), and what that record can't see.

It is a record, not a guarantee, and says so. It is made to be handed to somebody else, so no other
meeting is named in it: a line about several says only that there were others. The names the user
gave to destinations and shared pages are left out too, as they can be another client's.

It is a share.Paper, so it is copied, saved and made a PDF as shared notes are.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from typing import Any

from . import exports, ledger, meeting_time, outbound, share, speech_model
from .platform import IS_MACOS
from .share import Block, Paper, Part
from .store import TranscriptStore, is_private, meeting_title
from .text import for_terminal

# Why words of a call left, and what an assistant did with it: said so that it holds for a line that
# was stopped too. web/js/ledger.js has the same for
# the user; here they are read by somebody else.
WHY = {
    "compare_cloud": "To transcribe it with a cloud service",
    "speech_api": "To transcribe it",
    "write_up": "To write up notes",
    "ask": "To answer a question about meetings",
    "chat": "To answer in the meeting’s chat",
    "edit": "To edit text from it",
    "rewrite": "To rewrite text from it",
    "shape": "To write it another way",
    "shadow": "To clean up its text a second time",
    "send_to": "To a service that was set up for it",
    "share": "Into a new message in the mail program",
    "hand_over": "Into another app",
    "collection": "For a page to be shared",
    "shared_words": "For a shared file of words",
}
READ_BY = {
    "live_meeting": "Followed it as it was recorded",
    "list_meetings": "Listed meetings, this one among them",
    "get_transcript": "Read its transcript",
    "get_chapters": "Read its chapters",
    "search_transcripts": "Searched meetings and found this one",
    "list_folders": "Listed folders",
    "prompt": "Was given the meeting",
    "week": "Was given the week’s calls, this one among them",
    "get_decisions": "Read what was decided",
    "get_action_items": "Read what is to do",
    "ask_user_by_voice": "Was given a spoken answer",
}
ENDED = {
    ledger.GOING: "Under way",
    ledger.FAILED: "It went, but the answer was an error or never came",
    ledger.UNSENT: "Couldn’t be reached, so nothing was sent",
    ledger.BLOCKED: "Stopped by “Never send anything”, so nothing was sent",
    ledger.UNKNOWN: "Talkies stopped before it ended, so it may have been sent",
}
# What the window's page lists under "What this can't see", and the call itself.
CANT_SEE = (
    "The call itself: the app it was held in, and what the others on it kept or sent.",
    "What an assistant or app did next with what it was given. Talkies records that it was given, "
    "and no more.",
    "What was dictated into an app, pasted or copied by hand, and files Talkies saves in a folder "
    "that another program syncs.",
    "Other programs on the computer that open Talkies’ own files, or run Talkies from a terminal.",
)
NOT_NOTED = "Not noted"


def of(row: dict[str, Any], *, zone: str = "", now: datetime | None = None) -> Paper:
    """The receipt of a meeting's row. Raises what reading the record raises: without it there is
    nothing to say."""

    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    began = meeting_time.started(row, metadata, zone)
    about = ledger.about()
    lines = ledger.about_items(_items(row, metadata))
    title = meeting_title(row)
    made = now or datetime.now().astimezone()
    stamp = meeting_time.told(meeting_time._own_clock(made.isoformat(), zone) or made)
    paper = Paper(
        f"Receipt: {title}",
        f"Receipt for {title}",
        f"Made by Talkies on {stamp}. A record, not a guarantee.",
    )
    listed = [_line(one, zone) for one in lines]
    unnamed = ledger.without_items(since=began.isoformat()) if began else 0
    edits = ledger.edits(since=began.isoformat()) if began else 0
    sections: list[tuple[str, str, Iterable[str]]] = [
        ("The call", "item", _call(row, began)),
        ("What worked on it", "item", _models(metadata)),
        ("Never send anything", "text", [_never(metadata)]),
        (
            "What left the computer",
            "item" if listed else "text",
            listed or [f"None since {_since(about, zone)}."],
        ),
        ("", "text", _notes(about, began, lines, unnamed, edits, metadata, zone)),
        ("What this record can’t see", "item", CANT_SEE),
    ]
    for head, kind, texts in sections:
        if head:
            paper.blocks.append(Block("head", (Part("", head),)))
        paper.blocks += [Block(kind, (Part("", share._plain(text)),)) for text in texts]
    return paper


def _items(row: dict[str, Any], metadata: dict[str, Any]) -> list[ledger.Item]:
    """What the record calls this meeting: by its number, by its start while it was recorded, and
    by the numbers of the recordings joined into it."""

    items = [outbound.item(row)]
    if started := metadata.get("meeting_started_at"):
        items.append((None, str(started)))
    for one in metadata.get("joined") or []:
        items.append((int(one[0]), str(one[1])))
    return items


def _call(row: dict[str, Any], began: datetime | None) -> list[str]:
    length = row.get("duration_seconds")
    return [
        f"Began: {meeting_time.told(began) if began else NOT_NOTED}",
        f"Length: {_length(float(length)) if length else NOT_NOTED}",
    ]


def _length(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    parts = [(hours, "hour"), (minutes, "minute"), (0 if hours or minutes else rest, "second")]
    return " ".join(f"{n} {name}{'' if n == 1 else 's'}" for n, name in parts if n) or "0 seconds"


def _models(metadata: dict[str, Any]) -> list[str]:
    model = str(metadata.get("model") or "")
    speech = f"{speech_model.version_label(model)}, on this computer" if model else NOT_NOTED
    lines = [f"Speech to text: {speech}"]
    if metadata.get("voices"):
        lines.append("Telling the voices apart: on this computer")
    lines.append(f"Notes: {_notes_model(metadata)}")
    return lines


def _notes_model(metadata: dict[str, Any]) -> str:
    if not str(metadata.get("summary") or "").strip():
        return "none written by Talkies"
    label = str(metadata.get("summary_model") or "")
    if not label:
        return NOT_NOTED
    # As each provider's summary_label names it: "Anthropic Sonnet via Claude Code" is a cloud
    # program's, "Ollama · llama3.2" a model server's here. Joined notes can have both.
    where = []
    if " via " in label:
        where.append("a cloud service")
    if " · " in label:
        where.append("through a program on this computer")
        if "cloud" in label.casefold():
            where.append("its name says it runs in that program’s cloud, which this can’t see")
    return f"{label} ({'; '.join(where) or 'where it ran isn’t noted'})"


def _never(metadata: dict[str, Any]) -> str:
    """What was noted as the recording began and was saved; it can be turned on and off at any time,
    so what it is now says nothing of then."""

    noted = metadata.get("never_send")
    now = f"It is {'on' if outbound.never() else 'off'} now."
    if not isinstance(noted, list) or not noted or None in noted:
        return f"Whether it was on during this call wasn’t noted. {now}"
    if all(noted):
        return f"It was on when the recording began and when it was saved. {now}"
    if not any(noted):
        return f"It was off when the recording began and when it was saved. {now}"
    return (
        "It is noted as a recording begins and as it is saved. It was on at one of those and "
        f"off at another. {now}"
    )


def _line(trip: dict[str, Any], zone: str) -> str:
    first, last = (_when(trip[key], zone) for key in ("at", "until"))
    when = first if trip["times"] == 1 or first == last else f"{first} to {last}"
    yours = trip["kind"] in outbound.YOURS
    # A name the user chose can be another client's: a page's, a destination's.
    who = "A page to be shared" if trip["why"] == "collection" else trip["who"]
    who = "A mail program" if trip["why"] == "share" else who
    unsaid = trip["why"] == "send_to" or trip["via"] in ("MCP", trip["who"])
    via = "" if unsaid else trip["via"]
    if trip["kind"] == outbound.READ:
        why = READ_BY.get(trip["what"], "Read from Talkies")
    else:
        why = WHY.get(trip["why"], "Sent" if yours else "Nothing of the call was sent")
    parts = [f"{when}: {who}{f', through {via}' if via else ''}", why]
    if trip["words"]:
        several = ", of this and other recordings" if trip["others"] else ""
        parts.append(f"{trip['words']:,} word{'' if trip['words'] == 1 else 's'}{several}")
    if trip["times"] > 1:
        parts.append(f"{trip['times']:,} times")
    if end := ENDED.get(trip["state"]):
        parts.append(end)
    return ". ".join(parts)


def _when(stamp: str, zone: str) -> str:
    when = meeting_time._own_clock(stamp, zone)
    return meeting_time.told(when) if when else stamp


def _since(about: dict[str, Any], zone: str) -> str:
    return _when(about["since"], zone)


def _notes(
    about: dict[str, Any],
    began: datetime | None,
    lines: list[dict[str, Any]],
    unnamed: int,
    edits: int,
    metadata: dict[str, Any],
    zone: str,
) -> list[str]:
    """What the lines, or that there are none, don't say by themselves."""

    since = _since(about, zone)
    why = {
        ledger.CLEARED: ", when it was cleared",
        ledger.KEPT: ", as older lines are removed after a time",
        ledger.DAMAGED: ", when the one before it was damaged and a new one was begun",
    }.get(about["because"], "")
    if began is None or datetime.fromisoformat(about["since"]) > began:
        notes = [
            f"The record starts on {since}{why}, and the call may have been before that. What "
            "left earlier isn’t known."
            if began is None
            else f"The record starts on {since}{why}. That is after the call began, so what left "
            "before then isn’t known."
        ]
    else:
        notes = [f"The record goes back to {since}{why}, before the call began."]
    if any(one["why"] in ("send_to", "collection") for one in lines):
        notes.append("The names given to destinations and shared pages are left out here.")
    if unnamed:
        notes.append(
            f"Since the call began, the record has {unnamed:,} "
            f"line{'' if unnamed == 1 else 's'} that {'names' if unnamed == 1 else 'name'} no "
            "recording. Whether they were about this one can’t be told."
        )
    if edits:
        notes.append(
            f"Since the call began, text selected in some app was sent to be edited {edits:,} "
            f"time{'' if edits == 1 else 's'}. Whether any of it was from this call can’t be told."
        )
    joins = sum(one.get("why") == "call" for one in metadata.get("pauses") or [])
    if joins > len(metadata.get("joined") or []):
        notes.append(
            "This call was joined from more than one recording. Lines about the later parts from "
            "before they were joined aren’t listed."
        )
    return notes


# The window's commands ----------------------------------------------------------------------------


def _made(service: Any, request: dict[str, Any]) -> tuple[dict[str, Any], Paper]:
    row = service.store.get(int(request.get("id") or 0))
    if row is None or row.get("mode") != "meeting":
        raise ValueError("That meeting is no longer in History")
    return row, _or_say_why(row, service.config.behavior.meeting_timezone)


def _or_say_why(row: dict[str, Any], zone: str) -> Paper:
    try:
        return of(row, zone=zone)
    except (OSError, sqlite3.Error) as exc:
        raise ValueError(f"The record of what left can’t be opened, so no receipt: {exc}") from exc


def _basis(made: Paper) -> str:
    """Of all it says but when it was made."""

    return hashlib.sha256(share.as_text(replace(made, facts="")).encode("utf-8")).hexdigest()[:16]


def markdown(made: Paper) -> str:
    title = share._plain(made.title)
    return f"# {title}\n\n{made.facts}\n\n{_kept_signs(made)}\n"


def _kept_signs(made: Paper) -> str:
    """share.as_markdown is for tools that take its signs as they are; a file is read as Markdown,
    where a model called a_b_c needs them escaped."""

    out: list[str] = []
    before = ""
    for block in made.blocks:
        words = " ".join(part.text for part in block.parts)
        sign = {"head": "## ", "item": "- "}.get(block.kind, "")
        between = "\n" if block.kind == before == "item" else "\n\n"
        out.append(f"{between if out else ''}{sign}{words}")
        before = block.kind
    return "".join(out)


def show(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    row, made = _made(service, request)
    return {
        "ok": True,
        "basis": _basis(made),
        "html": share.as_html(made),
        "name": f"{exports.safe_name(made.subject) or 'Receipt'}.md",
        "markdown": markdown(made),
        "private": is_private(row),
        "pdf": IS_MACOS,
    }


def _given(service: Any, request: dict[str, Any]) -> tuple[dict[str, Any], Paper]:
    row, made = _made(service, request)
    if request.get("basis") != _basis(made):
        raise ValueError("It has changed since it was shown. Look at it again")
    return row, made


def copy(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    row, made = _given(service, request)
    share._copy(service, row, made)
    return {"ok": True}


def pdf(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    _row, made = _given(service, request)
    return share.as_pdf(made, "Receipt")


READS: dict[str, str] = {}
WRITES = {
    "/api/receipt": ("receipt_show", ("id",)),
    "/api/receipt/copy": ("receipt_copy", ("id", "basis")),
    "/api/receipt/pdf": ("receipt_pdf", ("id", "basis")),
}
COMMANDS = {"receipt_show": show, "receipt_copy": copy, "receipt_pdf": pdf}


# In a terminal ------------------------------------------------------------------------------------


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "receipt", help="what left this computer about one meeting, as Markdown"
    )
    parser.add_argument("id", type=int, help="meeting ID from talkies history")
    parser.add_argument("--include-private", action="store_true", help="allow this private meeting")


def run(args: argparse.Namespace, *, open_store: Callable[[], Any] = TranscriptStore) -> int:
    try:
        row = open_store().get(args.id)
        if row is None or row.get("mode") != "meeting":
            raise ValueError(f"There is no meeting {args.id} in History")
        if is_private(row) and not args.include_private:
            raise ValueError("This meeting is private. Add --include-private to go on")
        made = _or_say_why(row, meeting_time.chosen_zone())
    except ValueError as exc:
        print(f"talkies: {exc}", file=sys.stderr)
        return 1
    print(for_terminal(markdown(made)), end="")
    return 0
