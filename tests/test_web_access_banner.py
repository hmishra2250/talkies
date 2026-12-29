"""Permission failures stay visible after setup and on every working page."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_setup import SETUP

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

READY = (
    SETUP
    + """
root.dataset.skin = "mac";
setup.state = "done";
count = 42;
setup.access.forEach((item) => { item.state = "allowed"; });
setup.talk_key.works = true;
service.permissions = { accessibility: true, input_monitoring: true };
await open();
"""
)


@pytest.mark.parametrize("page", ["home", "history", "notes", "meetings", "dictionary"])
def test_lost_microphone_access_has_a_persistent_action_on_every_page(
    tmp_path: Path, page: str
) -> None:
    result = run_page(
        tmp_path,
        READY
        + f'go("{page}");'
        + """
await H.advance(0);
setup.access[2].state = "needed";
await loadSetup();
renderBanner();
const first = nodes.banner.innerHTML;
renderBanner();
return { first, same: first === nodes.banner.innerHTML, visible: !nodes.banner.hidden,
  setup: Boolean(region("setup")), changed: H.sent("/api/setup").length,
  requested: H.sent("/api/setup/access").length, tone: nodes.banner.dataset.tone };
""",
    )
    assert result["visible"] and result["same"] and not result["setup"]
    assert "Microphone" in result["first"] and "hear your voice" in result["first"]
    assert 'data-action="setup-repair"' in result["first"]
    assert 'data-action="access-recheck"' in result["first"]
    assert "Privacy_Microphone" in result["first"]
    assert result["tone"] == "error"
    assert result["changed"] == result["requested"] == 0


def test_missing_health_access_is_visible_on_home_before_setup_refresh(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
service.permissions.accessibility = false;
await loadHealth();
return { html: nodes.banner.innerHTML, visible: !nodes.banner.hidden, fixes: homeFix() };
""",
    )
    assert result["visible"]
    assert "Accessibility" in result["html"] and "paste at your cursor" in result["html"]
    assert "Privacy_Accessibility" in result["html"]
    assert "Dictation needs permission" not in result["fixes"]


def test_recheck_clears_only_after_both_access_snapshots_are_healthy(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
setup.access[0].state = "needed";
service.permissions.input_monitoring = false;
await loadSetup();
await loadHealth();
const blocked = !nodes.banner.hidden;
service.permissions.input_monitoring = true;
await click({ action: "access-recheck" });
const still = !nodes.banner.hidden;
setup.access[0].state = "allowed";
await click({ action: "access-recheck" });
return { blocked, still, recovered: nodes.banner.hidden,
  requests: H.sent("/api/setup/access").length,
  progress: setup.state };
""",
    )
    assert result == {
        "blocked": True,
        "still": True,
        "recovered": True,
        "requests": 0,
        "progress": "done",
    }


def test_optional_access_and_disabled_talk_key_do_not_raise_false_blockers(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
setup.talk_key.on = false;
setup.access[0].state = "needed";
setup.access.push({ key: "screen_recording", state: "needed" },
  { key: "calendar", state: "needed" });
service.permissions = { accessibility: true, input_monitoring: false, screen_recording: false };
await loadSetup();
await loadHealth();
return { hidden: nodes.banner.hidden, title: S.status.title };
""",
    )
    assert result["hidden"] and result["title"] == "Talk key off"


def test_linux_partial_paste_and_keyboard_login_explain_what_is_blocked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
root.dataset.skin = "gnome";
setup.platform = "wayland";
service.permissions = undefined;
setup.access = [{ key: "keyboards", state: "needed", log_in_again: true },
 { key: "paste", state: "limited", detail: "The keyboard is shared, but the clipboard is not." }];
await loadSetup();
return { html: nodes.banner.innerHTML, visible: !nodes.banner.hidden };
""",
    )
    assert result["visible"]
    assert "Keyboard" in result["html"] and "Pasting" in result["html"]
    assert "log in again" in result["html"]
    assert "Ctrl+Super+Space" in result["html"]
    assert "clipboard is not" in result["html"]
    assert "x-apple" not in result["html"]


def test_nonhome_health_poll_refreshes_permission_status_without_reopening_setup(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
go("history");
await H.advance(0);
setup.access[2].state = "needed";
S.setupAt = 0;
await poll();
return { html: nodes.banner.innerHTML, visible: !nodes.banner.hidden,
  setup: Boolean(region("setup")), page: S.page };
""",
    )
    assert result["visible"] and "Microphone" in result["html"]
    assert not result["setup"] and result["page"] == "history"


def test_older_health_completion_cannot_replace_new_verified_permissions(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
let release;
H.routes["/api/health"] = () => new Promise((done) => { release = done; });
const earlier = loadHealth();
await H.settle();
H.routes["/api/health"] = () => ({ ok: true, service: { ...service,
  permissions: { accessibility: false, input_monitoring: true } } });
await loadHealth();
release({ ok: true, service });
await earlier;
return { visible: !nodes.banner.hidden, granted: S.service.permissions.accessibility };
""",
    )
    assert result == {"visible": True, "granted": False}


def test_failed_explicit_recheck_keeps_the_blocker_and_explains_the_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
setup.access[2].state = "needed";
await loadSetup();
H.routes["/api/setup"] = () => ({ ok: false, error: "Temporarily unavailable" });
await click({ action: "access-recheck" });
return { visible: !nodes.banner.hidden, html: nodes.banner.innerHTML,
  error: nodes.toast.textContent, tone: nodes.toast.dataset.tone,
  granted: S.setup.access[2].state };
""",
    )
    assert result["visible"] and "Microphone" in result["html"]
    assert result["error"] == "Couldn’t recheck access. Try again."
    assert result["tone"] == "error" and result["granted"] == "needed"


def test_restart_requirement_cannot_report_ready_before_setup_catches_up(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
service.needs_restart = true;
await loadHealth();
return { visible: !nodes.banner.hidden, html: nodes.banner.innerHTML,
  status: S.status, setupRestart: S.setup.talk_key.needs_restart };
""",
    )
    assert result["visible"] and "Restart Talkies to use keyboard access" in result["html"]
    assert result["status"]["state"] != "ready"
    assert result["status"]["detail"] == "Talkies needs a restart"
    assert result["setupRestart"] is False


def test_no_hold_hint_or_paste_promise_until_the_mac_mic_is_available(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
setup.access[2].state = "unasked";
await loadSetup();
const waiting = {big:talkBig(),small:talkSmall()};
setup.access[2].state = "allowed";
await loadSetup();
return {waiting,big:talkBig(),small:talkSmall()};
""",
    )
    assert result["waiting"]["small"] == ""
    assert "Hold" not in result["waiting"]["big"]
    assert "Hold" in result["small"] and "Hold" in result["big"]


def test_key_and_paste_disabled_suppress_only_their_own_warnings(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        READY
        + """
setup.talk_key.on = setup.talk_key.paste = false;
setup.access = [{key:'microphone',state:'allowed'}];
service.permissions = {accessibility:false,input_monitoring:false};
await loadSetup();await loadHealth();
const clear=nodes.banner.hidden;
setup.access[0].state="needed";
await loadSetup();
return {clear,html:nodes.banner.innerHTML};
""",
    )
    assert result["clear"] and "Microphone" in result["html"]
    assert "Accessibility" not in result["html"] and "Input Monitoring" not in result["html"]
