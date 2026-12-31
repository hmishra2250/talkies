"""Readable meeting drafts retain every word while identifying the changing suffix."""

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page
from test_web_live_panel import LIVE, PANEL

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

CAPTIONS = r"""
let snapshot = live("A", { mode: "meeting",
  partial_segments: [line(0, "one two three four five six seven")] });
H.routes["/api/live"] = () => snapshot;
const parts = () => {
  const box = region(S.page === "live" ? "lp-lines" : "mtg-lines");
  const html = box.querySelector('[data-region="live-partials"]').innerHTML;
  return { html, prefix: html.match(/<span class="draft-prefix">(.*?)<\/span>/s)?.[1] || "",
    tail: html.match(/<span class="draft-tail">(.*?)<\/span>/s)?.[1] || "" };
};
"""


@pytest.mark.parametrize("page", ["live", "meetings"])
def test_meeting_drafts_show_immediately_and_mark_only_repeated_words(tmp_path: Path, page: str):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + f'go("{page}");'
        + """
await H.advance(0);
const first = parts();
for (let i = 0; i < 4; i++) await tick();
const polled = parts();
snapshot.partial_segments = [line(0, "one two three four five six seven eight", { end: 4 })];
await tick();
const extended = parts();
snapshot.partial_segments = [line(0, "one new three four five six seven eight nine", { end: 5 })];
await tick();
const corrected = parts();
snapshot.partial_segments = [line(0, "<different> words now", { end: 6 })];
await tick();
return { first, polled, extended, corrected, replaced: parts(), final: snapshot.segments };
""",
        search=PANEL if page == "live" else "",
    )
    assert result["first"]["prefix"] == ""
    assert result["first"]["tail"] == "one two three four five six seven"
    assert result["polled"] == result["first"]
    assert result["extended"]["prefix"] == "one two three four five "
    assert result["extended"]["tail"] == "six seven eight"
    assert result["corrected"]["prefix"] == "one "
    assert result["corrected"]["tail"] == "new three four five six seven eight nine"
    assert result["replaced"]["prefix"] == ""
    assert result["replaced"]["tail"] == "&lt;different&gt; words now"
    assert not result["final"]


@pytest.mark.parametrize(
    "boundary", ["voice", "speaker", "start", "pause", "meeting", "empty", "mode"]
)
def test_observed_words_do_not_carry_across_a_caption_boundary(tmp_path: Path, boundary: str):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + f'const boundary = "{boundary}";'
        + """
go("live");
await H.advance(0);
snapshot.partial_segments = [line(0, "one two three four five six seven eight", { end: 4 })];
await tick();
const before = parts();
if (boundary === "pause") { snapshot.paused = true; await tick(); delete snapshot.paused; }
if (boundary === "empty") { snapshot.partial_segments = []; await tick(); }
if (boundary === "meeting") snapshot.started_at = "B";
if (boundary === "mode") { snapshot.mode = "note"; await tick(); snapshot.mode = "meeting"; }
const change = boundary === "voice" ? { voice: "them-2" }
  : boundary === "speaker" ? { speaker: "you" } : {};
snapshot.partial_segments = [line(boundary === "start" ? 4 : 0,
  "one two three four five six seven eight nine", change)];
await tick();
return { before, after: parts() };
""",
        search=PANEL,
    )
    assert result["before"]["prefix"]
    assert not result["after"]["prefix"]
    assert result["after"]["tail"] == "one two three four five six seven eight nine"


def test_notes_keep_their_current_draft_appearance(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + """
snapshot.mode = "note";
go("live"); await H.advance(0);
snapshot.partial_segments = [line(0, "one two three four five six seven eight", { end: 4 })];
await tick();
return parts();
""",
        search=PANEL,
    )
    assert "one two three four five six seven eight" in result["html"]
    assert not result["prefix"] and not result["tail"]


def test_decoder_timestamp_jitter_keeps_the_same_source_readable(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + """
go("live"); await H.advance(0);
snapshot.partial_segments = [line(0.05, "one two three four five six seven eight", { end: 4 })];
await tick();
return parts();
""",
        search=PANEL,
    )
    assert result["prefix"] == "one two three four five "
    assert result["tail"] == "six seven eight"


def test_finalizing_a_caption_removes_draft_styling_and_keeps_copy_final_only(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + """
go("live"); await H.advance(0);
snapshot.partial_segments = [line(0, "one two three four five six seven eight", { end: 4 })];
await tick();
const before = JSON.stringify(snapshot);
await click({ action: "lp-copy" });
const unchanged = before === JSON.stringify(snapshot);
snapshot.segments = [line(0, "The accepted final sentence.", { end: 4, voice: "them-1" })];
snapshot.voices = { "them-1": { name: "Ana" } };
snapshot.partial_segments = [];
await tick();
return { unchanged, final: linesBox().innerHTML, partial: parts(),
  sent: H.sent("/api/meeting/transcript/copy").map(r => r.body) };
""",
        search=PANEL,
    )
    assert result["unchanged"]
    assert "Ana" in result["final"] and "The accepted final sentence." in result["final"]
    assert "draft-prefix" not in result["final"] and "draft-tail" not in result["final"]
    assert not result["partial"]["html"]
    assert result["sent"] == [{"started_at": "A"}]


def test_finishing_removes_the_remaining_draft_and_listening_message(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + CAPTIONS
        + """
go("live"); await H.advance(0);
snapshot.finishing = true;
await tick();
return { draft: parts(), html: linesBox().innerHTML };
""",
        search=PANEL,
    )
    assert not result["draft"]["html"]
    assert "Finishing the transcript" in result["html"]
    assert "Listening" not in result["html"]
