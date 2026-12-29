"""Setting up, what to keep, and Home, in the window's page (js/setup.js, js/keep.js, js/home.js).

Run in node as test_web_app.py's tests are. The harness moves the page's timers but not its Date,
so a test in which seconds pass sets the time the page last looked instead.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_web_app import NODE, run_page

import talkies

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# A service that has just been installed, and what the page sends it.
SETUP = """
let setup = { ok: true, state: "", steps: [], platform: "macos",
  access: [{ key: "input_monitoring", state: "needed" }, { key: "accessibility", state: "needed" },
           { key: "microphone", state: "allowed" }],
  talk_key: { on: true, works: false, needs_restart: false } };
let live = { ok: true, key_down: false, key_presses: 0, recording: "", busy: false, latest: 0 };
let service = { state: "idle", model_ready: true, model: "parakeet-tdt-0.6b-v3" };
let count = 0;
let kept = { preset: "custom", days: 30, voices: true,
  audio: { dictation: 14, note: 0, meeting: 0 } };
const items = {};
H.routes["/api/health"] = () => ({ ok: true, service, build: "b1" });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count, by_status: {} } });
H.routes["/api/insights"] = () => ({ ok: true, insights: { words: 12, daily: [],
  first_day: count ? "2026-01-01" : null } });
H.routes["/api/settings"] = () =>
  ({ ok: true, settings: { replacements: [], snippets: [], retention: kept } });
H.routes["/api/hotkey"] = () => ({ ok: true, hotkey: { binding: "Fn", note_key: "n" } });
H.routes["/api/setup"] = ({ method, body }) => {
  if (method === "GET") return { ...setup, steps: [...setup.steps] };
  if (body.state) setup.state = body.state;
  if (body.step) setup.steps.push(body.step);
  return { ok: true };
};
H.routes["/api/setup/live"] = ({ body }) =>
  ({ ...live, ...(body.meter ? { meter: { state: "listening", level: 0.4, heard: true } } : {}) });
const click = (dataset) =>
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? { dataset } : null) } });
const all = (el = nodes.page) => el.innerHTML + [...el.children.values()].map(all).join("");
const part = (name) => region(name)?.innerHTML ?? null;
const step = (name) => click({ action: "setup-step", step: name });
const isDone = (key) => part(`tick-${key}`).includes("tick done");
const done = () => setupSteps().map(([key]) => key).filter(isDone);
const asked = () => H.sent("/api/setup/live").map((r) => r.body);
const field = () => nodes.page.querySelector('[data-input="setup-try"]');
const open = async () => { S.insights.clear(); await refreshAll(); await H.advance(0); };
"""


def test_a_new_talkies_opens_on_setup_and_one_in_use_does_not(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
const fresh = { setup: Boolean(region("setup")), step: S.step, marked: setup.state };
// Closed half way and opened again, by now with a dictation in History: the same place.
count = 1;
setup.steps = ["microphone", "key"];
S.step = "";
S.setup = undefined;
await open();
const again = { setup: Boolean(region("setup")), done: done() };
setup.state = "";
S.setup = undefined;
await open();
const inUse = { setup: Boolean(region("setup")), home: part("home-top"), marked: setup.state };
return { fresh, again, inUse };
""",
    )
    assert result["fresh"] == {"setup": True, "step": "access", "marked": "started"}
    assert result["again"] == {"setup": True, "done": ["model", "microphone"]}
    assert result["inUse"]["setup"] is False
    assert "Finish setting up dictation" in result["inUse"]["home"]
    assert "and talk" not in result["inUse"]["home"]
    assert result["inUse"]["marked"] == ""


def test_setup_can_be_skipped_and_opened_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await click({ action: "setup-leave" });
await H.advance(3000);
const skipped = { setup: Boolean(region("setup")), state: setup.state, live: asked().length };
go("settings");
await H.advance(0);
await click({ action: "setup-open" });
await H.advance(0);
const reopened = { page: S.page, setup: Boolean(region("setup")),
  leave: all().includes("Close setup") };
go("history");
await H.advance(0);
go("home");
await H.advance(0);
return { skipped, reopened, after: Boolean(region("setup")) };
""",
    )
    assert result["skipped"] == {"setup": False, "state": "done", "live": 0}
    assert result["reopened"] == {"page": "home", "setup": True, "leave": True}
    assert result["after"] is False


@pytest.mark.parametrize("action", ["setup-leave", "setup-done"])
@pytest.mark.parametrize("reopened", [False, True])
def test_finishing_setup_keeps_the_rehearsal_until_progress_is_saved(
    tmp_path: Path, action: str, reopened: bool
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"""
setup.state = {json.dumps("done" if reopened else "started")};
await open();
if ({json.dumps(reopened)}) {{
  await click({{ action: "setup-open" }});
  await H.advance(0);
}}
await step("try");
field().value = "My rehearsal is still here.";
onInput({{ target: {{ dataset: {{ input: "setup-try" }}, value: field().value }} }});
let refuse = true;
const save = H.routes["/api/setup"];
H.routes["/api/setup"] = (request) =>
  request.body?.state === "done" && refuse
    ? {{ ok: false, error: "Not enough disk space" }}
    : save(request);
await click({{ action: "{action}" }});
const failed = {{ setup: Boolean(region("setup")), state: setup.state,
  opened: S.setupOpen, value: field()?.value,
  notice: {{ text: nodes.toast.textContent, tone: nodes.toast.dataset.tone }} }};
refuse = false;
await click({{ action: "{action}" }});
return {{ failed, saved: {{ setup: Boolean(region("setup")),
  state: setup.state, opened: S.setupOpen }} }};
""",
    )
    assert result["failed"]["setup"] is True
    assert result["failed"]["state"] == ("done" if reopened else "started")
    assert result["failed"]["opened"] is reopened
    assert result["failed"]["value"] == "My rehearsal is still here."
    assert result["failed"]["notice"]["tone"] == "error"
    assert "Not enough disk space" in result["failed"]["notice"]["text"]
    assert result["saved"] == {"setup": False, "state": "done", "opened": False}


def test_finishing_setup_twice_waits_for_one_save(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await step("try");
let answer;
const save = H.routes["/api/setup"];
H.routes["/api/setup"] = (request) => request.body?.state === "done"
  ? new Promise((resolve) => { answer = () => resolve(save(request)); })
  : save(request);
const first = click({ action: "setup-done" });
await H.advance(0);
const pending = { setup: Boolean(region("setup")), state: setup.state, on: part("step-on") };
const second = click({ action: "setup-leave" });
await H.advance(0);
const requests = H.sent("/api/setup").filter((r) => r.body?.state === "done").length;
if (requests !== 1) return { pending, requests };
answer();
await Promise.all([first, second]);
return { pending, requests, state: setup.state, setup: Boolean(region("setup")) };
""",
    )
    assert result["pending"]["setup"] is True and result["pending"]["state"] == "started"
    assert "disabled" in result["pending"]["on"] and "Saving" in result["pending"]["on"]
    assert result["requests"] == 1
    assert result["state"] == "done" and result["setup"] is False


def test_a_setup_save_that_never_answers_leaves_a_manual_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await step("try");
field().value = "Keep my rehearsal.";
onInput({ target: { dataset: { input: "setup-try" }, value: field().value } });
const save = H.routes["/api/setup"];
let stall = true;
H.routes["/api/setup"] = (request) => request.body?.state === "done" && stall
  ? new Promise(() => {}) : save(request);
let settled = false;
const request = click({ action: "setup-done" }).then(() => { settled = true; });
await H.advance(7000);
const waiting = { settled, on: part("step-on") };
await H.advance(2000);
const failed = { settled, setup: Boolean(region("setup")), value: field()?.value,
  on: part("step-on"), state: setup.state, error: nodes.toast.textContent,
  requests: H.sent("/api/setup").filter((r) => r.body?.state === "done").length };
if (!settled) return { waiting, failed };
await request;
stall = false;
await click({ action: "setup-done" });
return { waiting, failed, retried: { state: setup.state, setup: Boolean(region("setup")),
  requests: H.sent("/api/setup").filter((r) => r.body?.state === "done").length } };
""",
    )
    assert result["waiting"]["settled"] is False
    assert "Saving" in result["waiting"]["on"] and "disabled" in result["waiting"]["on"]
    assert result["failed"]["settled"] is True
    assert result["failed"]["setup"] is True and result["failed"]["state"] == "started"
    assert result["failed"]["value"] == "Keep my rehearsal."
    assert "Talkies isn’t answering" in result["failed"]["error"]
    assert "disabled" not in result["failed"]["on"]
    assert result["failed"]["requests"] == 1
    assert result["retried"] == {"state": "done", "setup": False, "requests": 2}


@pytest.mark.parametrize("words", [0, 7])
def test_setup_explains_text_expiry_once_and_keeps_privacy_discoverable(
    tmp_path: Path, words: int
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f'kept = {{ ...kept, preset: "everything", words: {words} }};'
        + """
await open();
await step("keep");
return part("step-main");
""",
    )
    if words:
        assert "The words of a dictation stay" in result
        assert "The words of dictations can go by themselves too" not in result
    else:
        assert "The words of dictations can go by themselves too" in result
    assert "Privacy" in result or "Settings" in result


@pytest.mark.parametrize("answer", [None, {}])
def test_setup_waits_for_model_status_and_accepts_an_older_working_service(
    tmp_path: Path, answer: dict | None
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"service = {json.dumps(answer)};"
        + """
await open();
await step("model");
const unknown = { done: stepDone("model"), main: part("step-main"), status: part("status-model") };
await step("try");
unknown.try = part("step-state");
// Older services report a running state before the model_ready field was added.
service = { state: "idle", model: "parakeet-tdt-0.6b-v3" };
await loadHealth();
await step("model");
return { unknown, ready: { done: stepDone("model"), main: part("step-main") } };
""",
    )
    assert result["unknown"]["done"] is False
    assert "Waiting for Talkies" in result["unknown"]["status"]
    assert "Checking the speech model" in result["unknown"]["main"]
    assert "Downloaded" not in result["unknown"]["main"]
    assert 'data-action="model-download"' not in result["unknown"]["main"]
    assert "Checking the speech model" in result["unknown"]["try"]
    assert 'data-step="model"' not in result["unknown"]["try"]
    assert result["ready"]["done"] is True
    assert "Downloaded" in result["ready"]["main"]


@pytest.mark.parametrize(("words", "expected"), [(0, "Everything"), (7, "Audio until deleted")])
def test_setup_keep_status_respects_the_separate_expiry_of_dictation_text(
    tmp_path: Path, words: int, expected: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f'kept = {{ ...kept, preset: "everything", words: {words} }};'
        + """
await open();
return part("status-keep");
""",
    )
    assert f">{expected}<" in result


@pytest.mark.parametrize("provider", ["claude-cli", "codex-cli"])
def test_setup_opened_again_does_not_say_nothing_leaves_when_edits_go_to_the_cloud(
    tmp_path: Path, provider: str
) -> None:
    """Only the recording never leaves: a rewrite's words go to the provider chosen in Settings."""

    result = run_page(
        tmp_path,
        SETUP
        + f"""
const settings = H.routes["/api/settings"];
H.routes["/api/settings"] = () => {{
  const answer = settings();
  Object.assign(answer.settings, {{ edit_provider: "{provider}" }});
  return answer;
}};
count = 1;
setup.state = "done";
await open();
await click({{ action: "setup-open" }});
await H.advance(0);
const pages = {{}};
for (const [key] of setupSteps()) {{
  await step(key);
  await H.advance(0);
  pages[key] = all();
}}
return {{ provider: S.settings.edit_provider, pages }};
""",
    )
    assert result["provider"] == provider
    assert "keep" in result["pages"] and "try" in result["pages"]
    for step, page in result["pages"].items():
        assert "Talkies never uploads the recording" in page, step
        claim = re.search(r"(?i)nothing\b[^.<]*\b(upload|leave|sent|send)", page)
        assert claim is None, (step, claim)


def test_a_permission_for_some_apps_only_is_still_to_do(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access[0].state = "allowed";
setup.access[1] = { key: "accessibility", state: "limited", detail: "Pick <every> app." };
setup.access[2].state = "allowed";
await open();
await step("access");
return { status: part("status-access"), main: part("step-main"), done: done() };
""",
    )
    assert "1 of 3 still needed" in result["status"] and "access" not in result["done"]
    assert "Pick &lt;every&gt; app." in result["main"]
    assert "Privacy_Accessibility" in result["main"]


@pytest.mark.parametrize(
    ("missing", "says"),
    [
        (["microphone"], "Until then, Talkies can’t hear what you say."),
        (["accessibility"], "Until then, Talkies can’t write for you."),
        (["input_monitoring"], "Until then, Talkies can’t hear your key."),
        (
            ["input_monitoring", "accessibility", "microphone"],
            "Until then, Talkies can’t hear your key, write for you or hear what you say.",
        ),
    ],
)
def test_the_permissions_step_names_what_does_not_work_yet(
    tmp_path: Path, missing: list[str], says: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"const missing = {json.dumps(missing)};"
        + """
for (const item of setup.access) item.state = missing.includes(item.key) ? "needed" : "allowed";
await open();
await step("access");
return part("step-on");
""",
    )
    assert f">{says}<" in result


def test_after_a_restart_the_window_loads_the_page_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key.needs_restart = true;
await open();
const reloads = () => H.posted.filter((m) => m.reload).length;
const restart = async () => {
  click({ action: "setup-restart" });
  await H.advance(0);
  const waiting = part("step-main").includes("Restarting…");
  await H.advance(1000);
  return waiting;
};
const waiting = await restart();
const before = reloads();
// The new service's key is another one, which this page doesn't have.
H.routes["/api/setup"] = () => ({ ok: false, error: "Open Talkies again", auth: "stale" });
H.statuses["/api/setup"] = 403;
await H.advance(1000);
return { waiting, before, after: reloads(), sent: H.sent("/api/setup/restart").length,
  restarting: S.restarting };
""",
        search="?shell=native",
    )
    assert result["waiting"] is True and result["before"] == 0
    assert result["after"] == 1 and result["sent"] == 1 and result["restarting"] is False


@pytest.mark.parametrize(
    ("answers", "seconds", "says"),
    [
        # It answers as before: something began, and it went on with that.
        ("({ ...setup })", 11, "didn’t restart"),
        # Nothing answers: the old one is closing, or the next one waits for it.
        ("{ throw new TypeError('refused'); }", 45, ""),
        ("{ throw new TypeError('refused'); }", 61, "hasn’t started again"),
    ],
)
def test_a_restart_that_does_not_come_is_waited_for_and_then_said(
    tmp_path: Path, answers: str, seconds: int, says: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"""
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key.needs_restart = true;
await open();
click({{ action: "setup-restart" }});
await H.advance(0);
H.routes["/api/setup"] = () => {answers};
await H.advance({seconds} * 1000);
return {{ toasts: H.posted.filter((m) => m.toast).map((m) => m.toast.text),
  restarting: S.restarting }};
""",
        search="?shell=native",
    )
    assert says in "".join(result["toasts"]) and bool(result["toasts"]) is bool(says)
    assert result["restarting"] is (not says)


def test_any_step_can_be_done_first_and_continue_goes_to_one_still_to_do(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.steps = ["microphone"];
await open();
await step("keep");
const keep = { step: S.step, on: part("step-on") };
await click({ action: "setup-next" });
const after = S.step;
await click({ action: "setup-next" });
return { keep, after, then: S.step };
""",
    )
    assert result["keep"]["step"] == "keep" and "Do this later" in result["keep"]["on"]
    # Past the end it starts again at what was left, and never at what is done.
    assert result["after"] == "try" and result["then"] == "access"


def test_the_microphone_is_listened_to_only_while_its_step_is_open(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await H.advance(500);
const elsewhere = asked().length;
await step("microphone");
await H.advance(300);
const open_ = asked();
const heard = { state: part("step-state"), done: setup.steps.includes("microphone") };
document.hidden = true;
await H.advance(300);
const hidden = asked().slice(open_.length);
document.hidden = false;
await H.advance(100);
const before = asked().length;
go("history");
await H.advance(1000);
return { elsewhere, open: open_, heard, hidden, left: asked().slice(before) };
""",
    )
    assert result["elsewhere"] == 0
    assert result["open"] and all(body == {"meter": True} for body in result["open"])
    assert "Talkies hears you." in result["heard"]["state"] and result["heard"]["done"]
    # Let go of at once, once, when the window is hidden or the page is left.
    assert result["hidden"] == [{}] and result["left"] == [{}]


def test_a_microphone_that_fails_says_why_only_in_talkies_own_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
let meter = { state: "failed", error: "avfoundation: Input/output error -5" };
H.routes["/api/setup/live"] = () => ({ ok: true, meter });
await open();
await step("microphone");
await H.advance(500);
const library = part("step-state");
const says = "Run: sudo apt install ffmpeg. <b>";
meter = { state: "failed", error: says, says };
await click({ action: "setup-mic" });
await H.advance(500);
return { library, own: part("step-state") };
""",
    )
    assert "This microphone won’t open" in result["library"]
    assert "avfoundation" not in result["library"]
    assert "Run: sudo apt install ffmpeg. &lt;b&gt;" in result["own"]
    assert "won’t open" not in result["own"] and "Try again" in result["own"]


def test_macos_is_not_made_to_ask_for_the_microphone_unprompted(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access[2].state = "unasked";
await open();
await step("microphone");
await H.advance(500);
const before = { asked: asked().filter((b) => b.meter).length, offered: part("step-state") };
await click({ action: "setup-mic" });
await H.advance(300);
return { before, after: asked().some((b) => b.meter) };
""",
    )
    assert result["before"]["asked"] == 0
    assert "Allow the microphone" in result["before"]["offered"]
    assert result["after"] is True


def test_an_unasked_microphone_is_pending_and_continue_opens_its_test(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access[0].state = setup.access[1].state = "allowed";
setup.access[2].state = "unasked";
await open();
const permissions = { done: stepDone("access"), status: part("status-access"), on: part("step-on"),
  said: region("setup-say").textContent, requests: asked().length };
await click({ action: "setup-next" });
await H.advance(300);
return { permissions, step: S.step, state: part("step-state"),
  requests: asked().filter((body) => body.meter).length };
""",
    )
    assert "Continue to microphone" in result["permissions"]["on"]
    assert result["permissions"]["done"] is False
    assert "Microphone access not requested" in result["permissions"]["status"]
    assert result["permissions"]["said"] == "Microphone access not requested"
    assert result["permissions"]["requests"] == 0
    assert result["step"] == "microphone"
    assert "Allow the microphone" in result["state"]
    assert "Choose Allow when macOS asks" in result["state"]
    assert result["requests"] == 0


@pytest.mark.parametrize("state", ["needed", "limited", "unasked"])
def test_lost_microphone_permission_clears_saved_readiness(tmp_path: Path, state: str) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"const revoked = {json.dumps(state)};"
        + """
setup.access.forEach((item) => { item.state = "allowed"; });
setup.talk_key.works = true;
setup.steps = ["microphone", "key"];
await open();
await step("microphone");
await H.advance(300);
const before = stepDone("microphone");
setup.access[2].state = revoked;
await loadSetup();
S.micAsked = false;
updateSetup();
return { before, done: stepDone("microphone"), state: part("step-state"),
  said: region("setup-say").textContent, wants: setupWants() };
""",
    )
    assert result["before"] is True
    assert result["done"] is False
    assert "Talkies hears you" not in result["state"]
    assert "Talkies hears you" not in result["said"]
    assert result["wants"] is None
    assert ("Allow the microphone" if state == "unasked" else "Open Settings") in result["state"]


@pytest.mark.parametrize("failure", ["disabled", "deaf", "restart", "permission"])
def test_a_previous_key_test_does_not_hide_lost_keyboard_access(
    tmp_path: Path, failure: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"const failure = {json.dumps(failure)};"
        + """
setup.access.forEach((item) => { item.state = "allowed"; });
setup.talk_key.works = true;
setup.steps = ["key"];
await open();
await step("key");
S.keySeen = true;
updateSetup();
const before = { done: stepDone("key"), state: part("step-state") };
if (failure === "disabled") setup.talk_key.on = false;
if (failure === "deaf") setup.talk_key.works = false;
if (failure === "restart") setup.talk_key.needs_restart = true;
if (failure === "permission") setup.access[0].state = "needed";
await loadSetup();
updateSetup();
return { before, done: stepDone("key"), state: part("step-state"),
  said: region("setup-say").textContent };
""",
    )
    assert result["before"]["done"] is True
    assert "Talkies hears" in result["before"]["state"]
    assert result["done"] is False
    assert "Talkies hears" not in result["state"]
    assert result["said"] == "Talkies can’t hear your key yet"


def test_wayland_partial_paste_permission_offers_an_explicit_second_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.platform = "wayland";
setup.access = [{ key: "keyboards", state: "allowed" },
  { key: "paste", state: "limited", detail: "Allow <Clipboard Access> when asked." }];
await open();
await step("access");
const before = { done: stepDone("access"), main: part("step-main") };
await click({ action: "setup-paste" });
return { before, requests: H.sent("/api/setup/paste").length };
""",
        search="?skin=gnome",
    )
    assert result["before"]["done"] is False
    assert "Allow &lt;Clipboard Access&gt; when asked." in result["before"]["main"]
    assert ">Ask again<" in result["before"]["main"]
    assert result["requests"] == 1


def test_the_talk_key_lights_its_keycap_and_ticks_the_step(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access.forEach((item) => { item.state = "allowed"; });
setup.talk_key.works = true;
live.key_presses = 4; // pressed before, in other apps
await open();
await step("key");
await H.advance(200);
const before = { press: part("press"), done: done().includes("key") };
live = { ...live, key_down: true, key_presses: 5 };
await H.advance(200);
const down = part("press");
live = { ...live, key_down: false };
await H.advance(200);
return { before, down, after: { press: part("press"), state: part("step-state") },
  done: setup.steps, sent: asked()[0] };
""",
    )
    assert "lit" not in result["before"]["press"] and result["before"]["done"] is False
    assert "lit" in result["down"] and "lit" not in result["after"]["press"]
    assert "Talkies hears" in result["after"]["state"]
    assert result["done"] == ["key"] and result["sent"] == {"key": True}


def test_a_permission_ticks_itself_and_a_restart_is_asked_for_only_when_needed(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
const look = async () => { S.setupAt = 0; await H.advance(600); };
await open();
await click({action:"access-help"});
const first = { status: part("status-access"), main: part("step-main") };
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key.needs_restart = true;
await look();
const stuck = { status: part("status-access"), main: part("step-main"), done: done() };
setup.talk_key = { on: true, works: true, needs_restart: false };
await look();
return { first, stuck, fine: { main: part("step-main"), done: done() } };
""",
    )
    assert "2 of 3 still needed" in result["first"]["status"]
    assert 'data-action="setup-access" data-key="input_monitoring"' in result["first"]["main"]
    # An update can leave a switch on that no longer counts, and nothing in macOS says so.
    assert "Turn its switch off and on again" in result["first"]["main"]
    assert "Restart Talkies to use the new permissions" in result["stuck"]["main"]
    assert "needs a restart" in result["stuck"]["status"]
    assert "access" not in result["stuck"]["done"]
    assert "Restart" not in result["fine"]["main"] and "access" in result["fine"]["done"]


def test_a_restart_that_talkies_does_by_itself_is_said_and_not_asked_for(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key = { on: true, works: false, needs_restart: true };
setup.starting_again = true;
S.setupAt = 0;
await H.advance(600);
const access = { status: part("status-access"), main: part("step-main"), done: done(),
  line: nodes.banner.hidden ? "" : nodes.banner.innerHTML };
await step("key");
return { access, key: part("step-state") };
""",
    )
    access = result["access"]
    assert "Starting again" in access["status"] and "access" not in access["done"]
    assert "Talkies is starting again to apply the permission change" in access["line"]
    assert "Restart Talkies" not in access["main"] and "Restart Talkies" not in result["key"]


def test_the_talk_key_step_says_what_the_restart_waits_for(tmp_path: Path) -> None:
    """Accessibility allowed while the speech model downloads: Talkies starts again only then."""

    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key = { on: true, works: false, needs_restart: true };
setup.starting_again = true;
service = { ...service, model_ready: false, model_download: { state: "downloading", percent: 40 } };
await open();
await step("key");
const waits = part("step-state");
service = { ...service, model_ready: true, model_download: {} };
await open();
await step("key");
return { waits, then: part("step-state") };
""",
    )
    assert "Talkies starts again when the speech model is here" in result["waits"]
    assert "Restart Talkies" not in result["waits"]
    assert result["then"] == ""  # the line above the page says that it is starting again


def test_on_wayland_the_step_says_what_to_run_and_x11_has_no_such_step(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access = [
  { key: "keyboards", state: "needed", log_in_again: false,
    command: "sudo usermod -aG input $USER" },
  { key: "paste", state: "needed", asking: false }];
await open();
const needed = part("step-main");
setup.access[0].log_in_again = true;
setup.access[1].asking = true;
S.setupAt = 0;
await H.advance(600);
const joined = part("step-main");
setup.access = [];
S.setupAt = 0;
await H.advance(600);
return { needed, joined, x11: setupSteps().map(([key]) => key), step: S.step };
""",
        search="?skin=gnome",
    )
    assert "sudo usermod -aG input $USER" in result["needed"] and "Ask now" in result["needed"]
    assert "usermod" not in result["joined"] and "Log out and back in" in result["joined"]
    assert "restart the computer" in result["joined"]  # that login may not have been a new one
    # GNOME's dialog lets nobody choose Share before its first switch is on. The way through it
    # stays in sight while the dialog is open.
    for shown in (result["needed"], result["joined"]):
        assert "turn on Allow Remote Interaction" in shown and "choose Share" in shown
    assert "Waiting for your answer" in result["joined"]
    assert "access" not in result["x11"]


def test_no_two_of_the_windows_scripts_name_a_function_alike() -> None:
    """They share one scope: the later script's would quietly stand in for the other's."""

    web = Path(talkies.__file__).parent / "web"
    places: dict[str, list[str]] = {}
    for script in re.findall(r'<script src="([^"]+)"', (web / "index.html").read_text("utf-8")):
        text = (web / script).read_text("utf-8")
        for name in re.findall(r"^(?:async )?function\*? (\w+)", text, re.M):
            places.setdefault(name, []).append(script)
    assert len(places) > 100
    assert {name: found for name, found in places.items() if len(found) > 1} == {}


def test_the_download_is_shown_and_said_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
service = { state: "idle", model_ready: false, model_needed: "parakeet-tdt-0.6b-v3",
  model_size: 2508532829, model_download: null };
await open();
const missing = { status: part("status-model"), main: part("step-main") };
const said = [];
for (const percent of [10, 11, 12]) {
  service = { ...service, model_download: { state: "downloading", percent, done: percent * 25e6,
    total: 2508532829, model: "parakeet-tdt-0.6b-v3" } };
  await loadHealth();
  said.push(region("setup-say").textContent);
}
const going = { main: part("step-main"), on: part("step-on"), said };
service = { ...service, model_download: { state: "failed", error: "The connection was lost" } };
await loadHealth();
return { missing, going, failed: part("step-main"), status: part("status-model") };
""",
    )
    assert "2.5 GB to download" in result["missing"]["status"]
    assert ">Download</button>" in result["missing"]["main"]
    assert 'aria-valuenow="12"' in result["going"]["main"]
    assert '<span class="s">300 MB of 2.5 GB</span>' in result["going"]["main"]
    assert "Continue" in result["going"]["on"]  # nothing more to do here
    assert set(result["going"]["said"]) == {"Downloading the speech model"}  # not every percent
    assert "The connection was lost" in result["failed"] and "Try again" in result["failed"]
    assert "The download stopped" in result["status"]


def test_the_sidebar_names_no_key_that_cannot_be_heard_yet(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
const at = async () => {
  S.setupAt = 0;
  await H.advance(3000);
  await loadHealth();
  return { ...S.status };
};
const needed = await at();
setup.access.forEach((item) => { item.state = "allowed"; });
setup.talk_key = { on: true, works: false, needs_restart: true };
const restart = await at();
setup.talk_key = { on: true, works: true, needs_restart: false };
return { needed, restart, allowed: await at() };
""",
    )
    needed = {"state": "busy", "title": "Almost ready", "detail": "Permissions still needed"}
    assert result["needed"] == needed
    assert result["restart"] == {**needed, "detail": "Talkies needs a restart"}
    assert result["allowed"]["title"] == "Setting up"
    assert result["allowed"]["detail"] == "Test the microphone"


def test_why_a_download_was_refused_stays_until_the_next_press(tmp_path: Path) -> None:
    refusal = "Not downloaded: “Never send anything” is on (Settings, Privacy)"
    result = run_page(
        tmp_path,
        SETUP
        + f"""
service = {{ state: "idle", model_ready: false, model_needed: "parakeet-tdt-0.6b-v3",
  model_size: 2508532829, model_download: null }};
const seen = [];
let answer = {{ ok: false, error: {json.dumps(refusal)} }};
H.routes["/api/model/download"] = () => {{
  seen.push({{ main: part("step-main"), said: region("setup-say").textContent }});
  return answer;
}};
await open();
await click({{ action: "model-download" }});
await H.advance(60 * 1000);
await loadHealth();
const later = {{ main: part("step-main"), said: region("setup-say").textContent }};
await step("keep");
await step("model");
const back = part("step-main");
const fetching = {{ state: "downloading", percent: 1, done: 25e6, total: 2508532829,
  model: "parakeet-tdt-0.6b-v3" }};
service = {{ ...service, model_download: fetching }};
answer = {{ ok: true, started: true, model_download: fetching }};
await click({{ action: "model-download" }});
return {{ seen, later, back, going: part("step-main"),
  toasts: H.posted.filter((m) => m.toast).map((m) => m.toast.text) }};
""",
        search="?shell=native",
    )
    assert f"{refusal}.</p>" in result["later"]["main"] and result["later"]["said"] == refusal
    assert ">Download</button>" in result["later"]["main"]  # and it can be pressed again
    assert "Couldn’t download" not in result["later"]["main"]  # the sentence says it already
    assert refusal in result["back"]  # after a look at another step
    assert result["toasts"] == []  # once is enough
    # Gone at the next press, before the answer to that one.
    assert [refusal in seen["main"] for seen in result["seen"]] == [False, False]
    assert result["seen"][1]["said"] == ""
    assert "Not downloaded" not in result["going"] and "progressbar" in result["going"]


def test_a_press_meant_for_another_app_is_not_taken_for_a_try(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await step("key");
await H.advance(200);
const here = asked().at(-1);
document.hasFocus = () => false; // the window still shows, beside the app being written in
live = { ...live, key_down: true, key_presses: 1 };
await H.advance(200);
const beside = { sent: asked().at(-1), press: part("press") };
document.hasFocus = () => true;
await H.advance(200);
const again = asked().at(-1);
await step("keep");
return { here, beside, again, left: asked().at(-1) };
""",
    )
    assert result["here"] == result["again"] == {"key": True}
    assert result["beside"]["sent"] == {"key": False}
    assert "lit" in result["beside"]["press"]  # it is still seen
    assert result["left"] == {}  # said at once, not after a while without a word


REHEARSAL = """
setup.access[0].state = setup.access[1].state = "allowed";
setup.talk_key.works = true;
let heard = { status: "pasted", raw_text: "um let's move lunch", text: "Let's move lunch." };
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: { id: 7, metadata: {}, ...heard } });
const dictate = async () => {
  live = { ...live, recording: "dictation" };
  await H.advance(400);
  const listening = part("step-state");
  live = { ...live, recording: "", busy: true };
  await H.advance(400);
  const writing = part("step-state");
  live = { ...live, busy: false, latest: 7 };
  await H.advance(400);
  return { listening, writing };
};
await open();
await step("try");
await H.advance(400);
"""


def test_the_first_dictation_lands_in_the_page(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
const line = field().placeholder;
const said = await dictate();
field().value = "Let's move lunch."; // pasted, as into any app
await H.advance(1000);
const landed = { state: part("step-state"), main: part("step-main"), steps: [...setup.steps] };
await click({ action: "setup-again" });
return { line, said, landed, next: { value: field().value, line: field().placeholder } };
""",
    )
    assert "lunch" in result["line"]
    assert "Listening" in result["said"]["listening"] and "Writing" in result["said"]["writing"]
    assert (
        "You said:" in result["landed"]["state"]
        and "couldn’t paste" not in result["landed"]["state"]
    )
    assert "Now try it in another app" in result["landed"]["main"]
    assert result["landed"]["steps"] == ["try"]
    assert result["next"]["value"] == "" and result["next"]["line"] != result["line"]


DID = """
let did = { left_out: ["um", "like"], change: { from: "one", to: "1:30" }, spoken_wpm: 142,
  typing_wpm: 40 };
H.routes["/api/setup/did"] = () => (did ? { ok: true, ...did } : { ok: false });
const ticks = () => [...part("step-state").matchAll(/<li>(.*?)<\\/li>/g)]
  .map((m) => m[1].replace(/<[^>]+>/g, "").trim());
"""


@pytest.mark.parametrize(
    ("did", "expected"),
    [
        ("", ["Left out “um” and “like”", "142 words a minute. Typing is about 40"]),
        ("did.change = null;", ["Left out “um” and “like”", "142 words a minute."]),
        ("did.left_out = []; did.typing_wpm = 52;", ["change your mind", "You type 52"]),
        # Slower than typing isn’t said, and nothing at all brings no list.
        ("did = { left_out: [], change: null, spoken_wpm: 38, typing_wpm: 40 };", []),
        ("did = null;", []),
    ],
)
def test_ticks_say_only_what_was_done_with_the_first_dictation(
    tmp_path: Path, did: str, expected: list[str]
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + DID
        + REHEARSAL
        + did
        + """
await dictate();
field().value = "Let's move lunch.";
await H.advance(1000);
return { ticks: ticks(), state: part("step-state"), title: part("step-title") };
""",
    )
    shown = " | ".join(result["ticks"])
    assert all(line in shown for line in expected), shown
    assert ("change your mind" in shown) is (did in ("", "did.left_out = []; did.typing_wpm = 52;"))
    assert bool(result["ticks"]) is bool(expected)
    assert "You said:" in result["state"] and result["title"] == "What Talkies wrote"


def test_a_change_of_mind_that_was_not_followed_is_said_and_another_line_offered(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + DID
        + REHEARSAL
        + """
did.change = null;
heard = { status: "pasted", raw_text: "Um, lunch at one? Actually no, let’s say two.",
  text: "Lunch at one? Actually no, let’s say two." };
await dictate();
field().value = heard.text;
await H.advance(1000);
return { ticks: ticks(), state: part("step-state") };
""",
    )
    assert len(result["ticks"]) == 2
    assert "written as you said it" in result["state"]
    assert 'data-action="setup-again"' in result["state"]


PACE = """
const typeLine = async (text, seconds) => {
  const box = { value: text.slice(0, 1), style: {} };
  typePace(box);
  S.pace.begun -= seconds * 1000;
  S.pace.length = text.length - 1;
  box.value = text;
  typePace(box);
  await H.advance(0);
};
const options = [];
H.routes["/api/options"] = ({ body }) => { options.push(body);
  return { ok: true, settings: { replacements: [], snippets: [], retention: kept,
    options: { typing_wpm: body.value } } }; };
"""


def test_typing_and_talking_are_optional_and_set_the_typing_speed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + DID
        + REHEARSAL
        + PACE
        + """
setup.steps = ["microphone", "key", "keep", "try", "elsewhere"];
S.setup.steps = [...setup.steps];
const never = nextStep("keep");
await step("pace");
const already = asked().length;
await H.advance(400);
const before = { status: part("status-pace"), lead: part("step-lead"),
  asked: asked().slice(already) };
await typeLine(TYPED_LINE, 24);
const typed = { options: [...options], title: part("step-title"), steps: [...setup.steps] };
await H.advance(400);
const listens = asked().at(-1);
did.spoken_wpm = 148;
await dictate();
await H.advance(1000);
const state = part("step-state").replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ");
return { never, before, typed, listens, state, status: part("status-pace"), on: part("step-on") };
""",
    )
    assert result["never"] == "try"  # nobody is led there
    assert "Optional" in result["before"]["status"] and "40 words" in result["before"]["lead"]
    assert {"words": True} not in result["before"]["asked"]  # typing comes first
    assert result["typed"]["options"] == [{"key": "typing_wpm", "value": 40}]
    assert result["typed"]["title"] == "Now say it" and "pace" in result["typed"]["steps"]
    assert result["listens"] == {"words": True}
    assert "You type 40 words a minute. You just spoke 148 ." in result["state"]
    assert "Go to Home" in result["on"] and "You type 40" in result["status"]


def test_in_another_language_the_sentence_is_ones_own_and_return_ends_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + DID
        + REHEARSAL
        + PACE
        + """
S.speech = { ...(S.speech || {}), language: "hi" };
await step("pace");
await H.advance(0);
const asks = { title: part("step-title"), line: part("pace-line") };
await typeLine("Main thoda late ho jaunga please", 12);
const waits = [...options];
await step("pace");
await typeLine("Main thoda late ho jaunga please\\n", 12);
return { asks, waits, options };
""",
    )
    assert result["asks"] == {"title": "Type a sentence", "line": ""}
    assert result["waits"] == []
    assert result["options"] == [{"key": "typing_wpm", "value": 30}]


@pytest.mark.parametrize(
    ("typed", "why"),
    [
        ("await typeLine('something else, and then a seat.' + ' '.repeat(40) + 'seat.', 9);",
         "That wasn’t the whole line"),
        ("await typeLine(TYPED_LINE, 2);", "That can’t be right"),
        ("await typeLine(TYPED_LINE, 900);", "That can’t be right"),
        ("typePace({ value: TYPED_LINE, style: {} });", "counts only what you type"),
    ],
)  # fmt: skip
def test_a_speed_that_was_not_typed_is_not_kept(tmp_path: Path, typed: str, why: str) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + DID
        + REHEARSAL
        + PACE
        + f"""
await step("pace");
await H.advance(0);
{typed}
await H.advance(0);
return {{ options, state: part("step-state"), steps: setup.steps }};
""",
    )
    assert result["options"] == [] and "pace" not in result["steps"]
    assert why in result["state"]


@pytest.mark.parametrize(
    ("said", "level", "steps", "shown"),
    [
        (9, "standard", [], False),
        (10, "standard", [], True),
        (12, "standard", ["tip"], False),
        (400, "standard", [], False),  # knows by now
        (10, "none", [], False),  # nothing is tidied there
    ],
)
def test_one_tip_after_the_tenth_dictation_and_never_again(
    tmp_path: Path, said: int, level: str, steps: list[str], shown: bool
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + f"""
H.routes["/api/stats"] = () => ({{ ok: true, stats: {{ count: {said}, by_status: {{}},
  by_mode: {{ dictation: {said} }} }} }});
H.routes["/api/settings"] = () => ({{ ok: true, settings: {{ replacements: [], snippets: [],
  retention: kept, cleanup_level: "{level}" }} }});
count = {said};
setup.state = "done";
setup.steps = {json.dumps(steps)};
await open(); // two permissions are missing: that comes first
const waits = part("home-fix");
setup.access = [];
setup.talk_key.works = true;  // recovered: the one-time tip can now appear
S.setup = undefined;
await open();
const first = part("home-fix");
await H.advance(3000);
const stays = part("home-fix");
go("history");
await H.advance(0);
go("home");
await H.advance(0);
return {{ waits, first, stays, again: part("home-fix"), kept: setup.steps }};
""",
    )
    assert "Say it badly" not in result["waits"]
    assert ("Say it badly" in result["first"]) is shown
    assert result["stays"] == result["first"]
    assert result["again"] == ""
    assert result["kept"].count("tip") == (1 if shown or steps else 0)


RETRY = 'data-action="setup-retry"'


@pytest.mark.parametrize(
    ("heard", "leave", "expected"),
    [
        # macOS refused it: saved as failed, with its words.
        ({"status": "failed"}, "", "The paste was blocked"),
        # It went out and never came, though the cursor was in the box.
        ({"status": "pasted"}, "", "The paste was blocked"),
        ({"status": "pasted"}, "field().blur();", "The cursor wasn’t in the box"),
    ],
)
def test_words_that_never_arrive_say_whether_the_paste_or_the_cursor(
    tmp_path: Path, heard: dict, leave: str, expected: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f"""
heard = {{ ...heard, ...{json.dumps(heard)} }};
live = {{ ...live, recording: "dictation" }};
await H.advance(400);
{leave}
live = {{ ...live, recording: "", latest: 7 }};
await H.advance(1500);
const failed = {{ value: field().value, state: part("step-state"), steps: [...setup.steps] }};
const line = field().placeholder;
await click({{ action: "setup-retry" }});
return {{ ...failed, same: field().placeholder === line, after: part("step-state"),
  cleared: field().value }};
""",
    )
    assert expected in result["state"] and result["state"].count(RETRY) == 1
    assert "couldn’t write it down" not in result["state"]
    assert result["steps"] == []  # a rehearsal that didn't work isn't ticked
    blocked = "blocked" in expected
    assert result["value"] == ("Let's move lunch." if blocked else "")
    assert ('data-step="access"' in result["state"]) is blocked
    assert result["same"] is True and result["after"] == "" and result["cleared"] == ""


def test_a_second_paste_that_is_blocked_is_not_taken_for_the_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
field().value = "What landed before.";
await dictate();
await H.advance(1000);
return part("step-state");
""",
    )
    assert "The paste was blocked" in result


def test_with_pasting_turned_off_the_words_are_put_in_and_that_is_fine(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
heard = { ...heard, status: "saved" };
await dictate();
await H.advance(1000);
return { value: field().value, state: part("step-state"), steps: setup.steps };
""",
    )
    assert result["value"] == "Let's move lunch." and result["steps"] == ["try"]
    assert "Pasting is turned off" in result["state"] and RETRY not in result["state"]


SPEECH = """
H.routes["/api/speech"] = () => ({ ok: true, microphone: "Desk Mic", microphones: [
  { value: "auto", label: "Automatic" }, { value: "Desk Mic", label: "Desk Mic" }] });
"""


def failed_with(signal: str, reason: str = "no_output") -> dict:
    return {
        "status": "failed",
        "text": "",
        "metadata": {"recovery": {"reason": reason, "signal": signal}},
    }


@pytest.mark.parametrize(
    ("heard", "expected", "names_microphone"),
    [
        (failed_with("silent"), "The microphone was silent", True),
        (failed_with("empty", "empty_capture"), "The microphone was silent", True),
        (failed_with("present"), "heard sound, but no words", True),
        (failed_with("present", "transcription_error"), "The recording is in History", False),
        ({"status": "pasted", "text": "", "raw_text": ""}, "heard sound, but no words", True),
    ],
)
def test_a_dictation_without_words_says_what_was_wrong(
    tmp_path: Path, heard: dict, expected: str, names_microphone: bool
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + SPEECH
        + REHEARSAL
        + f"""
heard = {json.dumps(heard)};
await dictate();
await H.advance(1000);
return {{ state: part("step-state"), steps: setup.steps, value: field().value }};
""",
    )
    assert expected in result["state"] and result["state"].count(RETRY) == 1
    assert ("Desk Mic</option>" in result["state"]) is names_microphone  # and another to choose
    assert result["steps"] == [] and result["value"] == ""


def test_a_silent_microphone_macos_keeps_from_talkies_leads_to_permissions(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f"""
setup.access[2].state = "needed";
await loadSetup();
heard = {json.dumps(failed_with("silent"))};
await dictate();
await H.advance(1000);
return part("step-state");
""",
    )
    assert "macOS isn’t letting Talkies use it" in result and 'data-step="access"' in result


def test_a_key_that_is_never_seen_is_said_after_a_while_and_only_then(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
const early = part("step-state");
S.trial.since = 1; // long ago
await H.advance(400);
const late = part("step-state");
live = { ...live, key_down: true, key_presses: 1, recording: "dictation" };
await H.advance(400);
const pressed = part("step-state");
live = { ...live, key_down: false, recording: "", latest: 7 };
field().value = "Let's move lunch.";
await H.advance(1000);
return { early, late, pressed, landed: part("step-state") };
""",
    )
    assert result["early"] == ""
    assert "Talkies hasn’t seen fn" in result["late"] and result["late"].count(RETRY) == 1
    assert 'data-step="key"' in result["late"]
    assert "Listening" in result["pressed"] and "You said" in result["landed"]


def test_a_key_that_cannot_be_heard_is_said_at_once(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
await step("try");
await H.advance(400);
return part("step-state");
""",
    )
    assert "can’t hear your keys yet" in result and 'data-step="access"' in result
    assert RETRY not in result  # nothing to try until it is allowed; the page sees that itself
    assert "Super" not in result


def test_on_wayland_the_first_dictation_need_not_wait_for_a_new_login(tmp_path: Path) -> None:
    """The talk key needs one, GNOME's shortcut doesn't: the rehearsal only said "not yet"."""

    result = run_page(
        tmp_path,
        SETUP
        + """
setup.access = [{ key: "keyboards", state: "needed", log_in_again: true, command: "" }];
await open();
await step("try");
await H.advance(400);
const deaf = part("step-state");
live = { ...live, recording: "dictation" }; // started with the shortcut: no key was seen
await H.advance(400);
return { deaf, started: part("step-state") };
""",
        search="?skin=gnome",
    )
    assert "can’t hear your keys yet" in result["deaf"]
    assert "Ctrl + Super + Space" in result["deaf"] and RETRY not in result["deaf"]
    assert "Listening" in result["started"]


def test_a_press_too_short_to_record_anything_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
live = { ...live, key_down: true, key_presses: 1 };
await H.advance(200);
S.trial.idleAt = 1; // long ago, but the key is still down: a microphone slow to open
await H.advance(200);
const held = part("step-state");
live = { ...live, key_down: false };
await H.advance(200);
S.trial.idleAt = 1;
await H.advance(200);
return { held, after: part("step-state") };
""",
    )
    assert "Listening" in result["held"]
    assert "Nothing was recorded" in result["after"] and "Hold it down" in result["after"]


def test_a_dictation_into_another_app_waits_for_confirmation_and_leaves_the_field(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
document.hasFocus = () => false;
heard = { status: "pasted", text: "See you at three.", app_name: "Slack" };
await dictate();
await H.advance(1000);
const before = { main: part("step-main"), steps: [...setup.steps] };
await click({ action: "setup-external-yes", id: "7" });
return { before, main: part("step-main"), value: field().value, steps: setup.steps };
""",
    )
    assert "Did your words appear in Slack?" in result["before"]["main"]
    assert result["before"]["steps"] == ["try"]
    assert "You confirmed your words appeared in Slack" in result["main"]
    assert result["value"] == "" and result["steps"] == ["try", "elsewhere"]


def test_a_paste_blocked_in_another_app_is_not_ticked_off(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
document.hasFocus = () => false;
heard = { status: "failed", text: "See you at three.", app_name: "Slack" };
await dictate();
await H.advance(1000);
return { state: part("step-state"), value: field().value, steps: setup.steps };
""",
    )
    assert "couldn’t paste them into Slack" in result["state"]
    assert result["value"] == "" and result["steps"] == []


@pytest.mark.parametrize("status", ["pasted", "saved", "failed", "cancelled"])
def test_external_attempts_never_certify_paste_automatically(tmp_path: Path, status: str) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'heard = {{ status: "{status}", text: "Draft text", app_name: "Notes <draft>" }};'
        + """
document.hasFocus = () => false;
await dictate();
await H.advance(1000);
const before = part("step-main");
await click({ action: "setup-external-no", id: "7" });
return { before, after: part("step-main"), title:part("step-title"), sample:field().placeholder,
  steps:setup.steps, text:field().value };
""",
    )
    assert "elsewhere" not in result["steps"] and result["text"] == ""
    assert "Trying another app" in result["title"] and "lunch" not in result["sample"]
    assert "It worked" not in result["before"]
    if status in {"pasted", "saved"}:
        assert "Notes &lt;draft&gt;" in result["before"]
        assert "Review permissions" in result["after"]
    if status == "saved":
        assert "Pasting is off" in result["before"] and "clipboard" in result["before"]
    if status == "cancelled":
        assert "cancelled" in result["before"] and "setup-external-yes" not in result["before"]


def test_external_copy_and_failed_confirmation_preserve_recovery(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
document.hasFocus = () => false;
await dictate();
await H.advance(1000);
await click({ action: "setup-external-copy", id: "7" });
const copy = H.sent("/api/transcripts/7/paste").length;
const before = [...setup.steps];
const save = H.routes["/api/setup"];
H.routes["/api/setup"] = (request) => request.body?.step === "elsewhere"
  ? { ok: false, error: "Disk is full" } : save(request);
await click({ action: "setup-external-yes", id: "7" });
const failed = { html: part("step-main"), steps: [...setup.steps] };
H.routes["/api/setup"] = save;
await click({ action: "setup-external-yes", id: "7" });
return { copy, before, failed, steps: setup.steps };
""",
    )
    assert result["copy"] == 1 and "elsewhere" not in result["before"]
    assert "Disk is full" in result["failed"]["html"]
    assert "elsewhere" not in result["failed"]["steps"]
    assert result["steps"].count("elsewhere") == 1


@pytest.mark.parametrize("change", ["cancelled", "text", "newer"])
def test_stale_external_confirmation_is_ignored(tmp_path: Path, change: str) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + f'const change = "{change}";'
        + """
document.hasFocus = () => false;
await dictate();
await H.advance(1000);
if (change === "cancelled") heard = { ...heard, status: "cancelled" };
if (change === "text") heard = { ...heard, text: "Changed since" };
if (change === "newer") S.trial.elsewhere = { ...S.trial.elsewhere, id: 8 };
await click({ action: "setup-external-yes", id: "7" });
return { steps: setup.steps,
  writes: H.sent("/api/setup").filter((r) => r.body.step === "elsewhere").length };
""",
    )
    assert "elsewhere" not in result["steps"] and result["writes"] == 0


def test_practice_examples_change_only_the_initial_english_prompt(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
const initial = part("step-lead");
await click({ action: "setup-example", line: "3" });
const code = field().placeholder;
const ready = document.activeElement === field();
field().value = "My own draft";
S.trial.text = field().value;
await click({ action: "setup-example", line: "4" });
const typed = { text: field().value, line: S.trial.line };
field().value = "";
S.trial.text = "";
S.speech = { language: "hi" };
updateSetup();
await click({ action: "setup-example", line: "4" });
return { initial, code, ready, typed, nonEnglish: part("step-lead"), line: S.trial.line };
""",
    )
    assert "Optional practice examples" in result["initial"]
    assert "Code prompt" in result["initial"] and "Follow-up" in result["initial"]
    assert "review this function" in result["code"] and result["ready"]
    assert result["typed"] == {"text": "My own draft", "line": 3}
    assert "setup-example" not in result["nonEnglish"] and result["line"] == 3


def test_prior_setup_attempt_does_not_confirm_a_new_paste(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + REHEARSAL
        + """
setup.steps = ["try", "elsewhere"]; // Older versions ticked this automatically.
S.setup.steps = setup.steps;
updateSetup();
const old = part("step-main");
document.hasFocus = () => false;
heard = {status: "pasted", text: "My new draft.", app_name: "Mail"};
await dictate();
await H.advance(1000);
const current = part("step-main");
await click({action: "setup-external-yes", id: "7"});
return {old, current, after:part("step-main"), steps:setup.steps};
""",
    )
    assert "confirmed" not in result["old"] and "It worked" not in result["old"]
    assert "Did your words appear in Mail?" in result["current"]
    assert "You confirmed your words appeared in Mail" in result["after"]
    assert result["steps"].count("elsewhere") == 1


# --- what to keep --------------------------------------------------------------------------------

KEEP = """
let doomed = 3;
H.routes["/api/retention"] = ({ body }) => {
  if (doomed && !body.confirmed) return { ok: true, saved: false, deletes: doomed };
  kept = { ...kept, preset: body.preset, days: body.days };
  return { ok: true, saved: true, deletes: doomed };
};
const choose = async (value, input = "keep") => {
  onChange({ target: { dataset: { input }, value } });
  await H.advance(0);
};
const sent = () => H.sent("/api/retention").map((r) => r.body);
"""


def test_a_choice_that_deletes_audio_waits_for_a_click(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + KEEP
        + """
await open();
await step("keep");
const first = part("step-main");
await choose("audio_days");
const asking = part("step-main");
await click({ action: "keep-cancel" });
const cancelled = { main: part("step-main"), status: part("status-keep") };
await choose("7", "keep-days");
await click({ action: "keep-confirm" });
await H.advance(0);
const chosen = { after: part("step-main"), status: part("status-keep") };
kept = { ...kept, preset: "custom" }; // one of its settings, changed by itself
await loadSettings();
updatePage();
return { first, asking, cancelled, sent: sent(), ...chosen, own: part("status-keep"),
  done: done().includes("keep") };
""",
    )
    # What it is until somebody chooses, and what no choice covers.
    assert "all text, dictation audio for 2 weeks" in result["first"]
    assert "Copies that have left Talkies aren’t covered" in result["first"]
    assert "deletes the audio of 3 recordings" in result["asking"]
    assert "1 month" in result["asking"]
    assert "deletes the audio" not in result["cancelled"]["main"]
    assert "Not chosen yet" in result["cancelled"]["status"]
    assert result["sent"] == [
        {"preset": "audio_days", "days": 30},
        {"preset": "audio_days", "days": 7},
        {"preset": "audio_days", "days": 7, "confirmed": True},
    ]
    assert "deletes the audio" not in result["after"]
    assert "audio for 1 week" in result["status"] and result["done"]
    assert "Your own choice" in result["own"]


def test_what_to_keep_is_asked_before_the_first_meeting_only(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + KEEP
        + """
doomed = 0;
let meetings = [];
H.routes["/api/history"] = () => ({ ok: true, items: meetings });
await refreshAll();
go("meetings");
await H.advance(0);
const before = part("mtg-keep");
await choose("text_only");
const chosen = part("mtg-keep");
kept = { ...kept, preset: "custom" };
meetings = [{ id: 1, mode: "meeting", status: "saved", text: "hello", words: 1, metadata: {},
  created_at: new Date().toISOString() }];
await loadSettings();
await loadMeetings();
updatePage();
return { before, chosen, after: part("mtg-keep") };
""",
    )
    assert "Before your first meeting" in result["before"]
    assert 'value="text_only" data-input="keep"' in result["chosen"]  # still there to change
    assert "earlier audio and voice profiles in place" in result["chosen"]
    assert "Existing expiry rules still apply" in result["chosen"]
    assert result["after"] == ""


# --- Home ----------------------------------------------------------------------------------------

HOME = """
setup = { ...setup, state: "done", access: [] };
count = 5;
const from = { meeting_id: 9, title: "Beta check-in", created_at: new Date().toISOString() };
let recall = { ok: true, written: 1, open_actions: 2, latest: { ...from, written: true },
  decisions: [{ text: "Ship <on> Friday", ...from }],
  actions: [{ text: "Ana: send the draft", done: false, ...from }] };
H.routes["/api/home"] = () => recall;
H.routes["/api/history"] = () => ({ ok: true, items: [] });
"""


def test_home_offers_existing_work_and_shows_what_waits_and_what_was_said(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + """
await open();
const order = [...nodes.page.innerHTML.matchAll(/data-region="(home-[a-z]+)"/g)].map((m) => m[1]);
return { order, pins: part("home-pins"), top: part("home-top"),
  acts: part("home-acts"), ask: part("home-ask"),
  memory: part("home-memory"), recent: part("home-recent"), words: part("home-words"),
  decided: decidedLately(),
  asked: H.requests.some((r) => r.query === "mode=dictation&limit=8") };
""",
    )
    assert result["order"] == [
        "home-top",
        "home-talk",
        "home-acts",
        "home-next",
        "home-fix",
        "home-pins",
        "home-memory",
        "home-recent",
        "home-ask",
        "home-words",
        "home-left",
    ]
    assert '<h2 class="big">Review your day</h2>' in result["top"]
    assert (
        'data-action="mtg-start"' in result["acts"] and 'data-action="note-start"' in result["acts"]
    )
    assert result["pins"] == ""  # only explicit choices take up room on Home
    assert result["ask"] == ""  # nobody can answer (the harness has no model): never a dead box
    assert "Ship &lt;on&gt; Friday" in result["decided"]
    assert 'data-action="open-item" data-id="9"' in result["decided"]
    assert 'data-action="open-item" data-id="9"' in result["memory"]
    assert "Show all 2" in result["memory"] and "Beta check-in, today" in result["memory"]
    assert "What you dictate is kept here" in result["recent"]
    assert (
        "12 words this week" in result["words"] and 'data-page-link="insights"' in result["words"]
    )
    assert result["asked"]  # a private meeting could be among the last rows of any kind


def test_home_ends_with_what_left_this_computer_when_that_is_known(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + """
await open();  // a service too old to be asked: nothing is said
const unknown = part("home-left");
let left = 0;
H.routes["/api/left"] = () =>
  ({ ok: true, since: "2026-12-20T08:00:00+00:00", left, places: [], never: false });
await open();
const none = part("home-left");
left = 2;
await open();
return { unknown, none, some: part("home-left") };
""",
    )
    assert result["unknown"] == ""
    assert "Nothing of yours has left" in result["none"] and "How it knows" in result["none"]
    assert "left this Mac twice" in result["some"] and 'data-page-link="left"' in result["some"]


def test_someone_new_can_bring_another_apps_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + """
await open();
const setupPage = all();
setup.state = "done";
S.setup = undefined;
await open();
const unused = part("home-words");
count = 5;
await open();
return { setupPage, unused, inUse: all() };
""",
    )
    link = 'data-action="move-open"'
    assert result["setupPage"].count(link) == 1 and link in result["unused"]
    assert link not in result["inUse"]  # the Dictionary page and Settings still have it


def test_an_action_item_is_ticked_in_its_meeting_and_goes_back_if_that_fails(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + """
await open();
const tick = async (checked) => {
  onChange({ target: { dataset: { input: "home-tick", index: "0" }, checked } });
  await H.advance(0);
  return part("home-memory").includes('class="mem done"');
};
const ticked = await tick(true);
const undone = await tick(false);
H.routes["/api/home/action"] = () => ({ ok: false, error: "Its write-up has changed since" });
const refused = await tick(true);
return { ticked, undone, refused, toast: nodes.toast.textContent,
  sent: H.sent("/api/home/action").map((r) => r.body) };
""",
    )
    assert (result["ticked"], result["undone"], result["refused"]) == (True, False, False)
    assert "write-up has changed" in result["toast"]
    assert result["sent"] == [
        {"meeting_id": 9, "text": "Ana: send the draft", "done": done}
        for done in (True, False, True)
    ]


TODOS = """
const from2 = { ...from, meeting_id: 4, title: "Budget <review>" };
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: [
  { text: "Ana: send the draft", done: false, whose: "others", ...from },
  { text: "You: call the venue", done: false, whose: "you", ...from },
  { text: "Hire a tester", done: false, whose: "", ...from2 },
  { text: "You: book the room", done: true, whose: "you", ...from2 }] });
const listed = () => [...part("todo-list").matchAll(/class="say">([^<]*)/g)].map((m) => m[1]);
const tick = async (index, checked) => {
  onChange({ target: { dataset: { input: "todo-tick", index }, checked } });
  await H.advance(0);
};
"""


def test_the_count_on_home_opens_every_to_do(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + TODOS
        + """
await open();
const link = part("home-memory");
go("todos");
await H.advance(0);
const open_ = { listed: listed(), head: part("todo-head"), list: part("todo-list"),
  title: nodes.pageTitle.textContent, back: nodes.toolbarLeft.innerHTML };
click({ action: "todo-state", value: "done" });
const finished = listed();
goBack();
await H.advance(0);
return { link, open_, finished, page: S.page };
""",
    )
    assert 'data-page-link="todos">Show all 2<' in result["link"]
    # Yours first, then what you wait for, then those that don't say whose they are.
    assert result["open_"]["listed"] == [
        "You: call the venue",
        "Ana: send the draft",
        "Hire a tester",
    ]
    assert "Open (3)" in result["open_"]["head"] and "Done (1)" in result["open_"]["head"]
    assert "in the last 30 days" in result["open_"]["head"]
    assert result["open_"]["title"] == "To-dos" and "reading-back" in result["open_"]["back"]
    assert "Budget &lt;review&gt;, today" in result["open_"]["list"]
    assert 'data-action="open-item" data-id="4"' in result["open_"]["list"]
    assert result["finished"] == ["You: book the room"] and result["page"] == "home"


def test_a_to_do_ticked_in_the_list_stays_until_another_part_is_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + TODOS
        + """
await open();
go("todos");
await H.advance(0);
H.routes["/api/home/action"] = () => ({ ok: true, done: true });
await tick("1", true);
const ticked = { listed: listed(), done: part("todo-list").includes('class="mem done"') };
click({ action: "todo-state", value: "done" });
const finished = listed();
click({ action: "todo-state", value: "open" });
const open_ = part("todo-list");
H.routes["/api/home/action"] = () => ({ ok: false, error: "Its write-up has changed since" });
await tick("0", true);
return { ticked, finished, open_, refused: part("todo-list").includes('class="mem done"'),
  toast: nodes.toast.textContent, sent: H.sent("/api/home/action").map((r) => r.body) };
""",
    )
    assert result["ticked"] == {
        "listed": ["You: call the venue", "Ana: send the draft", "Hire a tester"],
        "done": True,
    }
    assert result["finished"] == ["You: call the venue", "You: book the room"]
    assert "You said you would" not in result["open_"]
    assert result["refused"] is False and "write-up has changed" in result["toast"]
    assert result["sent"] == [
        {"meeting_id": 9, "text": "You: call the venue", "done": True},
        {"meeting_id": 9, "text": "Ana: send the draft", "done": True},
    ]


def test_the_open_list_has_a_to_do_as_soon_as_its_meeting_is_written_up(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + TODOS
        + """
await open();
go("todos");
await H.advance(0);
const before = listed();
const written = { text: "You: write to Ben", done: false, whose: "you", ...from2 };
const todos = [written, ...H.routes["/api/todos"]().items];
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: todos });
H.routes["/api/transcripts/4"] = () =>
  ({ ok: true, item: { id: 4, mode: "meeting", metadata: {} } });
await refreshWritten([4]);
return { before, after: listed() };
""",
    )
    assert result["before"][0] == "You: call the venue"
    assert result["after"][:2] == ["You: write to Ben", "You: call the venue"]


@pytest.mark.parametrize(
    ("recall", "expected"),
    [
        ({"written": 0, "latest": None}, "Record a meeting, and what was decided"),
        (
            {"written": 0, "latest": {"meeting_id": 4, "title": "Kick-off", "written": False}},
            "Write up Kick-off",
        ),
        ({"written": 2, "latest": {"meeting_id": 4, "title": "Kick-off", "written": True}}, ""),
    ],
)
def test_with_nothing_to_remember_home_teaches_one_thing(
    tmp_path: Path, recall: dict, expected: str
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + f"""
recall = {{ ok: true, decisions: [], actions: [], open_actions: 0, ...{json.dumps(recall)} }};
await open();
return {{ memory: part("home-memory"), ask: part("home-ask") }};
""",
    )
    assert expected in result["memory"] and bool(result["memory"]) is bool(expected)
    assert result["ask"] == ""  # with no model there is nobody to ask


@pytest.mark.parametrize("cloud", [False, True])
def test_a_question_on_home_is_answered_here_and_a_cloud_model_waits(
    tmp_path: Path, cloud: bool
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + f"""
H.routes["/api/notes-model"] = () =>
  ({{ ok: true, model: {{ model: "m", server: "s", cloud: {json.dumps(cloud)} }}, templates: [] }});
H.routes["/api/meetings/ask"] = () => ({{ ok: true, answer: "Friday", sources: [] }});
await open();
onInput({{ target: {{ dataset: {{ input: "ask-meetings" }}, value: "When do we ship?" }} }});
const closest = (sel) => (sel.includes("home-ask") ? {{}} : null);
onSubmit({{ preventDefault() {{}}, target: {{ closest }} }});
await H.advance(0);
return {{ page: S.page, question: S.askMtg.question, asked: H.sent("/api/meetings/ask").length }};
""",
    )
    assert result == {
        "page": "meetings",
        "question": "When do we ship?",
        "asked": 0 if cloud else 2,  # which meetings, then the answer
    }


def test_what_you_promised_is_answered_from_home_though_the_model_is_a_cloud_one(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + """
H.routes["/api/notes-model"] = () =>
  ({ ok: true, model: { model: "Claude", server: "s", cloud: true }, templates: [] });
const line = { ref: "L1", meeting: "M1", id: 9, kind: "notes", start: null, end: null, time: "",
  speaker: "", quote: "- [ ] You: send the draft" };
H.routes["/api/meetings/ask"] = () => ({ ok: true, answer: "One to-do:\\n\\n- Send the draft [L1]",
  model: null, consent: "", loose: false, supported: true, invented: [], cited: ["M1"],
  citations: [line], todos: { shown: 1, of: 1, done: 0, period: "the last 30 days" },
  sources: [{ ref: "M1", id: 9, title: "Beta", created_at: from.created_at, lines: [line] }] });
await open();
onInput({ target: { dataset: { input: "ask-meetings" }, value: "What did I promise?" } });
const closest = (sel) => (sel.includes("home-ask") ? {} : null);
onSubmit({ preventDefault() {}, target: { closest } });
await H.advance(0);
return { page: S.page, phase: S.askMtg.phase, answer: part("ask-answer"),
  asked: H.sent("/api/meetings/ask").map((r) => r.body.preview) };
""",
    )
    assert (result["page"], result["phase"]) == ("meetings", "done")
    assert "Send the draft" in result["answer"] and "No model was asked" in result["answer"]
    assert 'data-page-link="todos"' in result["answer"] and "Answered by" not in result["answer"]
    assert set(result["asked"]) == {True}  # never the request that a model answers


def test_home_repaints_only_what_changed(tmp_path: Path) -> None:
    # A poll must not take the focus, or make a screen reader start again.
    result = run_page(
        tmp_path,
        SETUP
        + HOME
        + """
await open();
const el = region("home-memory");
let writes = 0;
const plain = Object.getOwnPropertyDescriptor(H.El.prototype, "innerHTML");
Object.defineProperty(el, "innerHTML", { get() { return plain.get.call(el); },
  set(html) { writes += 1; plain.set.call(el, html); } });
await loadHealth();
updatePage();
const same = writes;
S.recall.actions[0].done = true;
updatePage();
return { same, changed: writes, kept: region("home-memory") === el };
""",
    )
    assert result == {"same": 0, "changed": 1, "kept": True}


def test_with_the_talk_key_off_home_says_how_to_dictate_instead(tmp_path: Path) -> None:
    scenario = (
        SETUP
        + HOME
        + """
setup.talk_key = { on: false, works: false };
await open();
return part("home-talk");
"""
    )
    assert "Dictate from the menu bar" in run_page(tmp_path, scenario)
    assert "<kbd>Super</kbd>" in run_page(tmp_path, scenario, search="?skin=gnome")


@pytest.mark.parametrize("skin", ["mac", "gnome"])
def test_start_stop_feedback_is_optional_and_saved_before_rehearsal(tmp_path, skin):
    result = run_page(
        tmp_path,
        SETUP
        + f'root.dataset.skin = "{skin}";'
        + """
const switches = { sound_cues: false, spoken_cues: false, meeting_prompts: true };
H.routes["/api/settings"] = () => ({ ok: true, settings: { switches: { ...switches } } });
H.routes["/api/options"] = ({ body }) => {
  switches[body.key] = body.value;
  return { ok: true, settings: { switches: { ...switches } } };
};
await open();
await step("key");
const before = part("step-main");
const changes = () => H.sent("/api/options").map((r) => r.body);
const initial = changes();
for (const key of ["sound_cues", "spoken_cues", "meeting_prompts"]) {
  const button = { dataset: { action: "option", key }, setAttribute() {},
    getAttribute: () => String(switches[key]) };
  await onClick({ target: { closest: (sel) => sel === "[data-action]" ? button : null } });
}
await step("try");
await step("key");
return { initial, before, changes: changes(), after: part("step-main"),
  meetings: H.sent("/api/meeting/start").length };
""",
    )
    assert result["initial"] == [] and result["meetings"] == 0
    assert "Others may hear your speakers" in result["before"]
    assert 'aria-checked="false" data-action="option" data-key="sound_cues"' in result["before"]
    assert 'aria-checked="true" data-action="option" data-key="meeting_prompts"' in result["before"]
    assert result["changes"] == [
        {"key": "sound_cues", "value": True},
        {"key": "spoken_cues", "value": True},
        {"key": "meeting_prompts", "value": False},
    ]
    assert 'aria-checked="true" data-action="option" data-key="sound_cues"' in result["after"]
    assert 'aria-checked="false" data-action="option" data-key="meeting_prompts"' in result["after"]


def test_setup_offers_the_chosen_language_before_downloading_any_model(tmp_path):
    result = run_page(
        tmp_path,
        SETUP
        + """
service = { state: "idle", model_ready: false, model_needed: "parakeet-tdt-0.6b-v3",
  model_size: 2508532829 };
const speech = { language: "auto", model: "auto",
  languages: [
    { value: "auto", label: "Auto", ready: false, needs: "Parakeet v3", size: 2508532829 },
    { value: "hi", label: "Hindi", ready: false, needs: "Qwen3-ASR", size: 1890000000 },
  ],
  models: [
    { value: "auto", label: "Automatic", speaks: true, downloaded: false },
    { value: "whisper:small", label: "Whisper small", speaks: true,
      downloaded: false, size: 486e6 },
    { value: "whisper:small.en", label: "English only", speaks: false, downloaded: false },
  ] };
H.routes["/api/speech"] = () => ({ ok: true, ...speech });
H.routes["/api/options"] = ({body}) => {
  speech.language = body.value;
  speech.model = "qwen3-asr";
  service.model_needed = speech.model;
  return { ok: true, settings: {} };
};
const downloads = [];
H.routes["/api/model/download"] = () => {
  downloads.push(service.model_needed);
  service.model_download = { state: "downloading", model: speech.model, percent: 23 };
  return { ok: true, started: true, ...service };
};
await open();
const first = part("step-main");
chooseSpeech("model", "whisper:small");
const smaller = part("step-main");
await click({action:"speech-cancel"});
const cancelled = part("step-main");
chooseSpeech("language", "hi");
const preview = { main: part("step-main"), status: part("status-model"), on: part("step-on"),
  posts: H.sent("/api/options").length + downloads.length };
await click({ action: "speech-confirm" });
return { first, smaller, cancelled, preview, downloads, main: part("step-main"),
  changes: H.sent("/api/options").map((r) => r.body) };
""",
    )
    assert 'data-input="speech-language"' in result["first"]
    assert "English only" not in result["first"]
    assert "486 MB" in result["smaller"] and "Download and use" in result["smaller"]
    assert "speech-confirm" not in result["cancelled"]
    preview = result["preview"]
    assert "Qwen3-ASR" in preview["main"] and "1.9 GB" in preview["main"]
    assert "2.5 GB" not in preview["main"] + preview["status"]
    assert "model-download" not in preview["main"] and "Continue" not in preview["on"]
    assert not preview["posts"]
    assert result["changes"] == [{"key": "language", "value": "hi"}]
    assert result["downloads"] == ["qwen3-asr"]
    assert 'aria-valuenow="23"' in result["main"]


def test_setup_shows_load_error_and_uses_only_a_working_fallback(tmp_path):
    result = run_page(
        tmp_path,
        SETUP
        + """
const preferred = "parakeet-tdt-0.6b-v3";
service = { state: "idle", model_ready: false, model_needed: preferred, model_size: 2508532829,
  model_download: { state: "failed", model: preferred, load_failed: true, error: "Bad <model>" } };
await open();
const failed = { main: part("step-main"), status: S.status, done: stepDone("model") };
await step("try");
const blocked = part("step-state");
service = { ...service, model_ready: true, model: "parakeet-tdt-0.6b-v2",
  model_upgrade: preferred };
await loadHealth();
await step("model");
const fallback = { main: part("step-main"), done: stepDone("model") };
service.model_download = { state: "loading", model: preferred };
await loadHealth();
const loading = { main: part("step-main"), done: stepDone("model") };
service.model_download = { state: "failed", model: "small", error: "Older failure" };
await loadHealth();
const unrelated = part("step-main");
service.model_download_for = "meetings";
service.model_download = { state: "downloading", model: "small", percent: 90 };
await loadHealth();
return { failed, blocked, fallback, loading, unrelated, meetings: part("step-main") };
""",
    )
    failed = result["failed"]
    assert not failed["done"] and "Bad &lt;model&gt;" in failed["main"]
    assert "Try again" in failed["main"] and "couldn’t load" in failed["main"]
    assert "Download the speech model" not in failed["status"]["detail"]
    assert "Review and retry" in result["blocked"]
    assert result["fallback"]["done"] and "Parakeet v2 is ready" in result["fallback"]["main"]
    assert "Try again" in result["fallback"]["main"]
    assert (
        result["loading"]["done"] and "keep dictating with Parakeet v2" in result["loading"]["main"]
    )
    assert "Older failure" not in result["unrelated"]
    assert "Optional upgrade" in result["unrelated"] and "2.5 GB" in result["unrelated"]
    assert "meeting model is downloading" in result["meetings"]
    assert "model-download" not in result["meetings"]


def test_preview_plays_once_on_request_and_does_not_change_preferences(tmp_path):
    result = run_page(
        tmp_path,
        SETUP
        + """
H.routes["/api/settings"] = () => ({ok:true, settings:{switches:{spoken_cues:false}}});
let busy;
H.routes["/api/setup/prompts"] = () => {
  busy = part("step-main");
  return {ok: true};
};
await open();
await step("key");
const before = H.sent("/api/setup/prompts").length;
await click({action:"setup-prompts"});
return { before, busy, after: part("step-main"), count: H.sent("/api/setup/prompts").length,
  saves: H.sent("/api/options").length, recordings: H.sent("/api/meeting/start").length };
""",
    )
    assert result["before"] == result["saves"] == result["recordings"] == 0
    assert result["count"] == 1 and "disabled>Playing…" in result["busy"]
    assert "Hear voice prompts" in result["after"] and "No recording" in result["after"]
