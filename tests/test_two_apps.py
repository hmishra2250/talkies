"""Two dictations, two apps: the words of the first never land in the app where a newer one began.
They are left on the clipboard and in History, and the pill says so."""

from __future__ import annotations

import contextlib
import json
import types
from datetime import datetime
from pathlib import Path

import pytest
from test_clipboard_restore import PLAIN, RICH
from test_delivery_place import CLASSES, LONG, _mac, _moving
from test_landing import Desk
from test_overlapping import START, STOP, dictate, eventually
from test_overlapping import talkies as talkies
from test_wayland import FakeWayland

from talkies import apps, injector, landing, place, wayland
from talkies.injector import NewerBeganThere
from talkies.recording import ActiveRecording

SCREEN_AWAY = injector._mac_screen_away  # before conftest replaces it
HERE, THERE, THIRD = ("42", "one", "body"), ("77", "one", "body"), ("88", "one", "body")
ASIDE = {
    "kind": "error",
    "message": "Copied, not pasted",
    "detail": "You had begun another dictation",
}


@pytest.fixture
def desk(talkies, monkeypatch) -> Desk:  # noqa: F811
    talkies.injector = Desk()
    monkeypatch.setattr(talkies, "_watch_edits", lambda *_args: None)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda target: f"app {target}")
    return talkies.injector


def _metadata(talkies, text: str) -> tuple[str, dict]:  # noqa: F811
    row = next(row for row in talkies.store.recent(9) if row["text"] == text)
    return row["status"], json.loads(row["metadata_json"])


@pytest.mark.parametrize("where", [landing.FOLLOW, landing.ASK, landing.RETURN])
@pytest.mark.parametrize("ended", [False, True])  # the newer one, before the first is ready
def test_the_first_words_stay_out_of_the_app_the_next_ones_are_for(
    talkies,
    desk,
    where,
    ended,  # noqa: F811
) -> None:
    talkies.config.behavior.paste_where = where
    dictate(talkies)
    desk.at = THERE
    talkies.handle(START)
    if ended:
        talkies.begin(STOP)
    talkies.transcriber.go.set()
    assert eventually(lambda: desk.clipboard == "old words 1")
    if not ended:
        assert desk.text == {}
        talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)
    assert desk.text == {THERE: "old words 2"} and desk.went_back == 0
    status, metadata = _metadata(talkies, "old words 1")
    assert status == "saved" and metadata["aside"] is True
    assert ASIDE in talkies.pills and talkies._held is None
    assert _metadata(talkies, "old words 2")[0] == "pasted"


@pytest.mark.parametrize("at", [HERE, THIRD])
def test_the_first_words_are_pasted_anywhere_else(talkies, desk, at) -> None:  # noqa: F811
    dictate(talkies)
    desk.at = THERE
    talkies.handle(START)
    desk.at = at  # gone back, or on to a third app, while still talking
    talkies.transcriber.go.set()
    assert eventually(lambda: desk.text == {at: "old words 1"})
    desk.at = THERE
    talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)
    assert desk.text == {at: "old words 1", THERE: "old words 2"} and desk.clipboard == ""


def test_two_dictations_in_one_app_are_both_pasted_there(talkies, desk) -> None:  # noqa: F811
    dictate(talkies)
    dictate(talkies)
    talkies.transcriber.go.set()
    assert eventually(lambda: talkies.idle)
    assert desk.text == {HERE: "old words 1old words 2"} and desk.clipboard == ""


def test_a_recording_is_told_from_one_with_the_same_fields(talkies) -> None:
    now = datetime.now().astimezone()
    first, second = (ActiveRecording("dictation", now, Path("a.wav")) for _ in range(2))
    talkies._finishing[:] = [first, second]
    try:
        assert [one is second for one in talkies.newer(first)] == [True]
        assert talkies.newer(second) == []
    finally:
        talkies._finishing.clear()


def test_a_meeting_begun_since_is_for_no_app(talkies, desk) -> None:  # noqa: F811
    dictate(talkies)
    desk.at = THERE
    talkies.handle({"command": "start", "mode": "meeting"})
    talkies.transcriber.go.set()
    assert eventually(lambda: desk.text == {THERE: "old words 1"})


def test_words_that_would_be_asked_about_are_copied_while_the_pill_is_taken(
    talkies,
    desk,  # noqa: F811
) -> None:
    """The same app, another field: the pill can't ask, as it shows the next recording."""

    talkies.config.behavior.paste_where = landing.ASK
    dictate(talkies)
    desk.at = ("42", "one", "subject")
    talkies.handle(START)
    talkies.transcriber.go.set()
    assert eventually(lambda: desk.clipboard == "old words 1")
    assert eventually(lambda: ASIDE in talkies.pills)
    assert desk.text == {} and talkies._held is None


@pytest.mark.parametrize("ended", [False, True])  # the newer one, before the first is ready
@pytest.mark.parametrize("at", [HERE, THERE])  # where the newer one is for
def test_an_app_it_names_does_not_come_forward_under_the_next_one(
    talkies,
    desk,  # noqa: F811
    monkeypatch,
    at,
    ended,
) -> None:
    """ "Type in Slack, ...", and at once the next dictation: that one went to Slack too."""

    def forward(target, _front) -> bool:
        desk.at = (target, "one", "body")
        return True

    monkeypatch.setattr(apps, "available", lambda: True)
    monkeypatch.setattr(apps, "running", lambda: {"Slack": THIRD[0], "Mail": HERE[0]})
    monkeypatch.setattr(apps, "bring_forward", forward)
    talkies.config.behavior.voice_routing = True
    say = talkies.transcriber.transcribe

    def heard(path):
        text, about = say(path)
        return text.replace("old words 1", "Type in Slack, old words 1"), about

    monkeypatch.setattr(talkies.transcriber, "transcribe", heard)
    dictate(talkies)
    desk.at = at
    talkies.handle(START)
    if ended:
        talkies.begin(STOP)
    talkies.transcriber.go.set()
    assert ended or eventually(lambda: not talkies._finishing)
    if not ended:
        talkies.begin(STOP)
    assert eventually(lambda: talkies.idle)
    assert desk.text == {at: "old words 2"} and desk.clipboard.casefold() == "old words 1"
    assert ASIDE in talkies.pills


def test_an_app_it_names_that_is_in_front_gets_its_words(talkies, desk, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(apps, "available", lambda: True)
    monkeypatch.setattr(apps, "running", lambda: {"Slack": THERE[0], "Mail": HERE[0]})
    talkies.config.behavior.voice_routing = True
    say = talkies.transcriber.transcribe
    monkeypatch.setattr(
        talkies.transcriber, "transcribe", lambda path: (f"Type in Slack, {say(path)[0]}", {})
    )
    dictate(talkies)
    desk.at = THERE
    talkies.handle(START)
    talkies.transcriber.go.set()
    assert eventually(lambda: THERE in desk.text)
    assert desk.text[THERE].casefold() == "old words 1"


def test_a_clipboard_that_cant_be_written_is_said_too(talkies, desk, monkeypatch) -> None:  # noqa: F811
    inject = desk.inject

    def refusing(text, *, paste=True, **how):
        if not paste:
            raise injector.InjectionError("Could not update the clipboard")
        return inject(text, **how)

    monkeypatch.setattr(desk, "inject", refusing)
    dictate(talkies)
    desk.at = THERE
    talkies.handle(START)
    talkies.transcriber.go.set()
    assert eventually(lambda: any(p.get("message") == "Couldn’t paste" for p in talkies.pills))
    assert eventually(lambda: _metadata(talkies, "old words 1")[0] == "failed")
    assert desk.text == {}


def test_a_recording_that_is_just_starting_is_waited_for(talkies, desk) -> None:  # noqa: F811
    """Its app isn't known until it has started: the first one's paste waits for that."""

    capture = desk.capture_target
    dictate(talkies)
    began = types.SimpleNamespace(asked=False)

    def slowly() -> str:
        if not began.asked and talkies._finishing and talkies.active is None:
            began.asked = True
            talkies.transcriber.go.set()  # the first is ready to paste at this very moment
            injector.time.sleep(0.2)
            assert desk.text == {}
        return capture()

    desk.at, desk.capture_target = THERE, slowly
    talkies.handle(START)
    assert began.asked and eventually(lambda: desk.clipboard == "old words 1")
    assert desk.text == {}


# ---- right before the paste key ----------------------------------------------------------------


@pytest.mark.parametrize("text", ["First line\nsecond line", LONG], ids=["short", "long"])
def test_moving_to_the_newer_ones_window_at_any_moment(monkeypatch, text) -> None:
    outcomes, step, ran = set(), 0, [1]
    while step <= ran[0]:  # until the move would come after everything Talkies did
        step += 1
        with monkeypatch.context() as patch:
            desk, pasted, ran = _moving(patch, "20", step)
            paster = injector.TextInjector(restore_delay_ms=0, readable_terminals=True)
            try:
                paster.inject(text, target_window_id="20", not_into=lambda window: window == "10")
                outcome = "pasted"
            except injector.InjectionError as exc:
                outcome = type(exc).__name__
            outcomes.add(outcome)
            there = [keys for window, keys, _text in pasted if window == "10"]
            if outcome in ("pasted", "NewerBeganThere"):
                assert there == [], step
            if outcome == "NewerBeganThere":
                assert pasted == [] and desk.x11.text() == b"older copy"
            # Between the last look and the key nothing can be seen: it is never called pasted.
            assert len(there) <= 1
    assert {"pasted", "NewerBeganThere"} <= outcomes
    assert CLASSES["10"] == "gedit"  # which would have taken the words


def test_on_a_mac_the_app_in_front_is_asked_about_right_before_the_key(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    asked: list[str | None] = []

    def not_into(app):
        asked.append(app)
        return app == "77"

    paster.inject("hello", target_window_id="42", not_into=not_into)
    assert mac.sent == ["hello"] and asked == ["42"]
    mac.front["app"] = ("77", "Mail")
    with pytest.raises(NewerBeganThere) as caught:
        paster.inject("and more", target_window_id="42", not_into=not_into)
    assert caught.value.verdict == place.MOVED and mac.sent == ["hello"]
    assert [item.kinds for item in mac.board.items] == [RICH]


def _during_the_wait(move):
    """``not_into`` for a newer dictation that began in the app "77". Finding out can take
    seconds, while that one starts; ``move`` is what the user does meanwhile."""

    def not_into(app):
        move()
        return app == "77"

    return not_into


def test_on_a_mac_moving_to_the_newer_ones_app_during_the_wait(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    not_into = _during_the_wait(lambda: mac.front.update(app=("77", "Mail")))
    with pytest.raises(NewerBeganThere):
        injector.TextInjector().inject("hello", target_window_id="42", not_into=not_into)
    assert mac.sent == []
    assert [item.kinds for item in mac.board.items] == [RICH]


@pytest.mark.parametrize("text", ["ls -la", LONG], ids=["short", "long"])
def test_on_a_mac_moving_elsewhere_during_the_wait(monkeypatch, text) -> None:
    """From a terminal, where a long text goes in pieces, to an editor, which takes it whole."""

    mac = _mac(monkeypatch, app="Terminal")
    not_into = _during_the_wait(lambda: mac.front.update(app=("50", "TextEdit")))
    paster = injector.TextInjector(readable_terminals=True)
    paster.inject(text, target_window_id="42", submit=True, not_into=not_into)
    assert mac.sent == [text] and paster.pasted_into == "50"
    assert mac.keys == []  # and no Return in an app it wasn't said in


def test_on_a_mac_whose_app_never_stays_the_words_are_left_to_paste(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    apps = iter(range(100, 200))
    not_into = _during_the_wait(lambda: mac.front.update(app=(str(next(apps)), "TextEdit")))
    with pytest.raises(injector.InjectionError, match=injector.FOCUS_CHANGED):
        injector.TextInjector().inject("hello", target_window_id="42", not_into=not_into)
    assert mac.sent == [] and mac.board.items[0].kinds[PLAIN] == b"hello"


def test_on_wayland_moving_to_the_newer_ones_app_during_the_wait(monkeypatch) -> None:
    fake = FakeWayland(["42"]).install(monkeypatch)
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _target: "ctrl+v")
    not_into = _during_the_wait(lambda: fake.targets.__setitem__(0, "77"))
    with pytest.raises(NewerBeganThere):
        injector.TextInjector().inject("hello", target_window_id="42", not_into=not_into)
    assert fake.pressed == [] and fake.sets == ["hello", ("restored", ("text", "before"))]


def test_on_wayland_moving_to_a_terminal_during_the_wait(monkeypatch) -> None:
    """Where Ctrl+V pastes nothing: the keys are those of the app in front by then."""

    editor, terminal = "wayland:7:gnome-text-editor", "wayland:9:kgx"
    fake = FakeWayland([editor]).install(monkeypatch)
    not_into = _during_the_wait(lambda: fake.targets.__setitem__(0, terminal))
    injector.TextInjector().inject("ls", target_window_id=editor, submit=True, not_into=not_into)
    assert fake.pressed == ["ctrl+shift+v"]


def test_on_wayland_something_copied_during_the_wait_is_not_pasted_for_the_words(
    monkeypatch,
) -> None:
    fake = FakeWayland(["wayland:7:gnome-text-editor"]).install(monkeypatch)
    owned = [True]
    monkeypatch.setattr(wayland, "last_owned", lambda: owned[0])

    def copied() -> None:
        fake.clipboard, owned[0] = ("text", "their copy"), False

    with pytest.raises(injector.CopiedMeanwhile):
        injector.TextInjector().inject("hello", not_into=_during_the_wait(copied))
    assert fake.pressed == [] and fake.clipboard == ("text", "their copy")
    assert fake.sets == ["hello"]


@pytest.mark.parametrize("owned", [True, False, None])  # None: it can't be told
def test_on_wayland_the_words_are_pasted_whoever_holds_them(monkeypatch, owned) -> None:
    """A clipboard manager may take the clipboard over, with the same words in it."""

    fake = FakeWayland(["wayland:7:gnome-text-editor"]).install(monkeypatch)
    monkeypatch.setattr(wayland, "last_owned", lambda: owned)
    injector.TextInjector().inject("hello", not_into=_during_the_wait(lambda: None))
    assert fake.pressed == ["ctrl+v"]


@pytest.mark.parametrize("here", [False, True])  # the newer one is for the app in front
@pytest.mark.parametrize("system", ["x11", "wayland"])
def test_the_paste_waits_for_a_talk_key_pressed_during_the_wait(monkeypatch, system, here) -> None:
    """On Linux a held key joins the paste's, and xdotool lets go of it: the newer one's key."""

    down, at_the_paste, target = [False], [], "10"
    if system == "x11":
        _moving(monkeypatch, "10", 0)
        run = injector._run

        def noting(command, **how):
            if command[:2] == ["xdotool", "key"]:
                at_the_paste.append(down[0])
            return run(command, **how)

        monkeypatch.setattr(injector, "_run", noting)
    else:
        target = "wayland:7:gnome-text-editor"
        FakeWayland([target]).install(monkeypatch)
        monkeypatch.setattr(wayland, "press", lambda _combo: at_the_paste.append(down[0]))
    paster = injector.TextInjector(restore_delay_ms=0)
    begun = [False]

    def key_up() -> None:  # returns once it is, and by then that dictation has begun
        begun[0], down[0] = begun[0] or down[0], False

    def not_into(_target) -> bool:
        down[0] = not begun[0]
        return here and begun[0]

    paster.wait_for_keys = key_up
    with pytest.raises(NewerBeganThere) if here else contextlib.nullcontext():
        paster.inject("hello", target_window_id=target, not_into=not_into)
    assert at_the_paste == ([] if here else [False])


# ---- macOS that won't deliver the keys ---------------------------------------------------------


@pytest.mark.parametrize("strict", [False, True])
def test_without_the_permission_nothing_is_called_pasted(monkeypatch, strict) -> None:
    """Also "Choose Apps" (macOS 27.3), which permissions() counts as none (mac_keys)."""

    from talkies import macos

    mac = _mac(monkeypatch)
    paster = injector.TextInjector()
    start = paster.capture_place("42")
    monkeypatch.setattr(macos, "permissions", lambda: {"accessibility": False})
    monkeypatch.setattr(macos, "_permission_subject", lambda: "Talkies")
    mac.world.exposed = False  # nor can the field be read: that isn't what went wrong
    with pytest.raises(injector.AccessibilityRequired, match="The text is on the clipboard"):
        paster.inject("hello", target_window_id="42", only_in=start if strict else None)
    assert mac.sent == []


def test_nothing_is_pasted_into_a_locked_mac(monkeypatch) -> None:
    mac = _mac(monkeypatch)
    monkeypatch.setattr(injector, "_mac_screen_away", lambda: True)
    with pytest.raises(injector.InjectionError, match="The screen is locked"):
        injector.TextInjector().inject("hello", target_window_id="42")
    assert mac.sent == [] and [item.kinds for item in mac.board.items] == [RICH]


@pytest.mark.parametrize(
    ("session", "away"),
    [
        (None, False),
        ({"kCGSSessionOnConsoleKey": True}, False),
        ({"kCGSSessionOnConsoleKey": True, "CGSSessionScreenIsLocked": True}, True),
        ({"kCGSSessionOnConsoleKey": False}, True),
        # A terminal's secure keyboard entry, or a password field: a paste still arrives.
        ({"kCGSSessionOnConsoleKey": True, "kCGSSessionSecureInputPID": 9}, False),
    ],
)
def test_when_the_macs_screen_is_away(monkeypatch, session, away) -> None:
    import sys

    quartz = types.SimpleNamespace(CGSessionCopyCurrentDictionary=lambda: session)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    assert SCREEN_AWAY() is away
