"""Home's next meeting and what wasn't written, as the service gives them (window_home.py)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from talkies import meeting_recall, store
from talkies.store import TranscriptStore

NOW = datetime(2026, 12, 23, 12, 0).astimezone()


COMING = {
    "you": "Sam Rivera",
    "attendees": [{"name": "Priya Raman"}, {"name": "Leo Brandt"}],
}


def brief_with(*actions: str, decided: tuple[str, ...] = ()) -> dict:
    def item(text: str) -> dict:
        return {"text": text, "meeting_id": 9, "title": "Planning"}

    return {"actions": [item(a) for a in actions], "decisions": [item(d) for d in decided]}


@pytest.mark.parametrize(
    ("given", "says"),
    [
        (brief_with("You: test it", "You: send Priya the runbook"), "You owe Priya the runbook"),
        (brief_with("You: write one page on sign-on"), "You said you’d write one page on sign-on"),
        (brief_with("You: the budget"), "Still open for you: the budget"),
        (brief_with("Priya: send the numbers"), "Priya was going to send the numbers"),
        (brief_with("Maya: send the numbers"), None),  # she won't be there
        (
            brief_with(decided=("Launch stays on January 20.",)),
            "Decided last time: Launch stays on January 20",
        ),
        (brief_with(), None),
    ],
)
def test_the_one_line_worth_reading_before_a_meeting(given, says) -> None:
    line = meeting_recall.worth_knowing(given, COMING)
    assert (line and line["text"]) == says
    if line:
        assert line["meeting_id"] == 9  # what it is from can be opened


def save(
    kept: TranscriptStore, days_ago: float, folder, *, sound: bool = True, status: str = "failed"
) -> int:
    path = None
    if sound:
        path = folder / f"{days_ago}-{status}.wav"
        path.write_bytes(b"0" * 4000)
    return kept.save(
        text="" if status == "failed" else "hello there",
        mode="dictation",
        status=status,
        duration_seconds=4,
        app_name="Mail",
        audio_path=path,
        note_path=None,
        metadata={},
        created_at=NOW - timedelta(days=days_ago),
    )


def test_only_a_recent_failure_whose_sound_is_kept_asks_for_anything(tmp_path) -> None:
    kept = TranscriptStore(tmp_path / "t.db")
    assert kept.to_retry(NOW) is None
    save(kept, 0.2, tmp_path, status="pasted")
    save(kept, 0.3, tmp_path, sound=False)
    save(kept, 30, tmp_path)
    assert kept.to_retry(NOW) is None
    older, newest = save(kept, 3, tmp_path), save(kept, 1, tmp_path)
    found = kept.to_retry(NOW)
    assert found["count"] == 2 and found["id"] == newest != older
    assert found["app_name"] == "Mail" and found["mode"] == "dictation"


@pytest.mark.parametrize(
    ("days", "spans"),
    [(7, 7), (31, 31), (60, None), (400, None)],
)
def test_the_charts_bars_cover_every_day_of_the_range_once(days: int, spans: int | None) -> None:
    today = date(2026, 12, 24)
    start = today - timedelta(days=days - 1)
    entries = [
        {"day": start + timedelta(days=n), "words": 1, "mode": "note" if n == 0 else "dictation"}
        for n in range(days)
    ]
    bars = store._bars(entries, start, today)
    assert bars[0]["from"] == start.isoformat() and bars[-1]["to"] == today.isoformat()
    for one, following in zip(bars, bars[1:], strict=False):
        assert date.fromisoformat(following["from"]) == date.fromisoformat(one["to"]) + timedelta(
            days=1
        )
    assert sum(bar["words"] for bar in bars) == days
    assert bars[0]["notes"] == 1 and len(bars) <= 31
    if spans:
        assert len(bars) == spans
