"""Command Mode's key: chosen in Settings, checked against the others, heard, and what a press and
Esc do with it. No key is pressed and no microphone opened: the listener is a list."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from test_correct_key import ESCAPE, heard, mac
from test_edits import _edit_service
from test_macos_app import GRANTED
from test_settings_ui import PAGE
from test_web_app import NODE, run_page
from test_web_palette import palette

from talkies import command_key, daemon, macos, macos_app, readback, takeout
from talkies.config import Config, load_config
from talkies.linux_tray import REQUESTS

KEY = "Control+Super+e"


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance, states = _edit_service(tmp_path, monkeypatch, on=False)
    instance.states = states
    instance.injector.copy_selection = lambda: "hey can u send the doc"
    return instance


# ---- the setting ---------------------------------------------------------------------------------


def test_there_is_none_until_one_is_chosen(talkies) -> None:
    given = {}
    talkies.hotkeys = SimpleNamespace(
        set_shortcuts=lambda keys: (given.clear(), given.update(keys)), hold_key="fn"
    )
    talkies._apply_transform_keys()
    assert Config().behavior.command_key == "" and command_key.KEY_NAME not in given
    # As the keys were pressed, then as they are kept.
    assert talkies.set_option("command_key", "Control_L+Super_L+e")["value"] == KEY
    assert given[command_key.KEY_NAME] == KEY and given[readback.KEY_NAME] == "Control+Super+r"
    assert load_config().behavior.command_key == KEY
    assert takeout.settings(talkies.config)["settings"]["command_key"] == KEY
    talkies.set_option("command_key", "")
    assert command_key.KEY_NAME not in given


def test_a_key_in_use_is_refused_in_words_either_way_round(talkies) -> None:
    talkies.config.named_transforms = {"Shorter": "Make it shorter"}
    talkies.config.transform_keys = {"Shorter": "Control+Alt+s"}
    with pytest.raises(ValueError, match="Shorter already has that shortcut"):
        talkies.set_option("command_key", "Control+Alt+s")
    with pytest.raises(ValueError, match="Read aloud already has that shortcut"):
        talkies.set_option("command_key", "Control+Super+r")
    assert talkies.config.behavior.command_key == ""
    talkies.set_option("command_key", KEY)
    talkies.set_option("command_key", KEY)  # its own is no clash
    for take in (
        lambda: talkies.set_option("read_key", KEY),
        lambda: talkies.update_named_transform("Shorter", "Make it shorter", key=KEY),
        lambda: talkies.modes.update("Exact", {"key": KEY}),
    ):
        with pytest.raises(ValueError, match="Command Mode already has that shortcut"):
            take()


def test_a_transform_by_the_same_name_is_still_checked(talkies) -> None:
    talkies.config.named_transforms = {"Command Mode": "Do it"}
    talkies.config.transform_keys = {"Command Mode": "Control+Alt+s"}
    with pytest.raises(ValueError, match="Command Mode already has that shortcut"):
        talkies.set_option("command_key", "Control+Alt+s")


# ---- a press -------------------------------------------------------------------------------------


def test_the_key_is_heard_as_it_is_let_go_of(monkeypatch) -> None:
    did, done, made = [], threading.Event(), []

    class Listener:
        def __init__(self, callback, **_kwargs) -> None:
            made.append(callback)

    monkeypatch.setattr(daemon, "IS_MACOS", False)
    monkeypatch.setattr(daemon, "XInputHotkeyListener", Listener)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    for name in ("press", "cancel"):
        monkeypatch.setattr(
            command_key, name, lambda _service, name=name: (did.append(name), done.set())
        )
    instance = daemon.Daemon.__new__(daemon.Daemon)
    # ``begin`` would start a dictation: there is none to call.
    instance.service = SimpleNamespace(config=Config())
    instance._create_hotkey_listener()
    [callback] = made
    callback(f"transform_start:{command_key.KEY_NAME}")
    assert did == []
    for action, what in (
        (f"transform_tap:{command_key.KEY_NAME}", "press"),
        (f"transform_stop:{command_key.KEY_NAME}", "press"),
        (f"transform_cancel:{command_key.KEY_NAME}", "cancel"),
        (command_key.CANCEL, "cancel"),
    ):
        done.clear()
        callback(action)
        assert done.wait(5) and did[-1] == what


def test_once_listens_and_again_does_what_was_said(talkies, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(
        "talkies.daemon.find_model",
        lambda *_a: SimpleNamespace(model="qwen3", server="Ollama"),
    )
    monkeypatch.setattr(
        "talkies.daemon.chat",
        lambda _local, _system, prompt, **_k: asked.append(prompt) or "Please send the document.",
    )
    talkies.transcriber.transcribe = lambda _path: ("Make this more formal.", {})
    assert command_key.press(talkies)["ok"]
    assert command_key.listening(talkies) and talkies.active.hands_free
    done = command_key.press(talkies)
    assert done["ok"] and done["instruction"] == "Make this more formal."
    assert done["text"] == "Please send the document." and "hey can u send the doc" in asked[0]
    assert not command_key.listening(talkies)


def test_it_never_ends_a_meeting_and_says_why_nothing_happens(talkies) -> None:
    talkies.handle({"command": "start", "mode": "meeting"})
    refused = command_key.press(talkies)
    assert not refused["ok"] and talkies.active.mode == "meeting"
    assert talkies.states[-1]["message"] == "Already recording a meeting"
    assert not command_key.cancel(talkies)["ok"] and talkies.active.mode == "meeting"
    talkies.handle({"command": "cancel"})


def test_without_a_writing_model_the_pill_says_what_to_do(talkies, monkeypatch) -> None:
    told = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_how: told.append(said))
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a: None)
    talkies.transcriber.transcribe = lambda _path: ("Make this shorter.", {})
    command_key.press(talkies)
    done = command_key.press(talkies)
    said = talkies.states[-1]
    assert (said["message"], said["detail"]) == ("No local model", "Start Ollama or LM Studio")
    assert not done["ok"] and "or choose another way to edit text" in done["error"]
    assert told[-1] == ("Command Mode needs a local model", done["error"])


def test_escape_cancels_it_and_is_the_apps_otherwise(talkies) -> None:
    listener = mac()
    listener.commanding = lambda: command_key.listening(talkies)
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is False
    heard(listener)
    command_key.press(talkies)
    assert listener._on_event(macos._KEY_DOWN, ESCAPE, 0, False) is True
    assert heard(listener) == [command_key.CANCEL]
    command_key.cancel(talkies)
    assert talkies.active is None and not talkies.injector.field


# ---- the menus -----------------------------------------------------------------------------------


def test_both_menus_begin_it_beside_the_transforms(talkies) -> None:
    status = {"ok": True, "state": "idle", "permissions": GRANTED, "transforms": []}
    state = macos_app.menu_state(status, microphone="granted")
    items = macos_app.menu_items(state, status, microphone="granted")
    [item] = [one for one in items if one.title == "Command Mode"]
    assert item.enabled and talkies.handle(dict(REQUESTS[item.action]))["ok"]
    assert command_key.listening(talkies)
    status |= {"state": "recording", "mode": "command"}
    state = macos_app.menu_state(status, microphone="granted")
    titles = {one.title: one for one in macos_app.menu_items(state, status, microphone="granted")}
    assert not titles["Command Mode"].enabled and titles["Stop and Edit"].enabled


# ---- the window ----------------------------------------------------------------------------------


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_settings_and_shortcuts_have_it_off_and_on(tmp_path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
Object.assign(settings.options, { command_key: "" });
const capture = { state: "captured", binding: "Control+Super+e" };
H.routes["/api/hotkey/capture"] = () => ({ ok: true, capture });
await loadSettings();
S.set.pane = "keys";
go("settings");
await H.advance(0);
const row = () => page().split('data-row="command_key"')[1].split('data-row="')[0];
const off = row();
await chooseOwnKey({ dataset: { ownKey: "command_key" }, removeAttribute() {} });
await H.advance(0);
const on = row();
go("shortcuts");
await H.advance(0);
const shortcut = () =>
  region("keys").innerHTML.split("<b>Command Mode</b>")[1].split("</div>")[0];
const shown = shortcut();
settings.options.command_key = "";
await loadSettings();
updateShortcuts();
return {
  off: ["Off until you choose one", "Choose a key…", "Turn off"].map((x) => off.includes(x)),
  on: ["<kbd", "Change…", "Turn off"].map((x) => on.includes(x)),
  sent: H.sent("/api/options").map((r) => r.body),
  shown: shown.includes("<kbd"),
  link: shortcut().includes('data-setting="command_key"'),
};
""",
    )
    assert result == {
        "off": [True, True, False],
        "on": [True, True, True],
        "sent": [{"key": "command_key", "value": KEY}],
        "shown": True,
        "link": True,
    }


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_the_palette_leads_to_its_key(tmp_path) -> None:
    result = palette(
        tmp_path,
        """
S.settings = { switches: {}, options: { command_key: "" } };
H.routes["/api/settings"] = () => ({ ok: true, settings: S.settings });
mod("k");
typed("command mode");
await H.advance(300);
const first = PALETTE.rows()[0];
const off = [first.id, first.name.html ?? first.name];
key("Enter");
await H.advance(0);
const page = S.page;
S.settings.options.command_key = "Control+Super+e";
const keys = COMMANDS.find((one) => one.id === "command-mode").anywhere();
return { off, page, caps: keys.includes("<kbd") };
""",
    )
    assert result["off"][0] == "command-mode" and result["page"] == "settings" and result["caps"]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_the_keyboard_stays_on_the_row_whose_key_was_chosen_or_turned_off(tmp_path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
Object.assign(settings.options, { command_key: "", read_key: "Control+Super+r" });
let capture = { state: "captured", binding: "Control+Super+e" };
H.routes["/api/hotkey/capture"] = () => ({ ok: true, capture });
await loadSettings();
S.set.pane = "keys";
go("settings");
await H.advance(0);
const at = () => document.activeElement.dataset?.ownKey || "";
const pressKey = async (off) => {
  const button = new H.El("button");
  Object.assign(button.dataset, { ownKey: "command_key" }, off ? { off: "" } : {});
  button.focus();
  const done = ownKeyPressed(button);
  if (!off) document.activeElement = document.body; // disabled while it listens
  await done;
  await H.advance(0);
  return at();
};
const picked = await pressKey(false);
const off = await pressKey(true);
capture = { state: "timeout" };
const none = await pressKey(false);
// Gone on to something else meanwhile: it stays there.
const button = new H.El("button");
button.dataset.ownKey = "command_key";
const done = ownKeyPressed(button);
nodes.nav.focus();
await done;
return { picked, off, none, left: document.activeElement === nodes.nav };
""",
    )
    own = "command_key"
    assert result == {"picked": own, "off": own, "none": own, "left": True}
