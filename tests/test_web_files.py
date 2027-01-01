"""Adding files, following them and saving transcripts in the window (web/js/files.js)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# A made-up service: files go through the states given, one each time the window asks.
SERVICE = """
let jobs = [];
const states = [];
const job = (extra = {}) => ({ id: "f1", name: "Interview <b>.mp4", bytes: 9,
  state: "receiving", progress: 0, seconds: null, eta: null, transcript_id: null, error: "",
  can_cancel: true, ...extra });
H.routes["/api/history"] = () => ({ ok: true, items: [], has_more: false });
H.routes["/api/files"] = (request) => {
  if (request?.method === "POST") { jobs = [job()]; return { ok: true, file: jobs[0] }; }
  if (states.length) jobs = [job(states.shift())];
  return { ok: true, files: jobs };
};
H.routes["/api/files/f1"] = () => ({ ok: true, file: job({ state: "waiting" }) });
H.routes["/api/files/cancel"] = () => { jobs = []; return { ok: true }; };
const rows = () => region("files")?.innerHTML || "";
const click = (dataset) => onClick({ target: { closest: (selector) =>
  selector === "[data-action]" ? { dataset, closest: () => null } : null } });
const text = () => region("file-f1")?.innerHTML || rows();
"""


def page(tmp_path: Path, script: str) -> dict:
    return run_page(tmp_path, SERVICE + script)


def test_a_file_is_followed_from_adding_to_history(tmp_path: Path) -> None:
    result = page(
        tmp_path,
        """
go("history");
await H.advance(0);
const idle = buttonTool(toolSpec().button);
states.push({ state: "reading", progress: 0.4 },
  { state: "transcribing", progress: 0.1, seconds: 3900 },
  { state: "transcribing", progress: 0.5, seconds: 3900, eta: 190 },
  { state: "voices", transcript_id: 7, seconds: 3900, can_cancel: false },
  { state: "done", transcript_id: 7, seconds: 3900, can_cancel: false });
await addFiles([{ name: "Interview <b>.mp4", size: 9 }]);
const seen = [text()];
for (let i = 0; i < 4; i += 1) { await H.advance(1000); seen.push(text()); }
const end = rows();
const asked = H.requests.length;
await H.advance(5000);
return { idle, seen, end, sending: S.addingFiles,
  quiet: H.requests.slice(asked).filter((r) => r.path === "/api/files").length,
  sent: H.requests.filter((r) => r.path.startsWith("/api/files") && r.method !== "GET")
    .map((r) => [r.method, r.path, r.headers["Content-Type"]]) };
""",
    )
    assert "Transcribe a file…" in result["idle"]
    reading, started, going, voices, _done = result["seen"]
    assert "Interview &lt;b&gt;.mp4" in reading and "Reading its sound · 40%" in reading
    assert "Transcribing 1 h 5 min of sound · 10%" in started
    assert "about 3 min left" in going and 'aria-valuenow="50"' in going
    assert "Telling the voices apart" in voices and "meter" not in voices
    assert 'data-action="file-open"' in result["end"] and "Dismiss" in result["end"]
    assert ">Cancel<" not in result["end"]
    assert result["quiet"] == 0  # nothing under way: it stops asking
    assert result["sending"] == 0
    assert result["sent"] == [
        ["POST", "/api/files", "application/json"],
        ["PUT", "/api/files/f1", "application/octet-stream"],
    ]


def test_a_recording_from_a_phone_says_that_it_is_private(tmp_path: Path) -> None:
    """Until it is in History, where it can be changed and says so itself."""

    seen = page(
        tmp_path,
        """
jobs = [job({ state: "transcribing", seconds: 60, private: true })];
go("history");
await H.advance(0);
const going = text();
jobs = [job({ state: "done", transcript_id: 7, private: true })];
await H.advance(1000);
return [going, text()];
""",
    )
    assert " · Private" in seen[0] and "Private" not in seen[1]


def test_a_file_can_be_cancelled_and_a_failed_one_says_why(tmp_path: Path) -> None:
    result = page(
        tmp_path,
        """
jobs = [job({ state: "transcribing", progress: 0.2, seconds: 60 })];
go("history");
await H.advance(0);
const going = rows();
await click({ action: "file-cancel", file: "f1" });
const cancelled = rows();
jobs = [job({ state: "failed", error: "There’s no sound in this file", can_cancel: false })];
await loadFiles();
return { going, cancelled, failed: rows() };
""",
    )
    assert ">Cancel<" in result["going"]
    assert result["cancelled"] == ""
    assert "no sound in this file" in result["failed"] and "Dismiss" in result["failed"]


def test_a_file_that_is_refused_says_why(tmp_path: Path) -> None:
    result = page(
        tmp_path,
        """
go("history");
await H.advance(0);
H.routes["/api/files"] = (request) => request?.method === "POST"
  ? { ok: false, error: "This file is empty" } : { ok: true, files: [] };
await addFiles([{ name: "a.mp4", size: 0 }]);
return { toast: nodes.toast.textContent, rows: rows(),
  puts: H.requests.filter((r) => r.method === "PUT").length };
""",
    )
    assert result == {"toast": "a.mp4: This file is empty", "rows": "", "puts": 0}


def test_only_files_dragged_over_the_window_are_taken(tmp_path: Path) -> None:
    result = page(
        tmp_path,
        """
const drag = (type, types, files = []) => {
  const event = { type, stopped: false, preventDefault() { this.stopped = true; },
    dataTransfer: { types, files } };
  onDrag(event);
  return [event.stopped, nodes.drop.hidden, event.dataTransfer.dropEffect];
};
nodes.drop.hidden = true;
const words = drag("dragenter", ["text/plain"]);
const over = drag("dragenter", ["Files"]);
drag("dragenter", ["Files"]); // onto an element inside
const inside = drag("dragleave", ["Files"]);
const away = drag("dragleave", ["Files"]);
drag("dragenter", ["Files"]);
const dropped = drag("drop", ["Files"], [{ name: "a.mp3", size: 9 }]);
await H.advance(0);
const puts = H.requests.filter((r) => r.method === "PUT").length;
S.page = "live"; // the panel over a call takes none, and doesn't open them as a page either
const panel = drag("drop", ["Files"], [{ name: "b.mp3", size: 9 }]);
await H.advance(0);
return { words, over, inside, away, dropped, panel, puts,
  after: H.requests.filter((r) => r.method === "PUT").length };
""",
    )
    assert result["words"][:2] == [False, True]
    assert result["over"] == [True, False, "copy"]
    assert result["inside"][1] is False and result["away"][1] is True
    assert result["dropped"][:2] == [True, True]
    assert result["panel"] == [True, True, "none"]
    assert result["puts"] == result["after"] == 1


def test_a_transcript_is_saved_as_a_file(tmp_path: Path) -> None:
    result = page(
        tmp_path,
        """
const lines = [{ start: 0, end: 2, text: "Good morning.", speaker: null, voice: "them-1" },
  { start: 3, end: 5, text: "Hello.", speaker: null, voice: "them-2" }];
const item = { id: 7, mode: "meeting", text: "Good morning. Hello.", raw_text: "", words: 3,
  status: "saved", created_at: "2026-12-23T10:00:00+00:00", metadata: { title: "Interview",
  file: { name: "Interview.mp4" }, segments: lines,
  voices: { "them-1": { name: null }, "them-2": { name: "Asha" } }, voices_status: "done" } };
H.routes["/api/history"] = () => ({ ok: true, items: [item], has_more: false });
H.routes["/api/transcripts/7/export"] = () => ({ ok: true, name: "Interview.srt", text: "1" });
const saved = [];
window.webkit = { messageHandlers: { talkiesSave: { postMessage: (m) => saved.push(m) } } };
go("history");
await H.advance(0);
S.sel = 7;
updateHistory();
const card = region("detail").innerHTML;
await click({ action: "save-as", format: "srt" });
const edited = saveAsMenu({ ...item, edited: true, text_only: true });
return { card, saved, edited, dictation: saveAsMenu({ ...item, mode: "dictation" }),
  asked: H.requests.filter((r) => r.path.endsWith("/export")).map((r) => r.query) };
""",
    )
    card = result["card"]
    assert "Speaker 1" in card and "Asha" in card and "Them" not in card
    assert "2 voices, told apart on this device" in card
    assert "From the file Interview.mp4" in card
    for label in ("Text", "Markdown", "Subtitles, SRT", "Subtitles, WebVTT"):
        assert f">{label}</button>" in card
    assert result["saved"] == [{"name": "Interview.srt", "text": "1"}]
    assert result["asked"] == ["format=srt"]
    # Edited, its words have no times any more.
    assert "Markdown" in result["edited"] and "SRT" not in result["edited"]
    assert result["dictation"] == ""
