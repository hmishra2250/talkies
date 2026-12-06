"""The window's page (web/app.js) run in node with a small stand-in for the browser.

tests/web_harness.js loads app.js and runs a scenario against it; see there for what is modelled.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from talkies import dashboard

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("web_harness.js")

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def run_page(tmp_path: Path, scenario: str) -> object:
    script = tmp_path / "scenario.js"
    script.write_text(scenario)
    done = subprocess.run(
        [str(NODE), str(HARNESS), str(dashboard.WEB_ROOT / "app.js"), str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# A meeting row as /api/history returns it; created now, so Meetings shows it as the last one.
MEETING = """
const meeting = (id, extra = {}) => ({
  id, mode: "meeting", status: "saved", text: `meeting ${id}`, words: 2, duration_seconds: 60,
  created_at: new Date(Date.now() - (100 - id) * 1000).toISOString(), metadata: {}, ...extra,
});
const live = (started_at, extra = {}) =>
  ({ ok: true, active: true, started_at, notes: "", segments: [], ...extra });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const type = (value) => {
  const box = notesBox();
  if (box) box.value = value;
  return onInput({ target: { dataset: { input: "mtg-notes" }, value } });
};
const notesBox = () => nodes.page.querySelector('[data-input="mtg-notes"]');
"""


def test_make_private_targets_the_meeting_now_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
let meetings = [meeting(1)];
let count = 1;
H.routes["/api/stats"] = () => ({ ok: true, stats: { count } });
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
await poll();
go("meetings");
await H.advance(0);
const before = nodes.page.innerHTML.match(/data-action="private"[^>]*data-id="(\\d+)"/)[1];
// Another meeting starts and ends while the page sits in the background.
meetings = [meeting(2), meeting(1)];
count = 2;
await poll();
const after = nodes.page.innerHTML.match(/data-action="private"[^>]*data-id="(\\d+)"/)[1];
return { before, after };
""",
    )
    assert result == {"before": "1", "after": "2"}


def test_stop_from_an_untouched_window_keeps_the_saved_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A", { notes: "typed in the other window" });
go("meetings");
await H.advance(0);
await click({ action: "mtg-stop" });
await H.advance(1000);
return H.requests.filter((r) => r.method === "POST").map((r) => r.path);
""",
    )
    assert result == ["/api/meeting/stop"]


def test_stop_saves_the_last_keystrokes_for_their_own_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A");
go("meetings");
await H.advance(0);
type("- ship friday");
await click({ action: "mtg-stop" });
await H.advance(1000);
return H.requests.filter((r) => r.method === "POST").map((r) => [r.path, r.body]);
""",
    )
    assert result == [
        ["/api/meeting/notes", {"text": "- ship friday", "started_at": "A"}],
        ["/api/meeting/stop", {}],
    ]


def test_a_window_left_on_one_meeting_does_not_write_into_the_next(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
let now = live("A", { private: true, notes: "private A" });
H.routes["/api/live"] = () => now;
go("meetings");
await H.advance(0);
const shownA = notesBox().value;
// A stops and B starts between polls; the page still shows A's notes when the user types.
now = live("B", { private: false });
type("private A, more");
await H.advance(700);
const sent = H.sent("/api/meeting/notes").map((r) => r.body);
await loadLive();
updateMeetings();
return { shownA, sent, shownB: notesBox().value };
""",
    )
    assert result["shownA"] == "private A"
    # The notes name their meeting, so the service can refuse them for B (test_service).
    assert result["sent"] == [{"text": "private A, more", "started_at": "A"}]
    assert result["shownB"] == ""


def test_make_private_while_typing_keeps_the_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const server = live("A", { private: false, notes: "agenda" });
H.routes["/api/live"] = () => ({ ...server });
H.routes["/api/meeting/notes"] = ({ body }) => {
  server.notes = body.text;
  return { ok: true };
};
H.routes["/api/meeting/private"] = ({ body }) => {
  server.private = body.private;
  return { ok: true };
};
go("meetings");
await H.advance(0);
type("agenda\\n- we decided X");
await click({ action: "private", on: "" });
const shown = notesBox().value;
await H.advance(1000);
type(`${notesBox().value}\\n- next`);
await H.advance(1000);
return { shown, saved: server.notes, private: server.private };
""",
    )
    assert result == {
        "shown": "agenda\n- we decided X",
        "saved": "agenda\n- we decided X\n- next",
        "private": True,
    }


def test_an_update_waits_for_an_unfinished_snippet(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
go("dictionary");
await H.advance(0);
let build = "b2";
H.routes["/api/health"] = () => ({ ok: true, service: {}, build });
// The expansion is typed and the focus has moved on to the Add Snippet button.
nodes.page.fields = [{ value: "https://cal.com/me", defaultValue: "" }];
document.activeElement = new H.El("button");
await loadHealth();
const whileTyped = H.reloads;
nodes.page.fields = [{ value: "", defaultValue: "" }];
await loadHealth();
return { whileTyped, after: H.reloads };
""",
    )
    assert result == {"whileTyped": 0, "after": 1}


def test_opening_an_older_meeting_shows_that_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const newest = Array.from({ length: 40 }, (_, i) => meeting(100 - i, { mode: "dictation" }));
H.routes["/api/history"] = () => ({ ok: true, items: [...newest], has_more: true });
H.routes["/api/transcripts/30"] = () => ({ ok: true, item: meeting(30) });
S.hist.items = [...newest];
S.hist.loaded = true;
S.hist.stale = true; // a dictation arrived while History was closed
await openItem(30);
await H.advance(0);
return { page: S.page, sel: S.sel, listed: S.hist.items.some((item) => item.id === 30) };
""",
    )
    assert result == {"page": "history", "sel": 30, "listed": True}


def test_the_harness_sees_the_page_render(tmp_path: Path) -> None:
    # Guards the stand-in itself: a page that never rendered would pass the tests above vacuously.
    result = run_page(tmp_path, 'go("meetings"); await H.advance(0); return nodes.page.innerHTML;')
    assert re.search(r'data-action="mtg-start"', str(result)) is None  # in a region, not the page
    assert 'data-region="mtg-acts"' in str(result)


def test_the_native_window_can_ask_about_unsaved_notes(tmp_path: Path) -> None:
    # window.swift asks hasUnsavedWork() before it lets the installer quit it.
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A");
go("meetings");
await H.advance(0);
const before = hasUnsavedWork();
type("- call back");
const typing = hasUnsavedWork();
await H.advance(1000);
return [before, typing, hasUnsavedWork()];
""",
    )
    assert result == [False, True, False]
