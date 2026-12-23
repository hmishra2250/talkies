"""The panel over any app, the Mac's window of it (macos_panel.py). Its window and its web view are
fakes here: a real one would come up over whatever is being done on the machine that runs this."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from talkies import macos, macos_app, macos_panel

ON_MAC = sys.platform == "darwin"
BASE, KEY = "http://127.0.0.1:8765/", "k" * 40
PAGE = f"{BASE}?shell=mac&panel=1#t={KEY}"


def test_its_page_is_the_windows_own_with_the_palette_alone() -> None:
    assert macos_panel.panel_url(BASE, KEY) == PAGE
    assert macos_panel.panel_url(BASE, None) == f"{BASE}?shell=mac&panel=1"


def test_the_page_is_loaded_once_and_again_for_a_restarted_talkies() -> None:
    load = macos_panel.page_to_load
    assert load(None, None, False, None) == "placeholder"
    assert load("placeholder", BASE, False, KEY) is None
    assert load("placeholder", BASE, True, KEY) == PAGE == load(None, BASE, True, KEY)
    assert load(PAGE, BASE, True, KEY) is None and load(PAGE, BASE, False, KEY) is None
    assert load(PAGE, BASE, True, "n" * 40) == macos_panel.panel_url(BASE, "n" * 40)


def test_it_stands_in_the_upper_third_in_the_middle_of_the_screen() -> None:
    x, y, width, height = macos_panel.panel_rect((0, 0, 1440, 875))
    assert (width, height) == macos_panel.SIZE and x == (1440 - 640) / 2
    assert 0 < 875 - (y + height) < 875 / 3
    assert macos_panel.panel_rect((-1920, 100, 1920, 1080))[0] == -1920 + 640
    # On a small screen it is all there.
    x, y, width, height = macos_panel.panel_rect((0, 0, 600, 480))
    assert x >= 0 and y >= 0 and x + width <= 600 and y + height <= 480


def test_it_opens_on_the_screen_with_the_pointer() -> None:
    screens = [(0, 0, 1440, 900), (1440, 0, 1920, 1080)]
    assert macos_panel.screen_under((10, 900), screens) == 0
    assert macos_panel.screen_under((1500, 40), screens) == 1
    assert macos_panel.screen_under((-5000, 0), screens) == 0


def test_only_what_the_page_may_ask_is_done() -> None:
    asked = macos_panel.asked
    assert asked({"panel": "close"}) == ("close", {})
    assert asked({"panel": "paste", "id": 7.0, "what": "heard"}) == (
        "paste",
        {"what": "heard", "transcript_id": 7},
    )
    assert asked({"panel": "paste", "what": "answer", "text": "x"}) == ("paste", {"what": "answer"})
    assert asked({"panel": "open", "id": 7}) == ("open", {"item": 7})
    assert asked({"panel": "open"}) == ("open", {"item": None})
    for wrong in (
        None,
        "close",
        {},
        {"panel": "quit"},
        {"panel": "paste"},
        {"panel": "open", "id": "x"},
    ):
        assert asked(wrong) is None


def test_the_menu_shows_its_key_and_ubuntus_has_no_such_item() -> None:
    status = {"ok": True, "state": "idle", "panel_key": "k"}

    def item(status):
        items = macos_app.menu_items(macos_app.menu_state(status), status)
        return next((entry for entry in items if entry.action == "togglePanel:"), None)

    assert (item(status).key, item(status).modifiers) == ("k", "ctrl+cmd")
    assert item({**status, "panel_key": ""}).key == ""
    assert item({**status, "panel_key": None}) is None


def test_the_listener_hears_the_key_that_settings_gives_it() -> None:
    listener = macos.MacHotkeyListener(lambda _command: None)
    listener.set_panel_key("k")
    assert "panel" in listener._shortcuts.values()
    others = [command for command in listener._shortcuts.values() if command != "panel"]
    listener.set_panel_key(None)
    assert list(listener._shortcuts.values()) == others


@pytest.fixture
def shown(monkeypatch):
    if not ON_MAC:
        pytest.skip("needs AppKit")
    pytest.importorskip("AppKit")
    pytest.importorskip("WebKit")
    did: list = []
    panel = macos_panel.panel_class().alloc().init()
    window = SimpleNamespace(up=False)
    window.isVisible = lambda: window.up
    window.setFrame_display_ = lambda *_: None

    def front() -> None:
        window.up = True
        did.append("shown")

    def out(_sender) -> None:
        panel.windowDidResignKey_(None)  # as AppKit says it, on the way out
        window.up = False
        did.append("hidden")

    window.orderFrontRegardless, window.orderOut_ = front, out
    window.makeKeyWindow = lambda: did.append("keys")
    window.makeFirstResponder_ = window.setDelegate_ = lambda _it: None
    panel.panel = window
    panel.web = SimpleNamespace(
        loadHTMLString_baseURL_=lambda *_: did.append("placeholder"),
        loadRequest_=lambda request: did.append(str(request.URL().absoluteString())),
        evaluateJavaScript_completionHandler_=lambda script, _: did.append(
            script.rpartition(" ")[2]
        ),
    )
    panel.owner = SimpleNamespace(
        core=SimpleNamespace(dispatch=did.append),
        showWindow=lambda view, item: did.append((view, item)),
    )
    panel.did = did
    return panel


def test_the_same_key_shows_and_hides_it_and_its_page_is_kept(shown) -> None:
    shown.toggle(BASE, True, KEY)
    assert shown.did == [PAGE, "panelOpened()", "shown", "keys"]
    shown.toggle(BASE, True, KEY)
    assert shown.did[4:] == ["hidden", "panelClosed()"]
    shown.did.clear()
    shown.toggle(BASE, True, KEY)
    assert shown.did == ["panelOpened()", "shown", "keys"]
    shown.did.clear()
    shown.windowDidResignKey_(None)  # a click elsewhere
    assert shown.did == ["hidden", "panelClosed()"]


def test_it_goes_before_anything_is_pasted(shown, monkeypatch) -> None:
    shown.toggle(BASE, True, KEY)
    shown.did.clear()
    message = SimpleNamespace(body=lambda: {"panel": "paste", "id": 7, "what": "text"})
    shown.userContentController_didReceiveScriptMessage_(None, message)
    assert shown.did == ["hidden", "panelClosed()"]  # and the paste a moment later
    shown.sendPaste_({"what": "text", "transcript_id": 7})
    assert shown.did[2:] == [{"command": "panel_paste", "what": "text", "transcript_id": 7}]


def test_it_opens_a_recording_in_the_window(shown) -> None:
    shown.toggle(BASE, True, KEY)
    message = SimpleNamespace(body=lambda: {"panel": "open", "id": 7})
    shown.userContentController_didReceiveScriptMessage_(None, message)
    assert shown.did[-1] == ("history", 7)


def test_it_is_made_ready_once_talkies_answers_and_shown_by_nobody(shown) -> None:
    window, web, made = shown.panel, shown.web, []
    shown.panel = shown.web = None

    def create() -> None:
        made.append(1)
        shown.panel, shown.web = window, web

    shown.create = create
    shown.refresh(None, False, None)
    shown.refresh(BASE, False, KEY)
    assert not made
    shown.refresh(BASE, True, KEY)
    shown.refresh(BASE, True, KEY)
    assert made == [1] and shown.did == [PAGE] and not window.up
