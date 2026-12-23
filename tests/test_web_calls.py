"""Calls in the window, the menu bar and the tray: one that isn't being recorded says so for as
long as it lasts, Settings says what became of the last ones, and a call that came back can be
joined with the part before it."""

from __future__ import annotations

from pathlib import Path

from test_service import service
from test_web_app import MEETING, run_page

from talkies import linux_tray, macos_app
from talkies.dashboard import _DashboardContext

ON = """
S.service = { ok: true, state: "idle", model_ready: true, call_unrecorded: { app: "Zoom" } };
"""


def test_a_call_not_recorded_is_said_on_every_page_that_does_not_show_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        ON
        + """
S.live = { active: false, detected: "Zoom" };
const at = async (page) => { go(page); await H.advance(0); renderStatus();
  return nodes.banner.hidden ? "" : nodes.banner.innerHTML; };
const pages = {};
for (const page of ["home", "history", "meetings"]) pages[page] = await at(page);
S.service = { ...S.service, call_unrecorded: null };
return { ...pages, after: await at("home") };
""",
    )
    for page in ("home", "history"):
        assert "Zoom call in progress, not recorded." in result[page]
        assert 'data-action="mtg-start"' in result[page]
    assert result["meetings"] == "" and result["after"] == ""


def test_the_menu_bar_and_the_tray_show_it_and_keep_record_in_reach() -> None:
    status = {"ok": True, "state": "idle", "meeting_detected": "Zoom"}
    state = macos_app.menu_state({**status, "call_unrecorded": {"app": "Zoom"}})
    assert (state.kind, state.title) == ("call", "Zoom call, not recorded")
    assert "Open the menu to record it" in state.tooltip
    assert linux_tray.tray_icon(state) == "talkies-tray-call"
    items = {item.title: item for item in macos_app.menu_items(state, status)}
    assert items["Record Zoom Meeting"].enabled
    # Recorded, or over: as before.
    assert macos_app.menu_state({**status, "call_unrecorded": None}).kind == "ready"
    recording = {**status, "state": "recording", "mode": "meeting"}
    assert macos_app.menu_state(recording).kind == "recording"


def test_settings_say_what_became_of_the_last_calls(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.calls.log.decided("Zoom", "offered")
    instance.calls.log.ended("Zoom", "window", 2.0)
    context = _DashboardContext.from_target(instance)
    (call,) = context.settings()["calls"]
    assert call["text"].startswith("Zoom call at ") and call["text"].endswith("not recorded")
    result = run_page(
        tmp_path,
        """
const settings = { calls: [{ at: "x", text: "Zoom call at 19:31: offered, <not> recorded" }] };
return { rows: recentCallRows(settings), none: recentCallRows({}) };
""",
    )
    assert "Recent calls" in result["rows"][0] and "&lt;not&gt; recorded" in result["rows"][0]
    assert result["none"] == []


def test_a_call_that_came_back_can_be_joined_from_its_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + """
const follows = { id: 7, ended: "2026-12-23T10:00:00+00:00", began: "2026-12-23T10:00:38+00:00" };
const first = meeting(7), second = meeting(8, { metadata: { follows } });
const same = meeting(9, { metadata: { follows: { ...follows, same: true } } });
S.hist.items = [second, first]; S.hist.loaded = true; S.sel = 8;
const before = detailCard(second);
H.routes["/api/meeting/join"] = () => ({ ok: true, transcript_id: 7 });
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: first });
await joinParts(8, 7);
return { before, plain: detailCard(first), same: detailCard(same), selected: shownItem()?.id,
  sent: H.sent("/api/meeting/join").map((r) => r.body), toast: nodes.toast.textContent };
""",
    )
    assert "38 seconds after the one before it ended" in result["before"]
    assert 'data-action="join-parts" data-id="8" data-first="7"' in result["before"]
    assert "join-parts" not in result["plain"]
    assert "joins the two in a moment" in result["same"] and "join-parts" not in result["same"]
    assert result["sent"] == [{"transcript_id": 8}] and result["selected"] == 7
    assert result["toast"].startswith("Joined")
