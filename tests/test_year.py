"""A year of talking: what is counted (year.py), and what its picture says (year.js)."""

from __future__ import annotations

import base64
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_web_app import run_page

from talkies import window_home, year
from talkies.exports import file_bytes
from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 24, 15).astimezone()


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _keep(store: TranscriptStore, words: int, at: datetime, **more) -> int:
    kept = {
        "mode": "dictation",
        "metadata": {},
        "audio_path": None,
        "note_path": None,
        "app_name": "Slack",
        "duration_seconds": words / 2,  # 120 words a minute
        **more,
    }
    return store.save(text=" ".join(["word"] * words), created_at=at, **kept)


def _of(store: TranscriptStore, which: int = 2026, now: datetime = NOW) -> dict:
    return year.of(
        store.spoken(now), store.meeting_times(now), which, today=now.date(), typing_wpm=40
    )


def test_a_year_is_counted_from_its_first_day_with_the_silent_ones(store: TranscriptStore) -> None:
    _keep(store, 30, NOW - timedelta(days=400))  # the year before
    _keep(store, 60, NOW.replace(month=3, day=1, hour=9))
    _keep(store, 40, NOW.replace(month=3, day=1, hour=9, minute=30), app_name="Mail")
    _keep(store, 240, NOW.replace(month=3, day=4, hour=18))
    _keep(store, 20, NOW.replace(month=3, day=4, hour=9), mode="note", app_name=None)
    _keep(store, 500, NOW.replace(month=3, day=5), status="cancelled")
    met = NOW.replace(month=5, day=2)
    _keep(store, 9, met, mode="meeting", duration_seconds=1800, app_name=None)
    answer = _of(store)
    assert (answer["words"], answer["dictations"], answer["notes"]) == (360, 3, 1)
    assert answer["daily"][:5] == [100, 0, 0, 260, 0]
    assert len(answer["daily"]) == (NOW.date() - date(2026, 3, 1)).days + 1
    assert (answer["days_used"], answer["few"]) == (2, True)
    assert (answer["wpm"], answer["hour"], answer["app"]) == (120, 18, "Slack")
    # 340 dictated words: 8.5 minutes typed at 40, 2.8 said. The note is no typing saved.
    assert answer["saved_minutes"] == pytest.approx(340 / 40 - 340 / 120, abs=0.1)
    assert answer["busiest"] == {"day": "2026-03-04", "words": 260}
    assert answer["longest"] == {"day": "2026-03-04", "words": 240}
    assert (answer["meetings"], answer["meeting_minutes"]) == (1, 30)
    assert answer["years"] == [2025, 2026]
    before = _of(store, 2025)
    assert (before["words"], before["over"], before["last"]) == (30, True, "2025-12-31")


def test_an_empty_year_says_nothing_untrue(store: TranscriptStore) -> None:
    answer = _of(store)
    assert (answer["words"], answer["daily"], answer["first"]) == (0, [], "")
    assert answer["hour"] is answer["busiest"] is answer["longest"] is None


def test_early_january_looks_back_on_the_year_that_ended() -> None:
    assert year.shown(date(2027, 1, 10)) == 2026
    assert year.shown(date(2027, 1, 11)) == 2027
    assert year.shown(date(2026, 12, 24)) == 2026


def test_the_route_takes_a_year_or_chooses_one(store: TranscriptStore) -> None:
    service = SimpleNamespace(
        store=store, config=SimpleNamespace(behavior=SimpleNamespace(typing_wpm=52))
    )
    answer = window_home.run(service, {"command": "home_year", "year": "2025"})
    assert (answer["ok"], answer["year"], answer["typing_wpm"]) == (True, 2025, 52)
    today = datetime.now().astimezone().date()
    for asked in ("", "soon", "20261"):
        answer = window_home.run(service, {"command": "home_year", "year": asked})
        assert answer["year"] == year.shown(today)


def test_a_window_saves_a_picture_as_it_is_and_text_as_text() -> None:
    picture = b"\x89PNG\r\n\x1a\n\x00\xff"
    sent = {"name": "a.png", "text": "", "png": base64.b64encode(picture).decode()}
    assert file_bytes(sent) == picture
    assert file_bytes({"name": "a.txt", "text": "नमस्ते"}) == "नमस्ते".encode()


PAGE = """
const data = { ok: true, year: 2026, years: [2026], over: false, words: 1200, days_used: 40,
  few: false, first: "2026-10-01", last: "2026-12-24", daily: [100, 0, 900, 200], wpm: 0,
  typing_wpm: 40, saved_minutes: 4, app: "Secret App", app_words: 900, hour: 10, meetings: 0,
  busiest: { day: "2026-10-03", words: 900 }, longest: { day: "2026-10-03", words: 20 } };
S.year.data = data;
"""


def test_the_picture_leaves_the_app_and_the_day_off_until_asked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const first = yearWords(data);
S.year.facts = { app: true };
const few = yearTitle({ ...data, few: true });
return { first, asked: yearWords(data), side: yearSide(data), few };
""",
    )
    assert result["first"] == "My 2026, out loud: 1,200 words said out loud. 40, days I talked"
    assert "Secret App" in result["asked"] and "Secret App" in result["side"]
    # Nothing is made of what there is too little of: a pace of 0, four minutes, no meetings.
    for thin in ("words a minute", "saved", "meetings", "in one go"):
        assert thin not in result["side"]
    assert result["few"] == "Your first weeks"
