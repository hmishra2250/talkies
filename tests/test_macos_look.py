"""The card on which a long dictation is looked over (macos_look.py): where it stands, what its page
may ask for, and that nothing is kept for it when no dictation is offered."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from talkies import macos_look
from talkies.macos_look import ABOVE_PILL, LEAST, MARGIN, WIDTH, asked, look_rect, look_url

ON_MAC = sys.platform == "darwin"
BASE, KEY = "http://127.0.0.1:8765/", "k" * 40
PAGE = f"{BASE}?shell=mac&look=1#t={KEY}"


def test_it_stands_over_the_pill_as_tall_as_its_words() -> None:
    assert look_rect((0, 0, 1512, 900), 420) == ((1512 - WIDTH) / 2, ABOVE_PILL, WIDTH, 420)
    assert look_rect((1512, 40, 1000, 900), 50) == (1712, 40 + ABOVE_PILL, WIDTH, LEAST)


def test_a_long_one_stays_on_the_screen() -> None:
    x, y, wide, high = look_rect((0, 25, 1024, 560), 4000)
    assert (x, y) == ((1024 - WIDTH) / 2, 25 + ABOVE_PILL)
    assert wide == WIDTH and y + high == 25 + 560 - MARGIN


def test_its_page_is_the_dashboards_own_with_the_key_kept_from_the_address() -> None:
    assert look_url(BASE, KEY) == PAGE


@pytest.mark.parametrize(
    "body",
    [
        None,
        "leave",
        {"look": "open"},
        {"look": "size", "height": "tall"},
        {"look": "paste", "transcript_id": 7, "stamp": "abc"},
        {"look": "paste", "transcript_id": 7, "stamp": "abc", "order": [["one"]]},
    ],
)
def test_what_its_page_may_not_ask_for(body) -> None:
    assert asked(body) is None


@pytest.fixture
def card(monkeypatch):
    if not ON_MAC:
        pytest.skip("needs AppKit")
    pytest.importorskip("AppKit")
    pytest.importorskip("WebKit")
    did: list = []
    look = macos_look.look_class().alloc().init()
    window = SimpleNamespace(up=False)
    window.isVisible = lambda: window.up
    window.setFrame_display_ = lambda *_: None
    window.makeKeyWindow = lambda: did.append("keys")
    window.makeFirstResponder_ = window.setDelegate_ = lambda _it: None
    window.close = lambda: did.append("let go")

    def show(up: bool) -> None:
        window.up = up
        did.append("shown" if up else "hidden")

    window.orderFrontRegardless = lambda: show(True)
    window.orderOut_ = lambda _sender: show(False)
    handlers = SimpleNamespace(removeScriptMessageHandlerForName_=lambda _name: None)
    web = SimpleNamespace(
        loadRequest_=lambda request: did.append(str(request.URL().absoluteString())),
        evaluateJavaScript_completionHandler_=lambda script, _: did.append(script),
        setNavigationDelegate_=lambda _it: None,
        configuration=lambda: SimpleNamespace(userContentController=lambda: handlers),
    )

    def create() -> None:
        look.panel, look.web = window, web

    look.create = create
    look.ask = did.append
    look.owner = SimpleNamespace(core=SimpleNamespace(dispatch=did.append))
    look.did, look.window = did, window
    look.hear = lambda body: look.userContentController_didReceiveScriptMessage_(
        None, SimpleNamespace(body=lambda: body)
    )
    return look


def test_its_page_is_there_while_one_is_offered_and_gone_after(card) -> None:
    card.ready(None, BASE, True, KEY)
    assert card.did == []
    card.ready(7, BASE, True, KEY)
    card.ready(7, BASE, True, KEY)
    assert card.did == [PAGE]  # loaded once, and not shown
    card.ready(None, BASE, True, KEY)
    assert card.did[1:] == ["let go"] and card.panel is None


def test_it_is_shown_when_its_page_has_the_words(card) -> None:
    card.show(7, BASE, True, KEY)
    assert card.did == [PAGE] and not card.window.up
    card.webView_didFinishNavigation_(None, None)
    assert card.did[1:] == ["openLook(7)"]
    card.hear({"look": "size", "height": 380})
    assert card.did[2:] == ["shown", "keys"]
    card.windowDidResignKey_(None)  # a click elsewhere: what was moved stays as it is
    card.ready(None, BASE, True, KEY)
    assert card.window.up


def test_it_goes_when_another_dictation_begins(card) -> None:
    card.make_way()
    assert card.did == []
    card.show(7, BASE, True, KEY)
    card.webView_didFinishNavigation_(None, None)
    card.hear({"look": "size", "height": 380})
    card.did.clear()
    card.make_way()
    assert card.did == ["hidden", "closeLook()"]


def test_it_goes_before_anything_is_pasted(card) -> None:
    card.show(7, BASE, True, KEY)
    card.webView_didFinishNavigation_(None, None)
    card.hear({"look": "size", "height": 380})
    card.did.clear()
    card.hear({"look": "paste", "transcript_id": 7, "stamp": "abc", "order": [[1], [0, 2]]})
    assert card.did == ["hidden", "closeLook()"]
    card.sendPaste_({"transcript_id": 7, "stamp": "abc", "order": [[1], [0, 2]]})
    assert card.did[2:] == [
        {"command": "look_paste", "transcript_id": 7, "stamp": "abc", "order": [[1], [0, 2]]}
    ]


def test_escape_leaves_it_and_a_recording_that_is_gone_only_closes_it(card) -> None:
    card.show(7, BASE, True, KEY)
    card.hear({"look": "leave"})
    assert card.did[-1] == {"command": "look_leave"}
    card.did.clear()
    card.show(8, BASE, True, KEY)
    card.hear({"look": "close"})
    assert {"command": "look_leave"} not in card.did and card.wanted is None
