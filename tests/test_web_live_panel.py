"""The live panel's page (web/js, page "live" with ?compact=1), run in node by
tests/web_harness.js: the Mac's floating panel (macos_live_panel.py) shows it."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

PANEL = "?shell=mac&compact=1"

LIVE = """
const line = (start, text, extra = {}) =>
  ({ start, end: start + 3, text, speaker: "them", ...extra });
const linesBox = () => nodes.page.querySelector('[data-region="lp-lines"]');
const chatReads = () =>
  H.requests.filter((r) => r.path === "/api/meeting/chat").map((r) => r.query.toString());
const tick = async () => { await loadLive(); updatePage(); await H.advance(0); };
// Scrolled to ``top`` by the user: the page hears it as the browser would tell it.
const scrollTo = (box, top) => {
  box.scrollTop = top;
  (box.listeners.scroll || []).forEach((f) => f());
};
"""


def test_the_panel_is_the_page_alone_on_the_live_view(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
return { compact: document.documentElement.dataset.compact, page: S.page, title: document.title,
  shell: document.documentElement.dataset.shell };
""",
        search=PANEL,
        hash="#t=" + "k" * 40 + "&page=live",
    )
    assert result == {"compact": "1", "page": "live", "title": "Live, Talkies", "shell": "mac"}


def test_the_window_is_not_compact_and_still_knows_the_live_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        "return { compact: document.documentElement.dataset.compact || null, page: S.page };",
        hash="#live",
    )
    assert result == {"compact": None, "page": "live"}


def test_while_a_meeting_records_it_shows_the_lines_with_names_and_its_chat(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
H.routes["/api/live"] = () => live("A", { calendar: { title: "Launch sync" }, elapsed: 75,
  segments: [line(1, "Shall we start?", { voice: "them-1" }), line(5, "Yes.", { speaker: "you" })],
  voices: { "them-1": { name: "Priya" } } });
go("live");
await H.advance(0);
return { page: nodes.page.innerHTML, lines: linesBox().innerHTML, reads: chatReads(),
  title: nodes.page.querySelector('[data-region="lp-title"]').textContent,
  clock: nodes.page.querySelector('[data-region="lp-clock"]').textContent };
""",
        search=PANEL,
    )
    assert result["title"] == "Launch sync" and result["clock"] == "1:15"
    assert "Priya" in result["lines"] and "Shall we start?" in result["lines"]
    assert "You" in result["lines"] and "Yes." in result["lines"]
    # The meeting's own chat, as on the Meeting page: the meeting being recorded.
    assert result["reads"] == ["started_at=A"]
    assert 'data-region="chat"' in result["page"]
    assert "Not recording" not in result["page"] and 'data-action="mtg-start"' not in result["page"]


def test_it_follows_the_newest_line_until_scrolled_up_and_again_at_the_end(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let segments = [line(1, "one")];
H.routes["/api/live"] = () => live("A", { segments });
go("live");
await H.advance(0);
const box = linesBox();
// At the end (the harness doesn't lay out: the height stays as set).
Object.assign(box, { scrollHeight: 1000, clientHeight: 200, scrollTop: 790 });
segments = [...segments, line(30, "two")];
await tick();
const followed = box.scrollTop;
scrollTo(box, 300); // scrolled up to read
segments = [...segments, line(60, "three")];
await tick();
const kept = box.scrollTop;
await tick(); // nothing new: not drawn again, and left where it is
const still = box.scrollTop;
scrollTo(box, 780); // back at the end
segments = [...segments, line(90, "four")];
await tick();
return { followed, kept, still, resumed: box.scrollTop, shown: box.innerHTML.includes("four") };
""",
        search=PANEL,
    )
    assert result == {"followed": 1000, "kept": 300, "still": 300, "resumed": 1000, "shown": True}


def test_between_meetings_it_offers_start_and_the_last_meetings_chat(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
const day = 24 * 3600 * 1000;
// The last meeting was two days ago: the Meeting page has no chat for it, the panel has.
const created_at = new Date(Date.now() - 2 * day).toISOString();
H.routes["/api/history"] = () =>
  ({ ok: true, items: [meeting(7, { metadata: { title: "Design review" }, created_at })] });
go("live");
await H.advance(0);
const page = nodes.page.innerHTML;
await click({ action: "mtg-start" });
await confirmRecordConsent();
await H.advance(0);
return { page, reads: chatReads(), started: H.sent("/api/meeting/start").map((r) => r.body) };
""",
        search=PANEL,
    )
    assert "Not recording" in result["page"]
    assert 'data-action="mtg-start"' in result["page"] and "Start meeting" in result["page"]
    assert "Last meeting: Design review" in result["page"]
    assert 'data-region="chat"' in result["page"] and 'data-region="lp-lines"' not in result["page"]
    assert result["reads"] == ["transcript_id=7"]
    assert result["started"] == [{}]


def test_with_no_meeting_yet_there_is_no_chat(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
go("live");
await H.advance(0);
return { page: nodes.page.innerHTML, reads: chatReads() };
""",
        search=PANEL,
    )
    assert "Not recording" in result["page"] and "Start meeting" in result["page"]
    assert 'data-region="chat"' not in result["page"]
    assert result["reads"] == []


def test_a_meeting_starting_and_ending_redraws_the_panel_and_keeps_the_question(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let now = { ok: true, active: false };
let meetings = [];
H.routes["/api/live"] = () => now;
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
go("live");
await H.advance(0);
const idle = nodes.page.innerHTML.includes("Not recording");
now = live("B", { segments: [line(1, "hello")] });
await tick();
const recording = Boolean(linesBox()) && !nodes.page.innerHTML.includes("Not recording");
// A question half typed as the meeting is saved stays, in the saved meeting's chat.
onInput({ target: { dataset: { input: "chat-q" }, value: "What did we" } });
now = { ok: true, active: false };
meetings = [meeting(9)];
S.meetings = null;
await load("live", { fresh: true });
await H.advance(0);
return { idle, recording, reads: chatReads(), draft: S.chat.draft,
  saved: nodes.page.innerHTML.includes("Not recording") };
""",
        search=PANEL,
    )
    assert result["idle"] and result["recording"] and result["saved"]
    assert result["reads"] == ["started_at=B", "transcript_id=9"]
    assert result["draft"] == "What did we"


def test_a_private_meeting_keeps_the_chats_own_rules(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", { private: true, segments: [line(1, "hello")] });
H.routes["/api/meeting/chat"] = () => ({ ok: true, thread: null, busy: false, private: true,
  model: null,
  unavailable: "This meeting is private, so Talkies won't send it to Claude Code or Codex." });
go("live");
await H.advance(0);
return nodes.page.querySelector('[data-region="chat"]').innerHTML;
""",
        search=PANEL,
    )
    # The service decides who may answer: nobody here, so there is nothing to type into.
    assert "This meeting is private" in result
    assert 'data-input="chat-q"' not in result


def test_settings_offer_the_live_panel_switch_with_the_meetings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  switches: { stop_with_call: true, open_live_panel: false } } });
await loadSettings();
go("settings");
await H.advance(0);
const html = nodes.page.innerHTML;
const meetings = html.slice(html.indexOf("<h2>Meetings</h2>"));
const end = meetings.indexOf("</div></div>", meetings.indexOf("open_live_panel")) + 12;
return { mac: meetings.slice(0, end) };
""",
    )
    assert "Opens the live panel when a meeting starts" in result["mac"]
    assert 'data-key="open_live_panel"' in result["mac"]
    assert 'aria-checked="false"' in result["mac"]
    assert "⌃⌘L" in result["mac"]


def test_the_shortcuts_page_lists_the_live_panel_key_on_the_mac(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
go("shortcuts");
await H.advance(0);
return nodes.page.querySelector('[data-region="keys"]').innerHTML;
""",
    )
    assert "Live panel" in result and ">L<" in result


def test_copy_all_the_last_five_minutes_or_one_line(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", { segments: [line(1, "one"), line(3, "and more"),
  line(40, "Sure.", { speaker: "you" })] });
go("live");
await H.advance(0);
const page = nodes.page.innerHTML;
const lines = linesBox().innerHTML;
await click({ action: "lp-copy" });
await click({ action: "lp-copy", minutes: "5" });
await click({ action: "lp-copy-line", start: "1", end: "6" });
await H.advance(0);
return { page, lines, sent: H.sent("/api/meeting/transcript/copy").map((r) => r.body),
  toast: nodes.toast.textContent };
""",
        search=PANEL,
    )
    assert 'data-action="lp-copy"' in result["page"] and "Last 5 min" in result["page"]
    # Each line its own Copy, spanning the line as the window joins it (1 s to 6 s here).
    assert result["lines"].count('data-action="lp-copy-line"') == 2
    assert 'data-start="1" data-end="6"' in result["lines"]
    assert 'data-start="40" data-end="43"' in result["lines"]
    assert result["sent"] == [
        {"started_at": "A"},
        {"minutes": 5, "started_at": "A"},
        {"start": 1, "end": 6, "started_at": "A"},
    ]
    assert result["toast"] == "Copied"


def test_the_meeting_page_lines_have_no_copy_buttons(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", { segments: [line(1, "one")] });
go("meetings");
await H.advance(0);
return nodes.page.querySelector('[data-region="mtg-lines"]').innerHTML;
""",
    )
    assert "one" in result and "lp-copy-line" not in result


def test_a_copy_the_service_refuses_says_why(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
H.routes["/api/live"] = () => live("A", { segments: [line(1, "one")] });
H.routes["/api/meeting/transcript/copy"] = () =>
  ({ ok: false, error: "That meeting has ended: nothing copied" });
go("live");
await H.advance(0);
await click({ action: "lp-copy" });
return { text: nodes.toast.textContent, tone: nodes.toast.dataset.tone };
""",
        search=PANEL,
    )
    assert result == {"text": "That meeting has ended: nothing copied", "tone": "error"}


def test_the_panel_says_once_how_assistants_can_follow_the_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
go("live");
await H.advance(0);
const idle = nodes.page.innerHTML;
H.routes["/api/live"] = () => live("A", { segments: [line(1, "one")] });
await tick();
return { idle, live: nodes.page.innerHTML };
""",
        search=PANEL,
    )
    for html in result.values():
        assert html.count("once you connect them in Settings") == 1 and "Claude Code" in html
