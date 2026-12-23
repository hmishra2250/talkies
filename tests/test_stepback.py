"""Stepping back through what was said, with the paste-last shortcut held."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest
from mac_keyboard import eventually
from test_service import service

from talkies import macos, stepback
from talkies.overlay import _normalise_state, pill_content

V, ESCAPE, CONTROL_KEY, COMMAND_KEY, SHIFT_KEY = 9, 53, 59, 55, 56
# The flags macOS gives a key event, with the bits that say it is the left one.
CONTROL, COMMAND, SHIFT = 0x40000 | 0x1, 0x100000 | 0x8, 0x20000 | 0x2
BOTH = CONTROL | COMMAND
NOW = datetime(2026, 12, 24, 18, 50).astimezone()


# ---- the keys ------------------------------------------------------------------------------------


class Keys:
    """The event tap hearing keys go down and up, with the flags macOS gives them."""

    def __init__(self, **options) -> None:
        self.sent: list[str] = []
        self.listener = macos.MacHotkeyListener(self.sent.append, **options)
        self.flags = 0

    def modifiers(self, flags: int) -> None:
        for code, flag in ((CONTROL_KEY, CONTROL), (COMMAND_KEY, COMMAND), (SHIFT_KEY, SHIFT)):
            if self.flags & flag != flags & flag:
                self.flags ^= flag
                self.listener._on_event(macos._FLAGS_CHANGED, code, self.flags, False)
        self.done()

    def down(self, code: int, *, repeat: bool = False) -> bool:
        taken = self.listener._on_event(macos._KEY_DOWN, code, self.flags, repeat)
        self.done()
        return taken

    def tap(self, code: int) -> bool:
        taken = self.down(code)
        assert self.listener._on_event(macos._KEY_UP, code, self.flags, False) is taken
        self.done()
        return taken

    def done(self) -> None:
        while not self.listener._events.empty():
            self.listener._take(self.listener._events.get_nowait())


def test_pressed_once_and_let_go_it_pastes_the_last_when_the_keys_are_up() -> None:
    keys = Keys()
    keys.modifiers(BOTH)
    assert keys.tap(V)  # never the app's
    assert keys.sent == []  # ⌃ and ⌘ are still down: the app would get ⌃⌘V
    keys.modifiers(COMMAND)
    assert keys.sent == []
    keys.modifiers(0)
    assert keys.sent == ["paste_last"]
    keys.modifiers(BOTH)
    keys.modifiers(0)
    assert keys.sent == ["paste_last"]  # the modifiers alone are nothing


def test_each_further_press_steps_and_letting_go_pastes_the_one_shown() -> None:
    keys = Keys()
    keys.modifiers(BOTH)
    keys.tap(V)
    keys.tap(V)
    keys.down(V)
    for _ in range(5):  # held down, it doesn't run away
        assert keys.down(V, repeat=True)
    keys.listener._on_event(macos._KEY_UP, V, keys.flags, False)
    assert keys.sent == ["recall_back", "recall_back"]
    keys.modifiers(BOTH | SHIFT)
    assert keys.tap(V)
    keys.modifiers(BOTH)
    assert keys.sent[2:] == ["recall_forward"]
    keys.modifiers(CONTROL)
    assert len(keys.sent) == 3
    keys.modifiers(0)
    assert keys.sent[3:] == ["recall_paste"]


def test_esc_leaves_without_pasting_and_never_reaches_the_app() -> None:
    keys = Keys()
    keys.modifiers(BOTH)
    keys.tap(V)
    keys.tap(V)
    assert keys.tap(ESCAPE)
    keys.modifiers(0)
    assert keys.sent == ["recall_back", "recall_leave"]
    assert not keys.tap(ESCAPE)  # the app's again
    # After one press alone too: nothing was shown, and nothing is pasted.
    keys.modifiers(BOTH)
    keys.tap(V)
    assert keys.tap(ESCAPE)
    keys.modifiers(0)
    assert keys.sent == ["recall_back", "recall_leave"]


def test_with_shift_from_the_start_it_is_the_apps() -> None:
    keys = Keys()
    keys.modifiers(BOTH | SHIFT)
    assert not keys.tap(V)
    keys.modifiers(0)
    assert keys.sent == []


def test_a_key_held_since_before_the_shortcut_pastes_nothing() -> None:
    keys = Keys()
    keys.modifiers(BOTH)
    assert keys.down(V, repeat=True)
    keys.modifiers(0)
    assert keys.sent == []


def test_the_users_own_shortcut_is_the_one_that_steps() -> None:
    keys = Keys(shortcuts={"g": "paste_last"})
    keys.modifiers(BOTH)
    assert not keys.tap(V)
    keys.tap(5)
    keys.tap(5)
    keys.modifiers(0)
    assert keys.sent == ["recall_back", "recall_paste"]


class Held:
    """What macOS says is held (mac_keys.RealKeys)."""

    def __init__(self, *codes: int) -> None:
        self.codes = set(codes)

    def down(self, code: int) -> bool:
        return code in self.codes


def test_keys_let_go_unheard_still_paste_the_one_shown() -> None:
    keys = Keys()
    keys.listener._keys = real = Held(CONTROL_KEY, COMMAND_KEY)
    keys.listener._watch = macos.HoldWatch(keys.listener._is_down)
    keys.modifiers(BOTH)
    keys.tap(V)
    keys.tap(V)
    look = keys.listener._watch.look
    keys.listener._let_go(look(keys.listener._held()))
    real.codes.clear()
    for _ in range(2):
        keys.listener._let_go(look(keys.listener._held()))
    keys.done()
    assert keys.sent == ["recall_back", "recall_paste"]


def test_when_no_more_keys_are_heard_the_card_goes() -> None:
    keys = Keys()
    keys.modifiers(BOTH)
    keys.tap(V)
    assert keys.listener._deaf(1.0) == []  # nothing is shown yet
    keys.modifiers(0)
    keys.modifiers(BOTH)
    keys.tap(V)
    keys.tap(V)
    assert [action.command for action in keys.listener._deaf(1.0)] == ["recall_leave"]


def test_after_a_moment_without_ears_nothing_is_pasted_unseen() -> None:
    keys = Keys()
    keys.listener._keys = Held()
    keys.listener._watch = macos.HoldWatch(keys.listener._is_down)
    keys.modifiers(BOTH)
    keys.tap(V)
    keys.tap(V)
    keys.listener._after_gap()
    keys.done()
    assert "recall_leave" in keys.sent and "recall_paste" not in keys.sent


# ---- what is stepped through ---------------------------------------------------------------------


def _row(number: int, text: str, *, app: str = "Slack", ago: float = 0.0, **more) -> dict:
    then = NOW - timedelta(minutes=ago)
    return {"id": number, "text": text, "app_name": app, "created_at": then.isoformat(), **more}


def _stepping(rows, **options):
    shown: list = []
    asked: list = []

    def recent(since, limit):
        asked.append((since, limit))
        return rows

    options.setdefault("is_private", lambda row: bool(row.get("private")))
    return stepback.StepBack(recent, shown.append, **options), shown, asked


def test_the_second_press_shows_the_one_before_the_last() -> None:
    stepping, shown, asked = _stepping(
        [
            _row(9, "the last", ago=1),
            _row(8, "the one\nbefore it", ago=4),
            _row(5, "older", app="", ago=1200),
        ]
    )
    stepping.step(1, NOW)
    assert asked == [(NOW - timedelta(hours=24), 9)]
    assert shown[-1] == {
        **{"kind": "recall", "message": "the one before it"},
        "detail": "Slack, 18:46 · 2 of 3",
    }
    stepping.step(1, NOW)
    assert shown[-1]["detail"] == "Yesterday 22:50 · 3 of 3"
    stepping.step(1, NOW)  # round to the last one said, as ⌘Tab goes round
    assert shown[-1]["message"] == "the last" and shown[-1]["detail"].endswith("1 of 3")
    stepping.step(-1, NOW)
    assert shown[-1]["detail"].endswith("3 of 3")
    assert len(asked) == 1  # what is stepped through doesn't change under the hand
    assert stepping.take().id == 5
    assert shown[-1] is None and stepping.take() is None


def test_nothing_said_yet_and_leaving() -> None:
    stepping, shown, _asked = _stepping([])
    with pytest.raises(ValueError, match="No dictation"):
        stepping.step(1, NOW)
    stepping.leave()
    assert shown == []  # no card was up
    stepping, shown, _asked = _stepping([_row(1, "only one")])
    stepping.step(1, NOW)
    assert shown[-1]["detail"].endswith("1 of 1")
    stepping.leave()
    assert shown[-1] is None


def test_a_private_one_shows_its_words_only_when_stopped_at() -> None:
    rows = [_row(3, "last"), _row(2, "my salary", private=True), _row(1, "first")]
    stepping, shown, _asked = _stepping(rows, landed_seconds=0.05)
    stepping.step(1, NOW)
    assert shown[-1]["message"] == "Private dictation"
    assert shown[-1]["detail"].endswith("2 of 3")
    stepping.step(1, NOW)  # passed: never shown
    time.sleep(0.12)
    assert all("salary" not in state["message"] for state in shown)
    stepping.step(-1, NOW)
    assert eventually(lambda: shown[-1]["message"] == "my salary")
    stepping.leave()


@pytest.mark.parametrize(
    ("app", "ago", "said"),
    [
        ("Slack", 4, "Slack, 18:46"),
        ("", 4, "18:46"),
        ("Mail", 60 * 20, "Mail, yesterday 22:50"),
        ("Mail", 60 * 24 * 12, "Mail, 12 Dec, 18:50"),
    ],
)
def test_where_and_when_it_was_said(app, ago, said) -> None:
    assert stepback.whereabouts(_row(1, "x", app=app, ago=ago), NOW) == said


# ---- the service ---------------------------------------------------------------------------------


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    pills: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    instance = service(tmp_path, monkeypatch)
    instance.pills = pills
    for number, text in enumerate(("first", "second", "third"), 1):
        instance.store.save(
            mode="dictation",
            text=text,
            audio_path=None,
            note_path=None,
            metadata={},
            status="cancelled" if number == 2 else "pasted",
            app_name="Slack",
        )
    return instance


def _key(instance, command: str) -> dict:
    return instance.handle({"command": command, "mode": "dictation", "source": "hotkey"})


def test_letting_go_pastes_the_one_shown_into_the_app_in_front(talkies) -> None:
    assert _key(talkies, "recall_back")["ok"]
    assert talkies.pills[-1]["message"] == "second"  # a cancelled one too: those words are lost
    _key(talkies, "recall_back")
    assert talkies.pills[-1]["message"] == "first"
    done = _key(talkies, "recall_paste")
    assert done["ok"] and done["delivery"] == "paste"
    assert talkies.injector.value == "first"
    assert talkies.pills[-1] == {"status": "hidden"}


def test_while_the_last_is_transcribed_it_says_so(talkies) -> None:
    """Nothing was pasted and nothing said."""

    said: list[dict] = []
    talkies._say = said.append
    _key(talkies, "recall_back")
    talkies._operation_lock.acquire()
    try:
        assert not _key(talkies, "recall_paste")["ok"]
    finally:
        talkies._operation_lock.release()
    assert said[-1]["message"] == "Talkies is busy"


def test_leaving_pastes_nothing(talkies) -> None:
    _key(talkies, "recall_back")
    assert _key(talkies, "recall_leave")["ok"]
    assert talkies.pills[-1] == {"status": "hidden"}
    assert talkies.injector.value == ""
    assert not _key(talkies, "recall_paste")["ok"]


def test_the_pill_says_again_what_is_recorded(talkies) -> None:
    talkies.handle({"command": "start", "mode": "note"})
    _key(talkies, "recall_back")
    _key(talkies, "recall_leave")
    assert talkies.pills[-1]["message"] == "Voice note"
    talkies.handle({"command": "cancel"})


def test_only_dictations_of_the_last_day_made_here(talkies) -> None:
    store = talkies.store
    since = datetime.now().astimezone() - timedelta(hours=24)
    rows = {"mode": "dictation", "audio_path": None, "note_path": None, "status": "pasted"}
    store.save(**{**rows, "mode": "note"}, text="a note", metadata={})
    store.save(**rows, text="  ", metadata={})
    store.save(**rows, text="brought over", metadata={"source": "wispr"})
    assert [row["text"] for row in store.recent_dictations(since, 9)] == [
        *("third", "second", "first")
    ]
    assert [row["text"] for row in store.recent_dictations(since, 2)] == ["third", "second"]
    # The last one is there however long ago it was said: ⌃⌘V pastes it too.
    later = datetime.now().astimezone() + timedelta(hours=1)
    assert [row["text"] for row in store.recent_dictations(later, 9)] == ["third"]


# ---- the card ------------------------------------------------------------------------------------


def test_the_card_has_two_lines_and_says_where_it_is() -> None:
    state = _normalise_state(
        {"kind": "recall", "message": "one " * 60, "detail": "Slack, 18:46 · 2 of 9"}
    )
    content = stepback.card(state)
    assert content.foot == "Slack, 18:46 · 2 of 9"
    assert state["auto_hide_ms"] == 0 and state["action"] == ""
    laid = stepback.lay_out(content, 280, 10, measure_text=len, measure_quiet=len)
    assert laid.lines == (("one " * 60).strip(),) and laid.how == stepback.HOW
    laid = stepback.lay_out(content, 100, 10, measure_text=len, measure_quiet=len)
    assert len(laid.lines) == 2 and laid.lines[1].endswith("…")
    narrow = stepback.lay_out(content, 40, 10, measure_text=len, measure_quiet=len)
    assert narrow.how == "" and narrow.foot == content.foot  # which one it is comes first
    assert stepback.card(_normalise_state({"kind": "live"})) is None
    assert pill_content(state) is not None  # a pill without the card has the words at least
