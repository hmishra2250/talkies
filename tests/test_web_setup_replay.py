"""First launch after a reinstall, live permission checks and proof of an external paste."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_setup import REHEARSAL, SETUP

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def test_reinstall_starts_quietly_even_with_saved_history_and_cached_model(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
count = 28;
setup.state = "started";
setup.access.forEach(item => item.state = "allowed");
setup.talk_key.works = true;
await open();
await H.advance(1500);
const first = { step: S.step, panel: part("step-main"), main: all(), requests: asked() };
await click({ action: "setup-next" });
await H.advance(900);
const second = { step: S.step, requests: asked() };
await click({ action: "setup-next" });
await H.advance(400);
return { first, second, third: S.step, progress: setup.steps,
  prompts: H.sent("/api/setup/access").length, downloads: H.sent("/api/model/download").length };
""",
    )
    assert result["first"]["step"] == "model"
    assert "Welcome to Talkies" in result["first"]["main"]
    assert "Parakeet v3 is ready" in result["first"]["panel"]
    assert result["first"]["requests"] == []
    assert result["second"] == {"step": "access", "requests": []}
    assert result["third"] == "microphone" and result["progress"] == ["microphone"]
    assert result["prompts"] == result["downloads"] == 0


@pytest.mark.parametrize("state", ["needed", "limited", "unasked"])
def test_returning_profiles_offer_focused_recovery_without_forcing_it(
    tmp_path: Path, state: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f'setup.access[2].state = "{state}";'
        + """
count = 21;
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key.works = true;
setup.state = "done";
setup.steps = ["microphone", "key", "try", "elsewhere", "paste-verified"];
await open();
await loadHealth();
const before = { title: S.status.title, banner: nodes.banner.innerHTML,
  hidden: nodes.banner.hidden, opened: Boolean(region("setup")) };
await click({ action: "access-review" });
before.sheet = accessSheet.innerHTML;
await click({ action: "access-close" });
await click({ action: "setup-repair" });
await H.advance(1000);
const repair = { steps: setupSteps().map(([key]) => key), step: S.step,
  heard: stepDone("microphone"), pressed: stepDone("key"), live: asked() };
await click({ action: "setup-leave" });
await H.advance(0);
const closed = Boolean(region("setup"));
setup.access[2].state = "allowed";
S.setupAt = 0;
await pollHome();
return { before, repair, closed, after: nodes.banner.hidden,
  permissions: H.sent("/api/setup/access").length };
""",
    )
    assert result["before"]["title"] != "Ready" and not result["before"]["opened"]
    assert not result["before"]["hidden"]
    assert "access-review" in result["before"]["banner"]
    assert "Microphone" in result["before"]["banner"]
    assert "Privacy_" not in result["before"]["banner"]
    assert ("Privacy_Microphone" in result["before"]["sheet"]) is (state != "unasked")
    assert result["repair"] == {
        "steps": ["model", "access", "microphone", "key", "try"],
        "step": "access",
        "heard": False,
        "pressed": False,
        "live": [],
    }
    assert not result["closed"] and result["after"]
    assert result["permissions"] == 0


def test_only_the_requested_permission_is_asked_once_then_settings_is_available(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
H.routes["/api/setup/access"] = () => ({ ok: true });
await open();
await H.advance(1000);
const initial = H.sent("/api/setup/access").length;
for (const key of ["microphone", "input_monitoring", "input_monitoring"])
  await click({action:"setup-access",key});
return { initial, requests:H.sent("/api/setup/access").map(r=>r.body), main:part("step-main") };
""",
    )
    assert result["initial"] == 0
    assert result["requests"] == [{"key": "input_monitoring"}]
    assert "Privacy_ListenEvent" in result["main"]
    assert 'data-key="accessibility"' in result["main"]


def test_unrelated_typing_does_not_prove_a_paste_or_overwrite_the_draft(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
await dictate();
field().value = "I typed this myself.";
await H.advance(1200);
return { value: field().value, state: part("step-state"), progress: setup.steps };
""",
    )
    assert result["value"] == "I typed this myself."
    assert "couldn’t confirm the paste" in result["state"]
    assert result["progress"] == []


@pytest.mark.parametrize(
    ("status", "action", "verified"),
    [
        ("pasted", "", True),
        ("pasted", "setup-external-copy", False),
        ("pasted", "setup-external-no", False),
        ("saved", "", False),
    ],
)
def test_live_checks_require_confirmed_automatic_delivery(
    tmp_path: Path, status: str, action: str, verified: bool
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'heard.status = "{status}"; const action = "{action}";'
        + """
H.routes["/api/transcripts/7/paste"] = () => ({ok:true});
await step("microphone");
await H.advance(300);
await step("key");
await H.advance(300);
live.key_presses++;
await H.advance(300);
await step("try");
await H.advance(300);
document.hasFocus = () => false;
await dictate();
await H.advance(1000);
const before = { pending: pendingCheck(), status: S.status.title, done: isDone("try") };
if (action) await click({action, id:"7"});
await click({action:"setup-external-yes", id:"7"});
const after = { pending: pendingCheck(), status: S.status.title, done: isDone("try"),
  on: part("step-on") };
await click({action:"setup-done"});
await H.advance(0);
return { before, after, progress: setup.steps, status: S.status.title };
""",
    )
    assert result["before"] == {"pending": "try", "status": "Setting up", "done": False}
    assert result["after"]["done"] is verified
    assert (result["after"]["status"] == "Ready") is verified
    assert ("Go to Home" in result["after"]["on"]) is verified
    assert ("paste-verified" in result["progress"]) is verified
    assert "updates-2026-12" in result["progress"]
