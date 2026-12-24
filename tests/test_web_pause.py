"""Pause and Resume in the window (web/js/pause.js), run in node by tests/web_harness.js."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page

from talkies.pauses import spoken_length

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

SERVICE = """
let paused = false;
const service = (mode) => ({ ok: true, state: "recording", mode, paused,
  started_at: new Date(Date.now() - 900 * 1000).toISOString(), recorded: 600, away: 300 });
H.routes["/api/meeting/pause"] = () => { paused = true; return service("meeting"); };
H.routes["/api/meeting/resume"] = () => { paused = false; return service("meeting"); };
const line = (start, text, extra = {}) =>
  ({ start, end: start + 2, text, speaker: "them", ...extra });
const text = (name) => region(name)?.textContent;
"""


def test_a_meeting_is_paused_and_resumed_from_its_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + SERVICE
        + """
H.routes["/api/health"] = () => ({ ok: true, service: service("meeting") });
H.routes["/api/history"] = () => ({ ok: true, items: [] });
H.routes["/api/live"] = () => live("A", { paused: paused ? "2026-12-01T10:10:00+01:00" : undefined,
  elapsed: 600, segments: [line(1, "Before."),
    ...(paused ? [] : [line(9, "After.", { after_pause: 300 })])] });
await poll();
go("meetings");
await H.advance(0);
const look = () => ({ acts: region("mtg-acts").innerHTML, clock: text("mtg-clock"),
  title: region("mtg-title").innerHTML, lines: region("mtg-lines").innerHTML,
  drafts: region("mtg-lines").querySelector('[data-region="live-partials"]').innerHTML,
  status: S.status });
const going = look();
await click({ action: "rec-pause" });
const stopped = look();
await click({ action: "rec-resume" });
return { going, stopped, again: look(),
  sent: H.requests.filter((r) => r.method === "POST").map((r) => r.path) };
""",
    )
    going, stopped = result["going"], result["stopped"]
    assert 'data-action="rec-pause"' in going["acts"] and "mtg-stop" in going["acts"]
    assert going["clock"] == "10:00" and "off" not in going["title"]
    # A pause stands between the lines, where it was, and splits one speaker's words.
    assert going["lines"].index("Before.") < going["lines"].index("Paused for 5 minutes")
    assert going["lines"].index("Paused for 5 minutes") < going["lines"].index("After.")

    assert 'data-action="rec-resume"' in stopped["acts"] and "mtg-stop" in stopped["acts"]
    assert stopped["clock"] == "Paused at 10:00" and "live-dot off" in stopped["title"]
    assert "Nothing is being recorded" in stopped["drafts"]
    assert stopped["status"]["title"] == "Meeting paused"
    assert stopped["status"]["state"] == "busy"
    assert 'data-action="rec-pause"' in result["again"]["acts"]
    assert result["sent"] == ["/api/meeting/pause", "/api/meeting/resume"]


def test_a_voice_notes_clock_leaves_the_pause_out(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + SERVICE
        + """
H.routes["/api/health"] = () => ({ ok: true, service: service("note") });
await poll();
go("notes");
await H.advance(0);
const before = region("list").innerHTML;
await click({ action: "rec-pause" });
return { before, after: region("list").innerHTML };
""",
    )
    assert "10:00" in result["before"] and 'data-action="rec-pause"' in result["before"]
    assert "Paused. Nothing is recorded until you resume." in result["after"]
    assert "10:00" in result["after"] and 'data-action="rec-resume"' in result["after"]


def test_a_pause_that_fails_says_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + SERVICE
        + """
H.routes["/api/meeting/resume"] = () => ({ ok: false, error: "No microphone could be opened" });
paused = true;
H.routes["/api/health"] = () => ({ ok: true, service: service("note") });
await poll();
go("notes");
await H.advance(0);
await click({ action: "rec-resume" });
return { page: region("list").innerHTML, busy: S.pausing, toast: nodes.toast.textContent };
""",
    )
    assert result["busy"] is False and 'data-action="rec-resume"' in result["page"]
    assert "disabled" not in result["page"].split('data-action="rec-resume"')[1].split(">")[0]


def test_history_says_a_recording_was_paused(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const item = (mode, metadata) => ({ id: 3, mode, status: "saved", text: "Buy oat milk.",
  raw_text: "", words: 3, duration_seconds: 60, created_at: new Date().toISOString(), metadata });
const gaps = [{ at: 5, seconds: 90 }, { at: 9, seconds: 45 }];
const segments = [{ start: 0, end: 2, text: "One.", speaker: "you" },
  { start: 7, end: 9, text: "Two.", speaker: "you", after_pause: 90 }];
return { note: detailCard(item("note", { pauses: gaps })),
  meeting: detailCard(item("meeting", { pauses: gaps, segments })),
  dropped: detailCard(item("meeting", { pauses: gaps,
    segments: [segments[0], { ...segments[1], after_pause_why: "call" }] })),
  both: pausesNote(item("meeting", { pauses: [...gaps, { at: 12, seconds: 40, why: "call" }] })),
  whole: detailCard(item("note", {})),
  lengths: [0.2, 42, 59.7, 301, 3600, 7500].map(pauseLength) };
""",
    )
    assert "Paused 2 times while recording, for 2 minutes in all" in result["note"]
    # A meeting's lines show where.
    assert "Paused for 2 minutes" in result["meeting"]
    assert "while recording" not in result["meeting"]
    assert "The call dropped for 2 minutes" in result["dropped"]
    assert "for 2 minutes in all. The call dropped once, for 40 seconds. Nothing" in result["both"]
    assert "Paused" not in result["whole"]
    assert result["lengths"] == [spoken_length(s) for s in (0.2, 42, 59.7, 301, 3600, 7500)]
