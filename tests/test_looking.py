"""What is typed in History's search: every word, in any order, and a few filters."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from talkies.dashboard import _DashboardContext
from talkies.found import around_all, found_all
from talkies.looking import Looking, by_day, day_or_month, looking
from talkies.store import TranscriptStore

TODAY = date(2026, 12, 24)  # a Thursday


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _say(
    store: TranscriptStore, text: str, *, app: str = "Slack", days_ago: float = 0, **more
) -> int:
    at = datetime.now().astimezone() - timedelta(days=days_ago)
    kept = {"mode": "dictation", "metadata": {}, "audio_path": None, "note_path": None, **more}
    return store.save(text=text, app_name=app, created_at=at, **kept)


def _find(store: TranscriptStore, typed: str) -> list[int]:
    return [int(row["id"]) for row in store.search(looked=looking(typed), about=True)]


def test_words_quotes_and_a_minus_are_taken_apart() -> None:
    assert looking("launch  priya").words == ("launch", "priya")
    assert looking('"next week" launch') == Looking(words=("next week", "launch"))
    assert looking("launch -beta") == Looking(words=("launch",), without=("beta",))
    assert looking('launch -"next week"').without == ("next week",)
    assert looking('"still open').words == ("still open",)  # the closing quote not typed yet
    assert looking("launch launch").words == ("launch",)


def test_what_only_looks_like_a_filter_is_looked_for_as_written() -> None:
    assert looking("--dry-run").words == ("--dry-run",)
    assert looking("-5").words == ("-5",)
    assert looking("re: invoice").words == ("re:", "invoice")
    assert looking("before:lunch").words == ("before:lunch",)
    assert looking("in:").words == ("in:",)
    assert looking("a -- b").words == ("a", "--", "b")


def test_filters_name_a_place_a_person_and_a_day() -> None:
    assert looking("in:slack retry") == Looking(words=("retry",), places=("slack",))
    assert looking('in:"Visual Studio Code"').places == ("Visual Studio Code",)
    assert looking("with:priya").people == ("priya",)
    assert looking("on:yesterday", today=TODAY) == Looking(
        since=date(2026, 12, 23), until=date(2026, 12, 24)
    )
    assert looking("after:2026-11 before:2026-12-10", today=TODAY) == Looking(
        since=date(2026, 12, 1), until=date(2026, 12, 10)
    )


def test_a_day_is_the_last_one_of_its_name() -> None:
    assert day_or_month("thursday", TODAY) == (TODAY, TODAY + timedelta(days=1))
    assert day_or_month("fri", TODAY) == (date(2026, 12, 18), date(2026, 12, 19))
    assert day_or_month("november", TODAY) == (date(2026, 11, 1), date(2026, 12, 1))
    assert day_or_month("december", TODAY) == (date(2026, 12, 1), date(2027, 1, 1))
    assert day_or_month("jan", date(2026, 3, 1)) == (date(2026, 1, 1), date(2026, 2, 1))
    assert day_or_month("april", date(2026, 3, 1)) == (date(2025, 4, 1), date(2025, 5, 1))
    assert day_or_month("2026", TODAY) == (date(2026, 1, 1), date(2027, 1, 1))
    for no_day in ("2026-13", "2026-02-30", "soon", "mo", "9999-12"):
        assert day_or_month(no_day, TODAY) is None, no_day


def test_every_word_has_to_be_there_in_any_order(store: TranscriptStore) -> None:
    both = _say(store, "Tell Priya the launch moved")
    _say(store, "Tell Leo the launch moved")
    assert _find(store, "launch priya") == _find(store, "PRIYA Launch") == [both]
    assert _find(store, '"launch priya"') == []
    assert _find(store, "launch -priya") == [both + 1]


def test_words_may_be_in_the_title_and_in_what_was_said(store: TranscriptStore) -> None:
    meeting = _say(
        store,
        "We ship on Tuesday",
        mode="meeting",
        metadata={"title": "Harbour board", "voices": {"them-1": {"name": "Élodie Roux"}}},
    )
    note = _say(store, "Ask about it", mode="note", metadata={"notes": "Élodie knows"})
    assert _find(store, "harbour tuesday") == [meeting]
    assert _find(store, "with:elodie") == [meeting]  # who took part, not who is mentioned
    assert set(_find(store, "elodie")) == {meeting, note}


def test_filters_narrow_by_app_folder_and_day(store: TranscriptStore) -> None:
    old = _say(store, "Retry the upload", app="Ghostty", days_ago=9)
    new = _say(store, "Retry the upload", app="Slack")
    folder = store.create_folder("Upload work")["id"]
    store.move_to_folder([old], int(folder))
    assert _find(store, "in:slack retry") == [new]
    assert _find(store, 'in:"upload work"') == [old]
    assert _find(store, "retry on:today") == [new]
    day = (datetime.now().astimezone() - timedelta(days=5)).date().isoformat()
    assert _find(store, f"retry before:{day}") == [old]
    assert _find(store, f"after:{day}") == [new]


def test_scattered_words_show_the_line_with_most_of_them() -> None:
    item = {
        "mode": "dictation",
        "text": "Move the launch. " + "Nothing here. " * 20 + "Tell Priya the launch is on.",
        "raw_text": None,
        "edited": False,
        "metadata": {},
    }
    match = found_all(item, ("launch", "priya"))
    assert match["passage"][1::2] == ["Priya", "launch"]
    assert "".join(match["passage"]).endswith("Tell Priya the launch is on.")
    assert match["at"] == {"kind": "text", "quote": ["Priya", "launch"]}
    assert found_all(item, ("the", "launch"))["passage"][1] == "the launch"  # together
    assert found_all(item, ("absent",)) is None


def test_marks_never_change_the_words() -> None:
    text = "one two three two one " * 9
    for words in (("one", "two"), ("two one", "three"), ("three", "three two")):
        parts = around_all(text, words)
        assert len(parts) % 2 == 1
        assert "".join(parts).strip("…") in text
        assert {part for part in parts[1::2]} <= {word for word in words}


def test_history_says_how_many_and_which_word_is_the_rare_one(store: TranscriptStore) -> None:
    for number in range(5):
        _say(store, f"The launch, part {number}")
    _say(store, "Priya called")
    context = _DashboardContext.from_target(store)
    first = context.history(limit=2, query="launch part")
    assert (first["total"], len(first["items"]), first["has_more"]) == (5, 2, True)
    none = context.history(limit=2, query="launch priya")
    assert none["total"] == 0
    assert [(part["words"], part["count"]) for part in none["held"]] == [
        (["launch"], 5),
        (["priya"], 1),
    ]
    assert not any(part["anywhere"] for part in none["held"])  # no filter to leave out
    elsewhere = context.history(limit=2, query="in:mail launch")
    assert elsewhere["held"][-1] == {"words": ["launch"], "anywhere": True, "count": 5}
    assert "held" not in context.history(limit=2, query="absent")


@pytest.mark.parametrize(
    ("typed", "written", "name"),
    [
        ("pricing tuesday", "pricing on:2026-12-22", "Tuesday, December 22"),
        ("pricing on tuesday", "pricing on:2026-12-22", "Tuesday, December 22"),
        ("tuesday pricing", "pricing on:2026-12-22", "Tuesday, December 22"),
        ("dec 22", "on:2026-12-22", "Tuesday, December 22"),
        ("22nd of December", "on:2026-12-22", "Tuesday, December 22"),
        ("export numbers dec. 3rd", "export numbers on:2026-12-03", "Thursday, December 3"),
        ("dec 30", "on:2025-12-30", "Tuesday, December 30, 2025"),
        ("standup yesterday", "standup on:2026-12-23", "Wednesday, December 23"),
        ("3 days ago", "on:2026-12-21", "Monday, December 21"),
        (
            "priya last week",
            "priya after:2026-12-13 before:2026-12-21",
            "December 14 to December 20",
        ),
        ("in november", "after:2026-10-31 before:2026-12-01", "November"),
        ("last month budget", "budget after:2026-10-31 before:2026-12-01", "November"),
        ("2026-12-22 pricing", "pricing on:2026-12-22", "Tuesday, December 22"),
    ],
)
def test_a_day_written_plainly_is_understood(typed, written, name) -> None:
    today = date(2026, 12, 24)
    read = by_day(typed, today=today)
    assert read is not None and (read.typed, read.name) == (written, name)
    assert read.looked == looking(written, today=today)


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "pricing",
        "tuesday's numbers for priya",
        "on:tuesday pricing",
        "dec 32",
        "marching orders",
    ]
    + ["monday tuesday wednesday thing", "may i", "sun is out and so are we", "decide", "25"],
)
def test_no_day_is_read_into_what_has_none(typed) -> None:
    read = by_day(typed, today=date(2026, 12, 24))
    assert read is None or read.looked.words  # a word is still looked for beside a day
    if typed not in {"monday tuesday wednesday thing", "may i", "sun is out and so are we"}:
        assert read is None
