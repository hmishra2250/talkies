"""Display provisional captions without treating them as finalized meeting content."""

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page
from test_web_live_panel import LIVE, PANEL

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


@pytest.mark.parametrize("page", ["live", "meetings"])
def test_adjacent_draft_fragments_read_as_one_line_without_changing_the_source(
    tmp_path: Path, page: str
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + f'const page = "{page}";'
        + """
const snapshot = live("A", { segments: [line(0, "Saved line")],
  voices: { "them-1": { name: "Priya" } },
  partial_segments: [line(4, "We should", { voice: "them-1" }),
    line(7, "review the", { voice: "them-1" }),
    line(10, "<proposal>", { voice: "them-1" })] });
const before = JSON.stringify(snapshot);
H.routes["/api/live"] = () => snapshot;
go(page);
await H.advance(0);
const box = region(page === "live" ? "lp-lines" : "mtg-lines");
const html = box.querySelector('[data-region="live-partials"]').innerHTML;
return { html, unchanged: before === JSON.stringify(snapshot) };
""",
        search=PANEL if page == "live" else "",
    )
    assert result["html"].count('class="ln provisional') == 1
    assert result["html"].count("Draft") == 1
    assert "We should review the &lt;proposal&gt;" in result["html"]
    assert "Priya" not in result["html"] and "Them" in result["html"]
    assert "data-action" not in result["html"] and result["unchanged"]


def test_draft_grouping_keeps_speaker_voice_pause_and_long_line_boundaries(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
const view = (segments) => partialLines({ partial_segments: segments });
const count = (html) => (html.match(/class="ln provisional/g) || []).length;
const repeated = "a".repeat(590);
return {
  speaker: count(view([line(0, "Remote"), line(3, "Local", { speaker: "you" })])),
  voice: count(view([line(0, "First", { voice: "them-1" }),
    line(3, "Second", { voice: "them-2" })])),
  pause: count(view([line(0, "Before"), line(3, "After", { after_pause: true })])),
  gap: count(view([line(0, "Before"), line(6, "After")])),
  reversed: count(view([line(3, "Later"), line(0, "Earlier")])),
  long: count(view([line(0, repeated), line(3, "b".repeat(20))])),
  unknown: count(view([line(0, "Still", { speaker: null }),
    line(3, "speaking", { speaker: null })])),
};
""",
    )
    assert result == {
        "speaker": 2,
        "voice": 2,
        "pause": 2,
        "gap": 2,
        "reversed": 2,
        "long": 2,
        "unknown": 1,
    }


def test_a_final_line_from_another_voice_does_not_hide_the_draft(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
return partialLines({ segments: [line(3, "Already final", { voice: "them-1" })],
  partial_segments: [line(1, "Stale", { voice: "them-1" }),
    line(1, "Other voice", { voice: "them-2" })] });
""",
    )
    assert "Stale" not in result and "Other voice" in result


@pytest.mark.parametrize("page", ["live", "meetings"])
def test_drafts_update_in_place_then_give_way_to_final_lines(tmp_path: Path, page: str) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + f'const page = "{page}";'
        + """
let snapshot = live("A", { segments: [line(1, "Final words", { voice: "them-1" })],
  voices: { "them-1": { name: "Priya" } },
  partial_segments: [line(8, "the next", { voice: "them-1" })] });
H.routes["/api/live"] = () => snapshot;
go(page);
await H.advance(0);
const box = region(page === "live" ? "lp-lines" : "mtg-lines");
const draft = () => box.querySelector('[data-region="live-partials"]');
const original = draft();
const first = draft().innerHTML;
const finalMarkup = box.innerHTML;
snapshot.partial_segments = [line(8, "the next words <script>")];
await tick();
const updated = draft().innerHTML;
const stable = original === draft() && box.innerHTML === finalMarkup;
snapshot.segments.push(line(8, "the next words", { voice: "them-1" }));
snapshot.partial_segments = [];
await tick();
return { first, updated, stable, final: box.innerHTML, remaining: draft().innerHTML,
  segments: snapshot.segments.length, partials: snapshot.partial_segments.length };
""",
        search=PANEL,
    )
    assert "Draft" in result["first"] and "Them" in result["first"]
    assert "Priya" not in result["first"]  # A source side isn't a verified identity.
    assert "&lt;script&gt;" in result["updated"] and "<script>" not in result["updated"]
    assert result["stable"]
    assert "Priya" in result["final"]
    assert result["final"].count("the next words") == 1
    assert "provisional" not in result["final"] and not result["remaining"]
    assert result["segments"] == 2 and result["partials"] == 0


def test_drafts_appear_before_any_final_line_and_do_not_offer_copy(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", {
  partial_segments: [line(0, "Still speaking", { speaker: "you" })] });
go("live");
await H.advance(0);
const box = linesBox();
const html = box.querySelector('[data-region="live-partials"]').innerHTML;
await click({ action: "lp-copy" });
return { html, final: box.innerHTML, segments: S.live.segments,
  sent: H.sent("/api/meeting/transcript/copy").map((r) => r.body) };
""",
        search=PANEL,
    )
    assert "Still speaking" in result["html"] and "You" in result["html"]
    assert "Draft" in result["html"] and "data-action" not in result["html"]
    assert "Listening" not in result["final"]
    assert result["segments"] == []
    assert result["sent"] == [{"started_at": "A"}]


def test_fully_finalized_drafts_are_hidden_without_hiding_the_other_channel(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", {
  segments: [line(3, "Already final")],
  partial_segments: [line(1, "Stale draft"), line(1, "Other side", { speaker: "you" }),
    line(8, "Fresh draft"), line(20, "  ")] });
go("live");
await H.advance(0);
return linesBox().querySelector('[data-region="live-partials"]').innerHTML;
""",
        search=PANEL,
    )
    assert "Stale draft" not in result
    assert "Other side" in result and "Fresh draft" in result
    assert result.count('class="ln provisional') == 2


def test_partial_updates_keep_the_readers_scroll_position(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let text = "First draft";
H.routes["/api/live"] = () => live("A", { segments: [line(0, "Final")],
  partial_segments: [line(5, text)] });
go("live");
await H.advance(0);
const box = linesBox();
Object.assign(box, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 });
scrollTo(box, 200);
text = "Expanded draft";
await tick();
const kept = box.scrollTop;
scrollTo(box, 800);
text = "Expanded draft again";
await tick();
return { kept, followed: box.scrollTop };
""",
        search=PANEL,
    )
    assert result == {"kept": 200, "followed": 1000}


def test_live_requests_are_shared_released_and_polled_every_half_second(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
const intervals = [];
window.setInterval = (callback, ms) => { intervals.push({ callback, ms }); return 0; };
// This harness drives intervals explicitly. Re-register boot's timers to exercise the
// actual live callback and its configured cadence, without a real-clock delay.
boot();
await H.advance(0);
H.routes["/api/live"] = () => live("A");
go("live");
await H.advance(0);
const before = H.requests.filter((r) => r.path === "/api/live").length;
await intervals.find((timer) => timer.ms === 500).callback();
const after = H.requests.filter((r) => r.path === "/api/live").length;
const liveTimer = intervals.find((timer) => timer.ms === 500);
document.hidden = true;
await liveTimer.callback();
document.hidden = false;
go("home");
await H.advance(0);
await liveTimer.callback();
const stopped = H.requests.filter((r) => r.path === "/api/live").length === after;
let resolve;
H.routes["/api/live"] = () => new Promise((done) => { resolve = done; });
const start = H.requests.length;
const a = loadLive();
const b = loadLive();
await H.settle();
const overlap = H.requests.slice(start).filter((r) => r.path === "/api/live").length;
resolve(live("A", { partial_segments: [line(0, "Newest")] }));
await Promise.all([a, b]);
H.routes["/api/live"] = () => ({ ok: false, error: "Unavailable" });
await loadLive();
const failed = S.live === null;
H.routes["/api/live"] = () => live("B");
await loadLive();
return { before, after, stopped, overlap, failed, recovered: S.live.started_at };
""",
        search=PANEL,
    )
    assert result["after"] == result["before"] + 1
    assert result["overlap"] == 1
    assert result["stopped"]
    assert result["failed"] and result["recovered"] == "B"


def test_a_single_remote_voice_can_be_named_using_its_real_id(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
H.routes["/api/live"] = () => live("A", { voices: { "them-1": { seconds: 4 } },
  segments: [{ start: 0, end: 4, speaker: "them", voice: "them-1", text: "Hello" }] });
go("meetings");
await H.advance(0);
const html = region("mtg-speakers").innerHTML;
await nameLiveVoice("them-1", "Sam");
return { html, sent: H.sent("/api/meeting/voices").map((request) => request.body),
  lines: region("mtg-lines").innerHTML, hidden: liveSpeakersCard({ voices: {} }) };
""",
    )
    assert 'data-input="live-voice-name" data-voice="them-1"' in result["html"]
    assert result["sent"] == [{"voice": "them-1", "name": "Sam", "started_at": "A"}]
    assert "Sam" in result["lines"] and result["hidden"] == ""


def test_floating_panel_names_speakers_without_losing_focus_or_expansion(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
const voices = { "them-1": { name: null, seconds: 4 } };
H.routes["/api/live"] = () => live("A", { voices,
  segments: [line(0, "Hello", { voice: "them-1" })] });
go("live");
await H.advance(0);
const details = region("lp-speakers");
const fields = region("lp-speaker-fields");
const initial = fields.innerHTML;
const collapsed = !details.open;
details.open = true;
const input = fields.querySelector('[data-input="live-voice-name"]');
input.dataset = { input: "live-voice-name", voice: "them-1", startedAt: "A" };
input.value = "Half typed";
input.focus();
voices["them-1"].seconds = 9;
await tick();
const kept = document.activeElement === input && fields.innerHTML === initial
  && input.value === "Half typed";
document.activeElement = document.body;
await nameLiveVoice("them-1", "Sam", "A");
return { initial, collapsed, hidden: details.hidden, kept,
  same: details === region("lp-speakers"), expanded: region("lp-speakers").open,
  lines: linesBox().innerHTML, sent: H.sent("/api/meeting/voices").map((r) => r.body),
  page: S.page, livePanel: Boolean(region("lp-lines")) };
""",
        search=PANEL,
    )
    assert result["collapsed"] and not result["hidden"]
    assert result["kept"] and result["same"] and result["expanded"]
    assert 'data-started-at="A"' in result["initial"]
    assert "only when the voice match is clear" in result["initial"]
    assert result["sent"] == [{"voice": "them-1", "name": "Sam", "started_at": "A"}]
    assert result["page"] == "live" and result["livePanel"] and "Sam" in result["lines"]


def test_old_name_inputs_and_suggestions_cannot_target_a_new_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let started = "A";
H.routes["/api/live"] = () => live(started, { voices: { "them-1": { name: null } } });
go("live");
await H.advance(0);
started = "B";
await tick();
onChange({ target: { dataset: { input: "live-voice-name", voice: "them-1", startedAt: "A" },
  value: "Old name" } });
await click({ action: "live-voice-accept", voice: "them-1", name: "Old suggestion",
  startedAt: "A" });
await H.advance(0);
return { sent: H.sent("/api/meeting/voices").length, name: S.live.voices["them-1"].name };
""",
        search=PANEL,
    )
    assert result == {"sent": 0, "name": None}


def test_late_naming_response_does_not_change_the_next_meetings_voice(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let started = "A";
H.routes["/api/live"] = () => live(started, { voices: { "them-1": { name: null } } });
go("live");
await H.advance(0);
let resolve;
H.routes["/api/meeting/voices"] = () => new Promise((done) => { resolve = done; });
const saving = nameLiveVoice("them-1", "Previous name", "A");
await H.settle();
started = "B";
await tick();
resolve({ ok: true });
await saving;
return { started: S.live.started_at, name: S.live.voices["them-1"].name,
  fields: region("lp-speaker-fields").innerHTML,
  sent: H.sent("/api/meeting/voices").map((request) => request.body) };
""",
        search=PANEL,
    )
    assert result["started"] == "B" and result["name"] is None
    assert "Previous name" not in result["fields"] and 'data-started-at="B"' in result["fields"]
    assert result["sent"] == [{"voice": "them-1", "name": "Previous name", "started_at": "A"}]


@pytest.mark.parametrize("page", ["live", "meetings"])
def test_mic_only_banner_and_neutral_source_label(tmp_path: Path, page: str) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + f'const page = "{page}";'
        + """
const snapshot = live("A", {remote_silent:true,
  segments: [line(4, "First", {speaker:"mic"})],
  partial_segments: [line(10, "Second", {speaker:"mic"})]});
H.routes["/api/live"] = () => snapshot;
go(page);
await H.advance(0);
const box = page === "live" ? linesBox() : region("mtg-lines");
const alert = region("live-audio-warning");
const first = { hidden:alert.hidden, html:box.innerHTML,
  draft:box.querySelector('[data-region="live-partials"]').innerHTML };
snapshot.remote_silent = false;
await loadLive();
updatePage();
return {first, cleared:region("live-audio-warning").hidden};
""",
        search=PANEL if page == "live" else "",
    )
    assert not result["first"]["hidden"] and result["cleared"]
    assert "Mic" in result["first"]["html"] and "Mic" in result["first"]["draft"]
