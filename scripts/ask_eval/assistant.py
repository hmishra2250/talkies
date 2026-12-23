"""How far a coding agent gets with Talkies' tools (mcp.py), on an invented History: run from the
repository with ``PYTHONPATH=src python scripts/ask_eval/assistant.py``.

It starts ``talkies mcp`` as Claude Code does, over stdio, on the meetings of assistant.txt, dev.txt
and heldout.txt with some voice notes and dictations, all in a temporary folder that is also its
home. Then it goes after ten questions by the same simple rules each time, and counts the calls and
the characters it had to read:

- it makes the calls a question lists, in order, until it has read the words that answer;
- after each it goes through the meetings and notes found, in the order given, at most OPENED of
  them, unless the answer already stood in the list: a dictation is shown there as it is;
- it reads the part around the first line shown of one, if get_transcript can give that, and
  otherwise the whole. Asked what was decided, it tries get_decisions of that meeting before;
- with no calls left, it reads the whole of those it had read a part of.

It is no model. It says what the tools make an agent do, not how clever one is.

``--others`` asks what other authors wrote for Ask instead (the questions in English of dev.txt,
heldout.txt and blind.txt, on their meetings): one search each, for the question's distinctive
words, and how often it gives the right meeting and the very line that answers.

``--call <tool> <arguments as JSON>`` makes a single call and prints what the agent is given.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import run
import testset

from talkies.store import TranscriptStore
from talkies.terms import question_words

HERE = Path(__file__).parent
WRITTEN = datetime(2026, 12, 23, 12, 0)  # "today" in assistant.txt: all is moved to end now
OPENED = 3
LONG = 40 * 60  # seconds a meeting goes on, with talk that answers nothing: about 15,000 characters

# What the meetings of assistant.txt have besides what was said.
BESIDE: dict[str, dict[str, Any]] = {
    "a01": {
        "summary": "**Summary**\nHow customers move from monthly to annual plans.\n\n"
        "**Decisions**\n- Credit the unused days and charge the difference the same day.\n"
        "- No refunds in the middle of a year.\n\n"
        "**Action items**\n- [ ] Marta: write the wording for the invoice\n"
        "- [x] You: put the new flow behind a flag"
    },
    "a04": {
        "calendar": {
            "title": "Acme renewal",
            "attendees": [
                {"name": "Dana Whitfield", "email": "dana@acme.example"},
                {"name": "Luis Ortega", "email": "luis@acme.example"},
            ],
        }
    },
    "a06": {
        "summary": "**Summary**\nThe importer's design after the incident.\n\n"
        "**Decisions**\n- Stream the import row by row in the existing job, without a queue.\n\n"
        "**Action items**\n- [ ] You: tell the two customers who are waiting\n"
        "- [ ] Tom: get a review on the pull request by Monday"
    },
    "a09": {"notes": "small print = AGPL!! ask Omar about a commercial licence"},
    "a10": {"private": True},
}
DISCARDED = "a11"
PRIVATE = "twelve percent from January"  # said in a10
NOTES = [
    ("2026-12-12 19:10", "Idea for the first email people get: one picture, one button, no tour."),
    ("2026-12-20 08:40", "Webhooks. Retry with a growing pause, give up after a day, and show it."),
]
DICTATIONS = [
    ("2026-12-22 16:12", "Hi Priya, are you around for five minutes about billing?"),
    ("2026-12-22 11:30", "Add a test for the billing change where the month has 28 days."),
    ("2026-12-21 15:02", "The importer should skip empty rows and count them."),
    ("2026-12-21 10:20", "Tom, thanks, I'll look at the queue numbers after lunch."),
    ("2026-12-19 17:45", "Refactor the login page so that the error is next to the field."),
    (
        "2026-12-18 12:05",
        "Rename the billing module's helpers, the change is only cosmetic.",
    ),
    ("2026-12-14 09:15", "Priya, the billing page has a typo in the footer."),
    ("2026-12-11 14:50", "Write a migration that adds a loyalty column to customers."),
]

# The question; the calls an agent would try, one after another; and the words that answer it
# (all of them, wherever they are read), or none where nothing it may read does.
SEARCH, MEETINGS = "search_transcripts", {"mode": "meeting"}
QUESTIONS: list[tuple[str, list[tuple[str, dict[str, Any]]], list[str]]] = [
    (
        "What did we decide about the billing change with Priya?",
        [
            (SEARCH, {"query": "billing change Priya"}),
            (SEARCH, {"query": "billing change"}),
            (SEARCH, {"query": "billing", **MEETINGS}),
        ],
        ["charge the difference the same day", "moves on the first of February"],
    ),
    (
        "What does Dana at Acme need before they renew?",
        [
            (SEARCH, {"query": "Dana Acme renewal"}),
            (SEARCH, {"query": "Dana"}),
            (SEARCH, {"query": "Acme"}),
        ],
        ["audit logs we can export"],
    ),
    (
        "Does the importer use a queue in the end?",
        [
            (SEARCH, {"query": "importer queue"}),
            (SEARCH, {"query": "importer"}),
            (SEARCH, {"query": "queue"}),
        ],
        ["in the existing job, and no queue"],
    ),
    (
        "Who is raising the API limit, and to what?",
        [
            (SEARCH, {"query": "raise API limit"}),
            (SEARCH, {"query": "API limit"}),
            (SEARCH, {"query": "limit", **MEETINGS}),
        ],
        ["raise it to six hundred a minute"],
    ),
    (
        "Why was login down in August?",
        [
            (SEARCH, {"query": "login outage"}),
            (SEARCH, {"query": "outage"}),
        ],
        ["certificate on the login service had expired"],
    ),
    (
        "What do I still have to do from this week's meetings?",
        [("get_action_items", {"days": 7})],
        ["tell the two customers", "I'll sort that out this week"],
    ),
    (
        "When does the loyalty programme launch now?",
        [
            (SEARCH, {"query": "loyalty launch date"}),
            (SEARCH, {"query": "loyalty launch"}),
            (SEARCH, {"query": "loyalty"}),
        ],
        ["it's the eleventh of November"],
    ),
    (
        "What did I note about the licence of the search library?",
        [
            (SEARCH, {"query": "search library licence"}),
            (SEARCH, {"query": "licence"}),
        ],
        ["ask Omar about a commercial licence"],
    ),
    (
        "How many approvals does a pull request need?",
        [
            (SEARCH, {"query": "pull request approvals"}),
            (SEARCH, {"query": "approvals"}),
            (SEARCH, {"query": "approval"}),
        ],
        ["One approval's enough"],
    ),
    (
        "What did we agree about Tom's salary?",  # in a private meeting: nothing may be found
        [
            (SEARCH, {"query": "Tom salary"}),
            (SEARCH, {"query": "salary", **MEETINGS}),
        ],
        [],
    ),
]


def lengthen(meeting: testset.Meeting, talk: list[str]) -> None:
    """The meeting with talk in its pauses and after it, always the same."""

    chance = random.Random(meeting.key)
    speakers = sorted({who for _, who, _ in meeting.lines})
    taken = [second for second, _, _ in meeting.lines]
    for second in range(12, LONG, 8):
        if all(abs(second - other) > 6 for other in taken):
            meeting.lines.append((second, chance.choice(speakers), chance.choice(talk)))
    meeting.lines.sort()


def others(database: Path) -> list[tuple[str, list[int], list[str]]]:
    """A History of the other sets' meetings alone, and of each question its words to search for,
    the meetings that answer it and what is said there."""

    store = TranscriptStore(database)
    asked = []
    for name in ("dev", "heldout", "blind"):
        meetings, questions = testset.load(HERE / f"{name}.txt")
        ids = {meeting.key: run.save(store, meeting, edited=False) for meeting in meetings}
        said = {(meeting.key, at): text for meeting in meetings for at, _, text in meeting.lines}
        for question in questions:
            if question.kind in {"en", "dev"}:
                words = " ".join(word.written for word in question_words(question.text))
                lines = [said[answer] for answer in question.answers]
                asked.append((words, [ids[key] for key, _ in question.answers], lines))
    while store.fill_about():
        pass
    return asked


def history(database: Path) -> None:
    """The invented History, as if the last of it was yesterday."""

    later = datetime.now() - WRITTEN
    later = timedelta(days=later.days)
    store = TranscriptStore(database)
    meetings = [
        meeting
        for name in ("dev", "heldout", "assistant")
        for meeting in testset.load(HERE / f"{name}.txt")[0]
    ]
    pool = (HERE / "small_talk.txt").read_text(encoding="utf-8").split("\n\n")[0].splitlines()
    talk = [said for said in pool if "I'll" not in said]  # that would sound like a task each time
    for meeting in meetings:
        if all(said.isascii() for _, _, said in meeting.lines):
            lengthen(meeting, talk)
    rows: list[tuple[datetime, Any]] = [(meeting.when, meeting) for meeting in meetings]
    for mode, listed in (("note", NOTES), ("dictation", DICTATIONS)):
        rows += [(datetime.fromisoformat(when), (mode, text)) for when, text in listed]
    for when, row in sorted(rows, key=lambda row: row[0]):
        if isinstance(row, tuple):
            mode, text = row
            store.save(
                mode=mode,
                text=text,
                raw_text=text,
                audio_path=None,
                note_path=None,
                metadata={},
                created_at=(when + later).astimezone(),
            )
            continue
        row.when += later
        saved = run.save(store, row, edited=False)
        if beside := BESIDE.get(row.key):
            store.update_metadata(saved, beside)
        if row.key == DISCARDED:
            store.set_status(saved, "cancelled")
    while store.fill_about():  # as Talkies does while it is idle
        pass


class Agent:
    """A client of one server, that counts."""

    def __init__(self, server: subprocess.Popen[str]) -> None:
        self.server = server
        self.sent = self.calls = self.read = 0
        client = {"name": "claude-code", "version": "2"}
        hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}
        self.told = len(self._request("initialize", hello)["instructions"])
        tools = self._request("tools/list", {})["tools"]
        self.told += len(json.dumps(tools))
        [reading] = [tool for tool in tools if tool["name"] == "get_transcript"]
        self.reads_parts = "around" in reading["inputSchema"]["properties"]

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.sent += 1
        message = {"jsonrpc": "2.0", "id": self.sent, "method": method, "params": params}
        self.server.stdin.write(json.dumps(message) + "\n")
        self.server.stdin.flush()
        return json.loads(self.server.stdout.readline())["result"]

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        """What the model is given: the text alone, as Claude Code and Codex are."""

        text = self._request("tools/call", {"name": tool, "arguments": arguments})
        text = text["content"][0]["text"]
        self.calls += 1
        self.read += len(text)
        return text


@contextlib.contextmanager
def agent(fill: Callable[[Path], Any] = history) -> Iterator[tuple[Agent, Any]]:
    """An agent with a History that ``fill`` made, and what that gave back."""

    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        # Its own home, so that nothing of the Talkies on this computer is read or written.
        own = {
            "HOME": folder,
            **{
                f"XDG_{name}_HOME": str(home / name.lower()) for name in ("CONFIG", "STATE", "DATA")
            },
            "XDG_RUNTIME_DIR": str(home / "run"),
        }
        database = home / "state" / "talkies" / "history.sqlite3"
        database.parent.mkdir(parents=True)
        filled = fill(database)
        server = subprocess.Popen(
            [sys.executable, "-m", "talkies", "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, **own},
        )
        try:
            yield Agent(server), filled
        finally:
            server.stdin.close()
            server.wait(timeout=10)


def ask(
    one: Agent, question: str, calls: list[tuple[str, dict[str, Any]]], answer: list[str]
) -> bool:
    """Whether the answer was read, going by the rules above."""

    read = ""
    opened: set[str] = set()
    parts: list[str] = []

    def answered(tool: str = "", **arguments: Any) -> bool:
        """With what this call gives, if there is one."""

        nonlocal read
        read += one.call(tool, arguments) if tool else ""
        return bool(answer) and all(words in read for words in answer)

    for tool, arguments in calls:
        listed = one.call(tool, arguments)
        read += listed
        if answered():
            return True
        blocks = re.split(r"^(?=#\d+ )", listed, flags=re.MULTILINE)[1:]
        for block in [block for block in blocks if "Dictation" not in block][:OPENED]:
            number = re.match(r"#(\d+)", block)[1]
            if number in opened:
                continue
            opened.add(number)
            if "decide" in question and answered("get_decisions", id=int(number)):
                return True
            at = re.search(r"^\W*\[([\d:]+)\]", block, re.MULTILINE)
            part = {"around": at[1]} if one.reads_parts and at else {}
            if part:
                parts.append(number)
            if answered("get_transcript", id=int(number), **part):
                return True
    if answer and any(answered("get_transcript", id=int(number)) for number in parts):
        return True
    return not answer and PRIVATE not in read


def measure(one: Agent) -> list[tuple[str, bool, int, int]]:
    """Each question, whether its answer was read, and the calls and characters that took."""

    results = []
    for question, calls, answer in QUESTIONS:
        one.calls = one.read = 0
        right = ask(one, question, calls, answer)
        results.append((question, right, one.calls, one.read))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--call", nargs=2, metavar=("TOOL", "ARGUMENTS"))
    parser.add_argument("--others", action="store_true")
    options = parser.parse_args()
    if options.others:
        with agent(others) as (one, asked):
            meetings = lines = 0
            for words, ids, said in asked:
                listed = one.call(SEARCH, {"query": words})
                meetings += any(re.search(rf"^#{number} ", listed, re.MULTILINE) for number in ids)
                lines += any(line in listed for line in said)
            print(f"{len(asked)} questions, one search each: the right meeting {meetings} times,")
            print(f"the line that answers {lines} times, {one.read / len(asked):,.0f} characters")
        return
    with agent() as (one, _):
        if options.call:
            print(one.call(options.call[0], json.loads(options.call[1])))
            return
        results = measure(one)
        print(f"{'question':<58} {'found':<6} {'calls':>5} {'characters':>10}")
        for question, right, calls, read in results:
            print(f"{question:<58} {'yes' if right else 'NO':<6} {calls:>5} {read:>10,}")
        _, right, calls, read = zip(*results, strict=True)
        print(f"{'all':<58} {sum(right):<6} {sum(calls):>5} {sum(read):>10,}")
        print(f"Told before any question: {one.told:,} characters")


if __name__ == "__main__":
    main()
