"""The chips above the Mac pill for what is copied while talking (macos_copies.py)."""

from __future__ import annotations

import queue
import sys

import pytest

from talkies import while_talking
from talkies.overlay import copies_update

if sys.platform != "darwin":
    pytest.skip("the macOS pill needs AppKit", allow_module_level=True)
pytest.importorskip("AppKit")

from talkies import macos_copies as mc  # noqa: E402
from talkies import macos_overlay as mo  # noqa: E402

pytestmark = pytest.mark.macos

LIVE = {"kind": "live", "message": "Listening"}


def _items(*names: str) -> list[dict]:
    found = [while_talking.Copied(key + 5, "x", 1.0, name) for key, name in enumerate(names)]
    return copies_update(while_talking.shown(found))


@pytest.fixture
def pill() -> mo.OverlayController:
    """A pill that is up at the foot of a screen, as far as it knows: no window is shown."""

    made = mo.OverlayController(queue.Queue(), appearance="light", reduce_motion=True)
    made.said = []
    made._announce = made.said.append
    made.state, made.visible = LIVE, True
    made.anchor = ((0.0, 0.0, 1440.0, 875.0), 720.0, 10.0)
    yield made
    made.visible = False


class Panel:
    """The chips' window, which no test shows."""

    def __init__(self, real) -> None:
        self.real = real

    def __getattr__(self, name: str):
        return getattr(self.real, name)

    def orderFrontRegardless(self) -> None:  # noqa: N802
        pass


@pytest.fixture
def chips() -> mc.CopyChips:
    made = mc.CopyChips(queue.Queue(), appearance="light", reduce_transparency=True)
    made.panel = Panel(made.panel)
    return made


def test_a_click_on_a_chip_sends_back_which_copy_it_was(chips) -> None:
    chips.render(_items("Safari", "client.py"))
    second = chips.chips[1]
    second.target.act_(None)
    assert chips.queue.get_nowait() == "drop_copy:6"
    assert str(second.number.stringValue()) == "[2]"
    assert second.button.accessibilityLabel() == "Leave out client.py"
    assert second.button.frame().size.width == second.width  # all of it can be clicked


def test_the_chips_stand_centred_just_above_the_pill(chips, pill) -> None:
    chips.show(_items("Safari"), pill)
    frame = chips.panel.frame()
    assert frame.origin.x + frame.size.width / 2 == pytest.approx(720, abs=1)
    assert frame.origin.y == 10 + mo.HEIGHT + mc.GAP
    assert chips.visible and pill.said == ["Copied from Safari"]
    # Where the pill was dragged to the top of the screen there is only room under it.
    pill.anchor = (pill.anchor[0], 5.0, 875.0 - mo.HEIGHT)
    chips.follow(pill)
    assert chips.panel.frame().origin.y < 875 - mo.HEIGHT
    assert chips.panel.frame().origin.x == 0


def test_the_chips_are_there_only_while_something_is_recorded(chips, pill) -> None:
    chips.show(_items("Safari"), pill)
    pill.state = {"kind": "work", "message": "Transcribing"}
    chips.follow(pill)
    assert not chips.visible
    pill.state = LIVE  # an error of the dictation before was shown for a moment
    chips.follow(pill)
    assert chips.visible
    chips.show([], pill)
    assert not chips.visible


def test_the_chips_come_back_with_the_pill_after_a_card_took_its_place(
    chips, pill, monkeypatch
) -> None:
    area = (0.0, 0.0, 1440.0, 875.0)
    monkeypatch.setattr(mo, "_caret_rect", lambda: None)
    monkeypatch.setattr(mo, "_target_screen", lambda _caret=None: None)
    monkeypatch.setattr(mo, "_visible_area", lambda _screen: area)
    monkeypatch.setattr(mo, "_screen_name", lambda _screen: "")
    pill.panel = Panel(pill.panel)
    pill.moved = lambda: chips.follow(pill)
    chips.show(_items("Safari"), pill)
    assert chips.visible
    pill.hide()  # an earlier dictation, stepped back to while this one records
    assert not chips.visible
    pill.show(LIVE)
    assert chips.visible
    pill.hide()


def test_many_copies_take_a_second_row_and_long_names_are_cut() -> None:
    spots, size = while_talking.chip_rows([200.0, 200.0, 100.0], 22, 6, 460)
    assert spots == [(0, 28), (206, 28), (153, 0)]
    assert size == (406.0, 50)
    assert while_talking.chip_rows([], 22, 6, 460) == ([], (0.0, 0.0))


def test_a_long_name_is_cut(chips) -> None:
    chips.render(_items("a_rather_long_module_name_for_the_tests_of_chips.py"))
    assert chips.chips[0].name.frame().size.width <= mc.NAME_MAX + 2 * mo.TEXT_INSET


def test_a_queue_item_that_is_only_chips_is_not_a_state() -> None:
    from talkies.overlay import OverlayHandle, level_update, partial_update

    item = while_talking.shown([])
    assert copies_update(item) == [] and level_update(item) is None
    assert partial_update(item) is None and copies_update(LIVE) is None
    sent: queue.Queue = queue.Queue()
    handle = OverlayHandle(sent, queue.Queue(), None, None, lambda _action: None)
    handle.publish(item)
    assert sent.get_nowait() == item and handle.shown is None
