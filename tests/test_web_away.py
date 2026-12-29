"""What the window says while Talkies starts again, and of a switch macOS no longer counts
(js/data.js, js/frame.js): somebody who just did as asked isn't met with an error, nor left
wondering why nothing happens."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

WINDOW = """
const permissions = { accessibility: true, input_monitoring: true };
let service = { state: "idle", model_ready: true, hold_key: "Fn", permissions };
let there = true;
H.routes["/api/health"] = () => {
  if (!there) throw new TypeError("refused");
  return { ok: true, service, build: "b1" };
};
const look = async () => {
  await loadHealth();
  const { hidden, dataset, innerHTML } = nodes.banner;
  return { tone: hidden ? null : dataset.tone, says: hidden ? "" : innerHTML, ...S.status };
};
// The harness moves the page's timers but not its Date: as if this long had passed.
const later = (seconds) => {
  S.awaySince -= seconds * 1000;
  S.starting.since -= seconds * 1000;
  S.starting.at -= seconds * 1000;
};
"""
FAULT = "Talkies isn’t responding"


def test_a_permission_that_was_just_given_is_answered_with_words_not_an_error(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
permissions.accessibility = false;
const asks = await look();
permissions.accessibility = true;
service.starting_again = true;
const told = await look();
there = false;
const away = await look();
go("help");
await H.advance(0);
await H.settle();
const help = region("help-nothing").innerHTML;
later(61);
const gone = await look();
return { asks, told, away, help, gone };
""",
    )
    assert "Accessibility" in result["asks"]["says"] and "Fix access" in result["asks"]["says"]
    for now in (result["told"], result["away"]):
        assert "Talkies is starting again to apply the permission change" in now["says"]
        assert (now["tone"], now["state"]) == ("info", "busy")
        assert now["title"] == "Talkies is starting again" and FAULT not in now["says"]
    assert "Talkies is starting again" in result["help"]
    assert "Applications folder" not in result["help"]
    # By then something is wrong, and what to do about it is said.
    assert result["gone"]["tone"] == "error" and FAULT in result["gone"]["says"]


def test_silence_is_taken_for_a_restart_at_first(tmp_path: Path) -> None:
    """The window may have been covered when it was told, and an update tells nobody."""

    result = run_page(
        tmp_path,
        WINDOW
        + """
there = false;
const first = await look();
later(15);
const still = await look();
later(6);
const wrong = await look();
there = true;
const back = await look();
there = false;
return { first, still, wrong, back, again: await look() };
""",
    )
    for now in (result["first"], result["still"], result["again"]):
        assert "It may be starting again, which takes a few seconds" in now["says"]
        assert (now["tone"], now["state"], now["title"]) == (
            "info",
            "busy",
            "Talkies isn’t answering",
        )
    assert result["wrong"]["tone"] == "error" and result["wrong"]["state"] == "offline"
    assert FAULT in result["wrong"]["says"] and "reconnect" in result["wrong"]["says"]
    assert result["back"]["says"] == "" and result["back"]["state"] == "ready"


def test_a_recording_is_finished_first_and_the_window_says_that_too(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
service = { ...service, state: "recording", mode: "meeting", starting_again: true };
const recording = await look();
service = { ...service, state: "idle", mode: null };
const over = await look();
later(21);
return { recording, over, held: await look() };
""",
    )
    waits = "Talkies will restart to apply the permission change when the current task finishes"
    assert waits in result["recording"]["says"]
    assert result["recording"]["title"] == "Recording a meeting"  # and the page still shows it
    assert "Talkies is starting again to apply the permission change" in result["over"]["says"]
    assert waits in result["held"]["says"]  # something else keeps it


def test_where_it_does_not_restart_by_itself_there_is_a_button(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
permissions.accessibility = false;
service.needs_restart = true;
const asks = await look();
let pressed = "";
H.routes["/api/setup/restart"] = () => {
  pressed = nodes.banner.innerHTML;
  return { ok: false, error: "Run it in a terminal" };
};
const button = { dataset: { action: "setup-restart" } };
onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
await H.advance(0);
await H.settle();
return { asks, pressed, after: nodes.banner.innerHTML };
""",
    )
    says = result["asks"]["says"]
    assert "Restart Talkies to use keyboard access." in says
    assert "Restart Talkies" in says and "off and on" not in says  # that wouldn't help
    assert "Restarting…" in result["pressed"] and "disabled" in result["pressed"]
    assert "Restart Talkies" in result["after"]


@pytest.mark.parametrize(
    ("missing", "names", "pane"),
    [
        (["accessibility"], "Accessibility", "Privacy_Accessibility"),
        (["input_monitoring"], "Input Monitoring", "Privacy_ListenEvent"),
        # The one that is enough for both.
        (
            ["accessibility", "input_monitoring"],
            "Accessibility and Input Monitoring",
            "Privacy_Accessibility",
        ),
    ],
)
def test_a_missing_permission_opens_its_list_and_says_what_a_switch_already_on_means(
    tmp_path: Path, missing: list[str], names: str, pane: str
) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + f"const missing = {missing};"
        + """
for (const key of missing) permissions[key] = false;
H.routes["/api/setup"]=()=>({ok:true,state:"done",access:missing.map(key=>({key,state:"needed"})),talk_key:{on:true}});
H.routes["/api/setup/access"]=()=>({ok:true});
await look(); await loadSetup(); await setupAction("access-review",{});
await setupAction("access-help",{});
await setupAction("setup-access",{dataset:{key:missing[0]}});
return {says:accessSheet.innerHTML,home:nodes.banner.innerHTML};
""",
    )
    for label in names.split(" and "):
        assert f"<b>{label}</b>" in result["says"]
    assert "Turn its switch off and on again" in result["says"] and "Fix access" in result["home"]
    assert f"?{pane}" in result["says"]


def test_files_that_couldnt_be_read_are_told_one_at_a_time_until_ok(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
const history = { short: "Your history was damaged", text: "The old file is kept: <b>x</b>." };
const settings = { short: "config.toml can’t be read at line 12", text: "Correct line 12." };
service.troubles = [history, settings];
const seen = [];
H.routes["/api/troubles/seen"] = ({ body }) => {
  seen.push(body.short);
  service.troubles = service.troubles.slice(1);
  return { ok: true, troubles: service.troubles };
};
const first = await look();
const press = async (short) => {
  const button = { dataset: { action: "trouble-seen", short } };
  onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
  await H.advance(0);
  await H.settle();
};
await press(history.short);
const second = await look();
await press(settings.short);
return { first, second, last: await look(), seen };
""",
    )
    assert "The old file is kept: &lt;b&gt;x&lt;/b&gt;." in result["first"]["says"]
    assert "line 12" not in result["first"]["says"] and result["first"]["tone"] == "error"
    assert "Correct line 12." in result["second"]["says"]
    assert result["last"]["says"] == ""
    assert result["seen"] == ["Your history was damaged", "config.toml can’t be read at line 12"]


def test_ok_on_a_message_says_when_talkies_isnt_answering(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
service.troubles = [{ short: "Your history was damaged", text: "The old file is kept." }];
await look();
H.routes["/api/troubles/seen"] = () => { throw new Error("no answer"); };
const button = { dataset: { action: "trouble-seen", short: "Your history was damaged" } };
await onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
return { said: nodes.toast.textContent, still: (await look()).says };
""",
    )
    assert result["said"] == "Talkies isn’t answering"
    assert "The old file is kept." in result["still"]


def test_history_opened_while_talkies_was_away_is_there_once_it_is_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
const row = { id: 5, mode: "dictation", status: "pasted", text: "hello there", words: 2,
  created_at: new Date().toISOString(), metadata: {} };
H.routes["/api/history"] = () => {
  if (!there) throw new TypeError("refused");
  return { ok: true, items: [row] };
};
const says = () => region("list").innerHTML;
const shown = () => says().includes("hello there");
there = false;
await loadHealth();
go("history");
await H.advance(0);
const away = [says().includes("Couldn’t load history"), shown()];
there = true;
await poll();
await H.settle();
const back = shown();
// One request that failed, with Talkies there all the time.
H.routes["/api/history"] = () => ({ ok: false, error: "busy" });
await load("history", { fresh: true });
const failed = shown();
H.routes["/api/history"] = () => ({ ok: true, items: [row] });
await poll();
return { away, back, failed, again: shown() };
""",
    )
    assert result == {"away": [True, False], "back": True, "failed": False, "again": True}


def test_meetings_that_could_not_be_loaded_are_not_said_to_be_none(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
H.routes["/api/history"] = () => ({ ok: false, error: "busy" });
go("meetings");
await H.advance(0);
const failed = region("mtg-past").innerHTML;
H.routes["/api/history"] = () => ({ ok: true, items: [] });
await poll();
return { failed, none: region("mtg-past").innerHTML };
""",
    )
    assert "Couldn’t load your meetings: busy" in result["failed"]
    assert "No meetings yet" not in result["failed"] and "No meetings yet" in result["none"]


def test_a_model_that_could_not_be_asked_about_is_not_said_to_be_missing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/notes-model"] = () => ({ ok: false, error: "busy" });
await loadNotesModel({ fresh: true });
const failed = nobodyAnswers();
H.routes["/api/notes-model"] = () => ({ ok: true, model: null, templates: [] });
await loadNotesModel({ fresh: true });
return [failed, nobodyAnswers()];
""",
    )
    assert result == [False, True]


def test_what_nobody_answered_is_said_in_the_windows_own_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
H.routes["/api/anything"] = () => { throw new TypeError("Failed to fetch"); };
const why = (asked) => asked.then(() => "", (error) => [error.message, Boolean(error.body)]);
return [await why(getJson("/api/anything")), await why(sendJson("/api/anything", "POST", {}))];
""",
    )
    assert result == [["Talkies isn’t answering", False]] * 2


def test_a_service_that_takes_the_question_and_never_answers_is_away_too(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
H.routes["/api/health"] = () => new Promise(() => {});
const asked = loadHealth();
await H.advance(7000);
const waits = S.offline;
await H.advance(2000);
await asked;
return { waits, offline: S.offline, says: nodes.banner.innerHTML };
""",
    )
    assert result["waits"] is False and result["offline"] is True
    assert "Talkies isn’t answering" in result["says"]


@pytest.mark.parametrize("search", ["", "?shell=native"])
def test_a_successful_response_clears_the_previous_connection_error(tmp_path: Path, search) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
H.routes["/api/action"] = () => { throw new TypeError("refused"); };
try { await sendJson("/api/action", "POST", {}); }
catch (error) { showToast(error.message, "error"); }
const before = nodes.toast.hidden;
await look();
await look();
return {before, after: nodes.toast.hidden,
  restored: H.posted.filter(message => message.connectionRestored === true).length};
""",
        search=search,
    )
    if search:
        assert result["restored"] == 1
    else:
        assert result["before"] is False and result["after"] is True


@pytest.mark.parametrize("search", ["", "?shell=native"])
def test_a_successful_response_preserves_a_failed_action_error(tmp_path: Path, search) -> None:
    result = run_page(
        tmp_path,
        WINDOW
        + """
showToast("Talkies isn’t answering", "error");
H.routes["/api/action"] = () => ({ok: false, error: "Couldn’t save the change"});
try { await sendJson("/api/action", "POST", {}); }
catch (error) { showToast(error.message, "error"); }
await look();
return { hidden: nodes.toast.hidden, text: nodes.toast.textContent,
  restored: H.posted.filter(message => message.connectionRestored === true).length};
""",
        search=search,
    )
    assert result["restored"] == 0
    if not search:
        assert result["hidden"] is False and "Couldn’t save the change" in result["text"]


def test_a_failed_response_does_not_clear_a_connection_error(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
showToast("Talkies isn’t answering", "error");
H.routes["/api/action"] = () => ({ok: false, error: "busy"});
try { await getJson("/api/action"); } catch {}
return {hidden: nodes.toast.hidden, text: nodes.toast.textContent};
""",
    )
    assert result["hidden"] is False and "Talkies isn’t answering" in result["text"]
