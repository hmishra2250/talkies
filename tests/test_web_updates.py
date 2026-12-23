"""Settings' Updates group (web/js/updates.js): nothing is asked of GitHub until a click, what a
release says is shown as text, and each kind of install gets its own next step."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

PAGE = """
let update = { state: "idle", percent: 0, error: "", name: "", shown_at: null,
  build: "0.1.0+400.g0a0a0a0a0", kind: "deb", release: null, by_hand: "", command: "" };
const release = { name: "Talkies 0.2.0", tag: "v0.2.0", build: "0.2.0+412.g1b1b1b1b1",
  notes: "## New\\n- **Faster** notes\\n<img src=x onerror=alert(1)>",
  page: "https://github.com/hmishra2250/talkies/releases/tag/v0.2.0",
  preview: false, published: "2026-12-20T10:00:00Z", size: 82000000 };
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  switches: { paste: true, check_for_updates: false }, options: {} } });
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle",
  update: { state: update.state, percent: update.percent, shown_at: update.shown_at,
    waiting: update.waiting } } });
H.routes["/api/update"] = () => ({ ok: true, update });
for (const step of ["check", "download", "cancel", "install", "copy"])
  H.routes[`/api/update/${step}`] = () => ({ ok: true, started: true, update });
const click = (step) => onClick({ target: { closest: (sel) =>
  (sel === "[data-action]" ? { dataset: { action: "update", step } } : null) } });
const shown = async (next) => { update = { ...update, ...next }; await loadUpdate();
  return region("updates").innerHTML; };
const posts = () => H.requests.filter((r) => r.method === "POST").map((r) => r.path);
go("settings");
await H.advance(0);
"""


def test_settings_asks_nothing_until_the_button_is_clicked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await H.advance(60000);
settingsAction("set-more", { dataset: { id: "check_for_updates" } }); // its "i"
const before = { page: nodes.page.innerHTML, posts: posts() };
update = { ...update, state: "checking" };
await click("check");
const checking = region("updates").innerHTML;
update = { ...update, state: "current", release };
await loadHealth(); // boot's timer asks every second while a check or download runs
await H.advance(0);
const after = region("updates").innerHTML;
update = { ...update, state: "checking" };
await click("check");
update = { ...update, state: "current" };
await loadHealth(); // boot's timer asks every second while a check or download runs
await H.advance(0);
return { before, checking, posts: posts(), after, again: region("updates").innerHTML };
""",
    )
    before = result["before"]
    assert before["posts"] == []
    assert "Talkies 0.1.0+400.g0a0a0a0a0" in before["page"]
    assert "Checks for updates once a day" in before["page"]
    assert (
        'aria-checked="false" data-action="option" data-key="check_for_updates"' in (before["page"])
    )
    assert "GitHub sees this computer’s network address" in before["page"]
    assert "Asking GitHub…" in result["checking"] and "disabled" in result["checking"]
    assert result["posts"] == ["/api/update/check"] * 2
    assert result["again"] == result["after"]  # not left at "Asking GitHub…"
    assert "Up to date. The newest release is Talkies 0.2.0" in result["after"]
    assert "Download" not in result["after"]


def test_a_package_is_downloaded_then_the_command_is_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const available = await shown({ state: "available", release });
await click("download");
const downloading = await shown({ state: "downloading", percent: 41 });
const command = "sudo apt install /home/sam/talkies_0.2.0_amd64.deb";
const ready = await shown({ state: "ready", percent: 100, command });
await click("copy");
return { available, downloading, ready, posts: posts() };
""",
    )
    available = result["available"]
    assert 'data-step="download"' in available and "82 MB, from GitHub" in available
    assert "<b>Faster</b> notes" in available
    assert "<img" not in available and "&lt;img" in available  # notes are text, never markup
    assert 'aria-valuenow="41"' in result["downloading"]
    assert 'data-step="cancel"' in result["downloading"]
    assert "sudo apt install /home/sam/" in result["ready"]
    assert 'data-step="install"' not in result["ready"]
    assert result["posts"] == ["/api/update/download", "/api/update/copy"]


def test_the_mac_app_offers_to_install_what_it_checked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const ready = await shown({ kind: "app", state: "ready", release, error: "Talkies is busy" });
const installing = await shown({ state: "installing", error: "" });
return { ready, installing };
""",
    )
    assert 'data-step="install"' in result["ready"] and "Install and reopen" in result["ready"]
    assert "Talkies is busy." in result["ready"]  # why the last try didn't finish
    assert 'data-step="install"' not in result["installing"]


def test_what_cant_be_checked_links_to_the_release_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const byHand = await shown({ kind: "app", state: "available", release,
  by_hand: "This copy isn’t signed with a Developer ID" });
const source = await shown({ kind: "uv", state: "available", release, by_hand: "",
  command: "uv tool upgrade talkies-local && talkies install" });
const other = await shown({ kind: "other", command: "" });
const failed = await shown({ state: "failed", error: "Couldn’t reach GitHub", release: null });
return { byHand, source, other, failed };
""",
    )
    for shown in (result["byHand"], result["other"]):
        # Asked of the service, which writes down that a page was opened: never a link.
        assert 'data-step="page">Release page' in shown and "href=" not in shown
        assert 'data-step="download"' not in shown and 'data-step="copy"' not in shown
    assert "isn’t signed with a Developer ID" in result["byHand"]
    assert "uv tool upgrade talkies-local &amp;&amp; talkies install" in result["source"]
    assert 'data-step="copy"' in result["source"]
    assert "Couldn’t reach GitHub" in result["failed"] and "Try again" in result["failed"]


def test_the_menus_check_scrolls_settings_to_the_answer_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
let scrolled = 0;
const watch = () => { region("updates").scrollIntoView = () => { scrolled += 1; }; };
watch();
await shown({ state: "current", release });
const unasked = scrolled;
update = { ...update, shown_at: Date.now() / 1000 };
await loadHealth();
await H.advance(0);
watch();
await loadUpdate();
const asked = scrolled;
S.updateScroll = Date.now() - 1; // the few seconds the groups above take to load are over
watch();
scrolled = 0;
await loadUpdate();
return { unasked, asked: asked > 0, later: scrolled };
""",
    )
    assert result == {"unasked": 0, "asked": True, "later": 0}


def test_an_older_service_has_no_updates_group(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/settings"] = () => ({ ok: true, settings: { replacements: [], snippets: [],
  switches: { paste: true }, options: {} } });
go("settings");
await H.advance(0);
return nodes.page.innerHTML.includes("<h2>Updates</h2>");
""",
    )
    assert result is False


def test_an_upgrade_that_waits_for_a_recording_is_said_on_every_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await loadHealth();
const before = nodes.banner.hidden;
// Downloaded here, then installed with apt while something was being recorded.
update = { ...update, state: "ready", release, waiting: "0.2.0+412.g<b>1" };
await loadHealth();
await H.advance(0);
const waiting = { hidden: nodes.banner.hidden, banner: nodes.banner.innerHTML,
  group: region("updates").innerHTML };
update = { ...update, state: "idle", release: null, waiting: "", build: "0.2.0+412.g1" };
await loadHealth();
await H.advance(0);
return { before, waiting, after: nodes.banner.hidden, group: region("updates").innerHTML };
""",
    )
    starts = (
        "It starts when you next open Talkies and nothing is being recorded, transcribed "
        "or written up"
    )
    assert result["before"] is True and result["after"] is True
    waiting = result["waiting"]
    assert waiting["hidden"] is False
    assert f"An update to Talkies is installed. {starts}." in waiting["banner"]
    assert "Talkies 0.1.0+400.g0a0a0a0a0" in waiting["group"]
    assert f"Talkies 0.2.0+412.g&lt;b&gt;1 is installed. {starts}" in waiting["group"]
    assert "Download" not in waiting["group"] and "data-action" not in waiting["group"]
    assert "Talkies 0.2.0+412.g1" in result["group"] and "Check for updates" in result["group"]
