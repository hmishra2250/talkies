"""The numbers Home, Insights and the sidebar show: time saved counted per dictation against a
typing speed the user can change, and the stats the window polls computed without reading the
meetings' text."""

from __future__ import annotations

import json
import sqlite3
import tracemalloc
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_service import service
from test_settings_ui import PAGE, needs_node
from test_web_app import run_page

from talkies.config import NUMBERS, BehaviorConfig, load_config
from talkies.dashboard import _DashboardContext as DashboardContext
from talkies.store import TYPING_WPM, TranscriptStore


def _save(store: TranscriptStore, mode: str, words: int, seconds: float | None, **extra) -> int:
    return store.save(
        mode=mode,
        text=" ".join(["word"] * words),
        audio_path=None,
        note_path=None,
        metadata={},
        status=extra.pop("status", "pasted" if mode == "dictation" else "saved"),
        duration_seconds=seconds,
        **extra,
    )


# Time saved


def test_time_saved_is_dictations_only_each_against_its_own_speaking_time(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    assert TYPING_WPM == 40
    _save(store, "dictation", 120, 60.0)  # 3 minutes to type, 1 to say: 2 saved
    assert store.insights(days=7)["saved_minutes"] == 2.0
    # An hour-long voice note is not a dictation: it saves nothing and changes nothing.
    _save(store, "note", 1200, 3600.0)
    assert store.insights(days=7)["saved_minutes"] == 2.0
    # One said more slowly than it is typed saves nothing, and takes nothing off the others.
    _save(store, "dictation", 20, 60.0)
    assert store.insights(days=7)["saved_minutes"] == 2.0
    # One without a speaking time it can be measured against is not counted.
    _save(store, "dictation", 400, None)
    assert store.insights(days=7)["saved_minutes"] == 2.0
    # Nor one that failed.
    _save(store, "dictation", 400, 10.0, status="failed")
    assert store.insights(days=7)["saved_minutes"] == 2.0


def test_time_saved_uses_the_typing_speed_given(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _save(store, "dictation", 120, 60.0)
    faster = store.insights(days=7, typing_wpm=60)
    assert faster["saved_minutes"] == 1.0 and faster["typing_wpm"] == 60
    assert store.insights(days=7, typing_wpm=120)["saved_minutes"] == 0.0


def test_typing_speed_is_a_setting_the_window_changes(tmp_path: Path, monkeypatch) -> None:
    assert BehaviorConfig().typing_wpm == TYPING_WPM
    assert NUMBERS["typing_wpm"][:2] == ("behavior", int)
    instance = service(tmp_path, monkeypatch)
    changed = instance.handle({"command": "set_option", "key": "typing_wpm", "value": 55})
    assert changed["ok"] and instance.config.behavior.typing_wpm == 55
    assert load_config().behavior.typing_wpm == 55  # kept in config.toml
    for wrong in (0, 500, 40.5, "fast"):
        refused = instance.handle({"command": "set_option", "key": "typing_wpm", "value": wrong})
        assert refused["ok"] is False
    _save(instance.store, "dictation", 110, 60.0)
    context = DashboardContext(instance, instance.store)
    shown = context.insights(7)
    assert shown["typing_wpm"] == 55 and shown["saved_minutes"] == 1.0
    assert context.settings()["options"]["typing_wpm"] == 55


# The stats the window polls


def test_stats_read_no_meeting_text(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for _ in range(100):
        store.save(
            mode="meeting",
            text="We went over the roadmap at length. " * 3000,  # about 100 KB each
            audio_path=None,
            note_path=None,
            metadata={},
            duration_seconds=3600.0,
        )
    _save(store, "dictation", 30, 12.0)
    store.stats()  # anything not counted yet is counted once
    tracemalloc.start()
    stats = store.stats()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert stats["total_words"] == 30 and stats["count"] == 101
    assert stats["by_mode"] == {"meeting": 100, "dictation": 1}
    assert peak < 200_000, peak  # the meetings hold 10 MB of text


def test_stats_follow_text_changed_by_this_talkies_or_an_older_one(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = _save(store, "dictation", 10, 6.0)
    assert store.stats()["total_words"] == 10
    store.update_text(item, "now just four words")
    assert store.stats()["total_words"] == 4
    with sqlite3.connect(store.database) as connection:
        # An older Talkies: it neither counts words nor knows the column.
        connection.execute("UPDATE transcripts SET text = 'two words' WHERE id = ?", (item,))
        connection.execute(
            "INSERT INTO transcripts (created_at, mode, text, metadata_json, status, "
            "duration_seconds) VALUES (?, 'dictation', 'three more words', '{}', 'pasted', 2.0)",
            (datetime.now().astimezone().isoformat(timespec="seconds"),),
        )
    stats = store.stats()
    assert stats["total_words"] == 5 and stats["count"] == 2
    assert store.insights(days=7)["words"] == 5


def test_stats_count_today_and_the_week_by_the_clock(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    now = datetime.now().astimezone()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    _save(store, "dictation", 5, 3.0, created_at=now)
    _save(store, "dictation", 7, 3.0, created_at=midnight - timedelta(minutes=1))
    _save(store, "dictation", 11, 3.0, created_at=now - timedelta(days=8))
    stats = store.stats()
    assert (stats["words_today"], stats["words_week"], stats["total_words"]) == (5, 12, 23)
    assert stats["average_wpm"] == round(23 * 60 / 9)


@pytest.mark.parametrize("seconds", [float("inf"), float("nan"), -3.0, 0.5])
def test_stats_leave_out_durations_that_cannot_be_trusted(tmp_path: Path, seconds: float) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _save(store, "dictation", 10, 6.0)
    _save(store, "dictation", 10, seconds)
    stats = store.stats()
    assert stats["speaking_seconds"] == 6.0 and stats["average_wpm"] == 100
    assert stats["total_words"] == 20


# The window


INSIGHTS = {
    "days": 7,
    "since": "2026-11-30",
    "until": "2026-12-06",
    "first_day": "2026-11-01",
    "words": 120,
    "dictations": 1,
    "notes": 0,
    "fixed": 0,
    "wpm": 120,
    "previous_wpm": None,
    "saved_minutes": 2.0,
    "seconds": 60,
    "failed": 0,
    "bars": [{"from": "2026-12-06", "to": "2026-12-06", "words": 120, "dictations": 1, "notes": 0}],
    "daily": [{"date": "2026-12-06", "words": 120}],
    "weekly": [{"start": "2026-11-30", "words": 120, "wpm": 120, "fixed_pct": 0}],
    "apps": [],
    "hours": [[0] * 12 for _ in range(7)],
    "streak": {"current": 1, "longest": 1, "active_days": 1},
}
SAID = "You talked for 1 min. Typing your dictations at {} words a minute would have taken {}."


@needs_node
def test_insights_states_the_typing_speed_and_changes_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE.replace('note_key: "n" }', 'note_key: "n", typing_wpm: 40 }')
        + f"""
let typing = 40;
const shown = {json.dumps(INSIGHTS)};
H.routes["/api/insights"] = () => ({{
  ok: true, insights: {{ ...shown, typing_wpm: typing, saved_minutes: typing === 40 ? 2 : 1 }} }});
H.routes["/api/options"] = ({{ body }}) => {{
  typing = body.value;
  settings = {{ ...settings, options: {{ ...settings.options, [body.key]: body.value }} }};
  return {{ ok: true, settings }};
}};
const lead = () => (page().match(/<p class="lead">([^<]*)/) || [null, page().slice(0, 300)])[1];
await loadSettings();
go("insights");
await H.advance(0);
const before = {{ chosen: chosen("typing_wpm"), lead: lead() }};
change("typing_wpm", "60", true);
await H.advance(0);
const after = {{ chosen: chosen("typing_wpm"), lead: lead() }};
go("settings");
await H.advance(0);
const settingsShows = chosen("typing_wpm");
go("insights");
await H.advance(0);
// Changed in another window: the next refresh counts Insights again at that speed.
typing = 80;
settings = {{ ...settings, options: {{ ...settings.options, typing_wpm: 80 }} }};
await loadSettings();
await load("insights");
updatePage();
await H.advance(0);
return {{ before, after, sent: H.sent("/api/options").map((r) => r.body),
  settings: settingsShows, elsewhere: lead() }};
""",
    )
    assert result["before"] == {
        "chosen": "40",
        "lead": SAID.format(40, "3 min"),
    }
    assert result["sent"] == [{"key": "typing_wpm", "value": 60}]
    assert result["after"] == {
        "chosen": "60",
        "lead": SAID.format(60, "2 min"),
    }
    assert result["settings"] == "60"
    assert "at 80 words a minute" in result["elsewhere"], result


def test_all_time_includes_failures_before_the_first_success(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    now = datetime(2026, 12, 27, 12).astimezone()
    _save(store, "dictation", 0, 3.0, status="failed", created_at=now - timedelta(days=10))
    _save(store, "dictation", 5, 3.0, created_at=now - timedelta(days=2))
    shown = store.insights(days=0, now=now)
    assert shown["failed"] == 1
    assert shown["since"] == "2026-12-17"
    assert shown["first_day"] == "2026-12-17"
    assert (shown["words"], shown["dictations"]) == (5, 1)
    assert store.insights(days=7, now=now)["failed"] == 0


def test_only_failed_dictations_still_have_an_all_time_start(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    now = datetime(2026, 12, 27, 12).astimezone()
    _save(store, "dictation", 0, 3.0, status="failed", created_at=now - timedelta(days=3))
    _save(store, "meeting", 0, 3.0, status="failed", created_at=now - timedelta(days=8))
    shown = store.insights(days=0, now=now)
    assert shown["failed"] == 1
    assert shown["first_day"] == "2026-12-24"
    assert shown["since"] == "2026-12-24"
    assert (shown["words"], shown["dictations"]) == (0, 0)
