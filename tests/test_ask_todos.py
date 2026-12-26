"""Ask, asked what the user promised or has to do: from the to-dos of the write-ups."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_ask import FakeProvider, _asking, _meeting

from talkies import ask_todos
from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 23, 18, 0).astimezone()  # a Wednesday


def segments(*lines: tuple[str, str]) -> list[dict[str, Any]]:
    return [
        {"start": 10.0 * at, "end": 10.0 * at + 6, "text": text, "speaker": speaker,
         **({"voice": "them-1"} if speaker == "them" else {})}
        for at, (speaker, text) in enumerate(lines)
    ]  # fmt: skip


def todos(*items: str) -> str:
    return "**Decisions**\n- Keep the price.\n\n**Action items**\n" + "\n".join(items) + "\n"


@pytest.mark.parametrize(
    ("question", "subject", "period"),
    [
        ("What did I promise?", "", "the last 30 days"),
        ("what do I owe Northwind", "Northwind", "the last 30 days"),
        ("What have I promised Priya this week?", "Priya", "this week"),
        ("What did I say I'd send the vendor?", "vendor", "the last 30 days"),
        ("Did I promise anyone anything about the roadmap?", "roadmap", "the last 30 days"),
        ("What are my open action items?", "", "the last 30 days"),
        ("What did I commit to in the last 2 weeks?", "", "the last 14 days"),
        ("What did I promise yesterday?", "", "yesterday"),
        # When it is due is in the to-do's words: nothing is left out for it.
        ("What do I still have to do this week?", "", "the last 30 days"),
    ],
)
def test_questions_about_ones_own_to_dos(question: str, subject: str, period: str) -> None:
    wanted = ask_todos.asked(question, NOW)
    assert wanted and (wanted.subject, wanted.period) == (subject, period)


@pytest.mark.parametrize(
    "question",
    [
        "What did Ben promise?",
        "When did I promise the draft?",
        "Why do I have to do the review?",
        "What did I say about pricing?",
        "What do I need to know about the launch?",
        "What did we decide about my contract?",
        "Who owns the launch?",
        "",
    ],
)
def test_other_questions_are_not(question: str) -> None:
    assert ask_todos.asked(question, NOW) is None


def test_periods_begin_where_the_words_say() -> None:
    def dates(words: str) -> tuple[str, str]:
        wanted = ask_todos.asked(f"What did I promise {words}?", NOW)
        return f"{wanted.since:%d %b}", f"{wanted.until:%d %b}" if wanted.until else ""

    assert dates("this week") == ("21 Dec", "") and dates("last week") == ("14 Dec", "21 Dec")
    assert dates("this month") == ("01 Dec", "") and dates("last month") == ("01 Nov", "01 Dec")
    assert dates("today") == ("23 Dec", "") and dates("yesterday") == ("22 Dec", "23 Dec")


@pytest.mark.parametrize("cloud", [True, False, None])
def test_what_i_promised_is_answered_from_my_to_dos_and_no_model_is_asked(
    tmp_path: Path, monkeypatch, cloud: bool | None
) -> None:
    provider = None if cloud is None else FakeProvider(cloud=cloud)
    instance = _asking(tmp_path, monkeypatch, provider)
    voices = {"them-1": {"name": "Priya Shah"}}
    first = _meeting(
        instance, "I will send you the draft on Monday.", days_ago=5, title="Northwind",
        segments=segments(("them", "Our exports time out."),
                          ("you", "I will send you the draft on Monday.")),
        voices=voices,
        summary=todos("- [ ] **You**: send the draft [00:10]", "- [ ] Priya: test it"),
    )  # fmt: skip
    second = _meeting(
        instance, "Bye.", days_ago=1, title="Weekly [L2]",
        summary=todos("- [ ] You: book a room", "- [x] You: call Priya", "- [ ] Hire someone"),
    )  # fmt: skip
    _meeting(instance, "x", summary=todos("- [ ] You: hush"), private=True, title="Private")
    _meeting(instance, "x", days_ago=40, summary=todos("- [ ] You: long ago"))

    for preview in (True, False):
        found = instance.handle(
            {"command": "ask_meetings", "question": "What did I promise?", "preview": preview}
        )
        assert found["ok"] and found["answer"].splitlines() == [
            "2 to-dos of yours still open, from the write-ups of the last 30 days "
            "(1 more ticked as done):",
            "",
            "- Book a room (Weekly (L2)) [L1]",
            "- Send the draft (Northwind) [L2] [L3]",
        ]
    assert found["todos"] == {"shown": 2, "of": 2, "done": 1, "period": "the last 30 days"}
    assert [(c["ref"], c["id"], c["kind"], c["start"]) for c in found["citations"]] == [
        ("L1", second, "notes", None),
        ("L2", first, "notes", None),
        ("L3", first, "said", 10.0),
    ]
    assert found["citations"][1]["quote"] == "- [ ] **You**: send the draft [00:10]"
    assert found["citations"][2]["speaker"] == "You"
    assert [(s["ref"], s["id"]) for s in found["sources"]] == [("M1", second), ("M2", first)]
    assert provider is None or provider.calls == []

    def listed(question: str) -> list[str]:
        answer = ask_todos.answer(instance.store, question)
        return [line for line in answer["answer"].splitlines() if line[:1] == "-"] if answer else []

    # To whom: named in the to-do or the title, or the one other person there.
    assert listed("What do I owe Northwind?") == listed("What did I promise Priya?")
    assert listed("What do I owe Northwind?") == ["- Send the draft (Northwind) [L1] [L2]"]
    # Nothing of theirs fits: what was said is searched, as for any question.
    assert ask_todos.answer(instance.store, "What did I promise about exports to Zebra?") is None


def test_what_is_due_comes_first_and_says_when(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    tuesday = datetime(2026, 12, 22, 15).astimezone()
    for at, text in [(tuesday, "send the draft by Thursday"), (tuesday, "pay the bill tomorrow"),
                     (tuesday + timedelta(days=1), "book a room")]:  # fmt: skip
        store.save(
            mode="meeting", text="Bye.", audio_path=None, note_path=None, status="saved",
            created_at=at, metadata={"summary": todos(f"- [ ] You: {text}"), "title": "Weekly"},
        )  # fmt: skip
    now = datetime(2026, 12, 24, 9).astimezone()
    found = ask_todos.answer(store, "What do I have to do this week?", now=now)
    assert found["answer"].splitlines()[2:] == [
        "- Send the draft by Thursday (Weekly, due today) [L1]",
        "- Pay the bill tomorrow (Weekly, was due yesterday) [L2]",
        "- Book a room (Weekly) [L3]",
    ]


def test_a_long_list_is_cut_and_says_so(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    store.save(
        mode="meeting", text="Bye.", audio_path=None, note_path=None, status="saved",
        metadata={"summary": todos(*(f"- [ ] You: task {n}" for n in range(25)))},
    )  # fmt: skip
    found = ask_todos.answer(store, "What do I have to do?")
    assert "25 to-dos of yours still open" in found["answer"] and "The first 20:" in found["answer"]
    assert found["answer"].count("\n- ") == found["todos"]["shown"] == 20


def test_without_a_to_do_of_theirs_what_was_said_is_searched(tmp_path: Path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, FakeProvider("The draft [L1]."))
    _meeting(instance, "I promise Northwind the draft.", summary=todos("- [ ] Ben: call them"))
    question = "What did I promise Northwind?"
    found = instance.handle({"command": "ask_meetings", "question": question})
    assert found["answer"] == "The draft [L1]." and "todos" not in found


def test_a_to_do_from_notes_out_of_date_says_so(tmp_path: Path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, FakeProvider())
    old = _meeting(instance, "I will send the audit.")
    new = _meeting(instance, "I will call the bank.")
    for meeting, summary, more in (
        (old, todos("- [ ] You: send the audit"), {"summary_basis": "an older text"}),
        (new, todos("- [ ] You: call the bank"), {}),
    ):
        instance.store.update_metadata(meeting, {"summary": summary, **more})
    said = instance.ask_meetings("What do I have to do?")["answer"].splitlines()
    marked = {line.split(" (")[0]: "notes out of date)" in line for line in said if "- " in line}
    assert marked == {"- Send the audit": True, "- Call the bank": False}
