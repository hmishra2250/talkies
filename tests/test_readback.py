"""Read aloud: what is read, a sentence at a time, and what stops it. No sound is made: the voice
is a list."""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from test_dashboard import KEY, _post
from test_edits import _edit_service
from test_edits import _say as dictate
from test_settings_ui import PAGE
from test_web_app import NODE, run_page

from talkies import daemon, mac_voice, readback, reader_card
from talkies.config import Config
from talkies.dashboard import start_dashboard
from talkies.overlay import _normalise_state, pill_content
from talkies.readback import sentences, speakable
from talkies.store import TranscriptStore


class FakeVoice:
    tells_words = True

    def __init__(self, heard) -> None:
        self.heard, self.said, self.did = heard, [], []

    def say(self, number, text, voice, speed) -> None:
        self.said.append((number, text, voice, speed))

    def pause(self) -> None:
        self.did.append("pause")

    def resume(self) -> bool:
        self.did.append("resume")
        return True

    def stop(self) -> None:
        self.did.append("stop")

    def close(self) -> None:
        self.did.append("close")

    def voices(self) -> list[dict[str, str]]:
        return [{"id": "a", "name": "Aman", "language": "en-IN"}]

    def word(self, start, length) -> None:
        self.heard("word", self.said[-1][0], start, length)

    def done(self) -> None:
        self.heard("done", self.said[-1][0], 0, 0)

    @property
    def texts(self) -> list[str]:
        return [text for _number, text, _voice, _speed in self.said]


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance, states = _edit_service(tmp_path, monkeypatch, on=False)
    instance.states = states
    voices = []

    def made(heard):
        voices.append(FakeVoice(heard))
        return voices[-1]

    monkeypatch.setattr(readback, "make_voice", made)
    monkeypatch.setattr(instance, "_on_a_call", lambda: False)
    instance.selection = None
    monkeypatch.setattr(instance, "selected_text", lambda: instance.selection)
    instance.voice = lambda: voices[-1]
    instance.voices_made = voices
    return instance


TWO = "The call is at four. Ask Priya about it."


def test_the_selection_is_read_a_sentence_at_a_time(talkies) -> None:
    talkies.selection = TWO
    assert talkies.handle({"command": "read_toggle"}) == {"ok": True, "sentences": 2}
    voice = talkies.voice()
    assert voice.texts == ["The call is at four."]
    state = talkies.states[-1]
    assert (state["kind"], state["message"], state["place"]) == (
        "reading",
        "The call is at four.",
        "1 of 2",
    )
    voice.word(4, 4)
    assert talkies.reader._now.word == (4, 4)
    voice.done()
    assert voice.texts[-1] == "Ask Priya about it."
    voice.done()
    assert not talkies.reader.going and talkies.states[-1] == {"status": "hidden"}


def test_with_nothing_selected_the_last_dictation(talkies) -> None:
    dictate(talkies, "Ask Priya about the invoice.")
    talkies.handle({"command": "read_toggle"})
    assert talkies.voice().texts == ["Ask Priya about the invoice."]


def test_nothing_at_all_says_so(talkies) -> None:
    done = talkies.handle({"command": "read_toggle"})
    assert done == {"ok": False, "error": "Nothing to read"}
    assert talkies.states[-1]["message"] == "Nothing to read" and not talkies.voices_made


def test_the_key_again_stops_it(talkies) -> None:
    talkies.selection = TWO
    talkies.handle({"command": "read_toggle"})
    assert talkies.handle({"command": "read_toggle"})["ok"]
    assert talkies.voice().did[-1] == "stop" and not talkies.reader.going
    talkies.voice().done()  # what is heard afterwards starts nothing
    assert len(talkies.voice().said) == 1


def test_dictating_stops_it_before_the_microphone_is_on(talkies, monkeypatch) -> None:
    talkies.selection = TWO
    talkies.handle({"command": "read_toggle"})
    order = []
    monkeypatch.setattr(talkies.voice(), "stop", lambda: order.append("silence"))
    begin = talkies.recorder.start

    def start(*args, **kwargs):
        order.append("microphone")
        return begin(*args, **kwargs)

    monkeypatch.setattr(talkies.recorder, "start", start)
    assert talkies.handle({"command": "start", "mode": "dictation"})["ok"]
    assert order == ["silence", "microphone"] and not talkies.reader.going
    # And none begins while it records.
    done = talkies.handle({"command": "read_toggle"})
    assert done == {"ok": False, "error": "Not while recording"}
    assert talkies.active is not None
    talkies.handle({"command": "cancel"})


def test_a_recording_that_begins_as_it_is_about_to_read_wins(talkies, monkeypatch) -> None:
    talkies.handle({"command": "read_voices"})

    def nobody_yet() -> str:
        talkies._starting = True  # right after it was looked at
        return ""

    monkeypatch.setattr(talkies.reader, "_refusal", nobody_yet)
    talkies.selection = TWO
    talkies.handle({"command": "read_toggle"})
    assert not talkies.voice().said and not talkies.reader.going
    talkies._starting = False


def test_never_during_a_call(talkies, monkeypatch) -> None:
    talkies.selection = TWO
    talkies.handle({"command": "read_toggle"})
    monkeypatch.setattr(talkies, "_on_a_call", lambda: True)
    talkies.voice().done()  # a call began during the first sentence
    assert len(talkies.voice().said) == 1 and not talkies.reader.going
    assert talkies.states[-1]["message"] == "Not during a call"
    assert talkies.handle({"command": "read_toggle"})["error"] == "Not during a call"


def test_pause_back_and_speed(talkies) -> None:
    talkies.selection = TWO + " Then send it."
    talkies.handle({"command": "read_toggle"})
    voice = talkies.voice()
    voice.done()
    assert talkies.handle({"command": "read_pause"})["ok"] and voice.did[-1] == "pause"
    assert talkies.states[-1]["paused"] is True
    talkies.handle({"command": "read_pause"})
    assert voice.did[-1] == "resume" and talkies.states[-1]["paused"] is False
    voice.word(4, 5)
    talkies.handle({"command": "read_speed"})  # from the word it is at, a step faster
    assert voice.said[-1][1:] == ("Priya about it.", "", 1.25)
    assert talkies.config.behavior.read_speed == 1.25
    voice.word(6, 5)
    assert talkies.reader._now.word == (10, 5)  # counted in the whole sentence
    talkies.handle({"command": "read_back"})
    assert voice.texts[-1] == "The call is at four."
    talkies.handle({"command": "read_back"})  # there is none before the first
    assert voice.texts[-1] == "The call is at four."


def test_an_item_of_history_a_part_of_it_and_a_sample(talkies) -> None:
    kept = dictate(talkies, "Ask Priya about the invoice.")["transcript_id"]
    talkies.handle({"command": "read_aloud", "transcript_id": kept})
    talkies.handle({"command": "read_aloud", "transcript_id": kept, "text": "the invoice"})
    talkies.handle({"command": "read_aloud", "sample": "a"})
    said = talkies.voice().said
    assert [text for _n, text, _v, _s in said] == [
        "Ask Priya about the invoice.",
        "the invoice",
        readback.SAMPLE,
    ]
    assert said[-1][2] == "a" and talkies.config.behavior.read_voice == ""
    assert not talkies.handle({"command": "read_aloud", "transcript_id": 9999})["ok"]


def test_a_computer_without_a_voice_says_so(talkies, monkeypatch) -> None:
    monkeypatch.setattr(readback, "make_voice", lambda _heard: None)
    talkies.selection = TWO
    assert talkies.handle({"command": "read_toggle"})["error"] == "No voice to read with"


def test_a_voice_that_fails_ends_it(talkies) -> None:
    talkies.selection = TWO
    talkies.handle({"command": "read_toggle"})
    talkies.voice().heard("failed", talkies.voice().said[-1][0], 0, 0)
    assert talkies.states[-1]["message"] == "Couldn’t read it aloud" and not talkies.reader.going


# ---- the key -------------------------------------------------------------------------------------


def test_the_key_is_among_the_shortcuts_unless_another_has_it(talkies) -> None:
    given = {}
    talkies.hotkeys = SimpleNamespace(
        set_shortcuts=lambda keys: (given.clear(), given.update(keys)), hold_key="fn"
    )
    talkies._apply_transform_keys()
    assert given == {readback.KEY_NAME: "Control+Super+r"}
    talkies.set_option("read_key", "Control+Super+y")
    assert given[readback.KEY_NAME] == "Control+Super+y"
    given.clear()
    talkies.set_option("read_key", "")
    assert given == {}
    talkies.config.behavior.read_key = "Control+Super+y"
    talkies.config.named_transforms = {"Shorter": "Make it shorter"}
    talkies.config.transform_keys = {"Shorter": "Control+Super+y"}
    talkies._apply_transform_keys()
    assert given == {"Shorter": "Control+Super+y"}  # one from before Talkies could read


def test_a_shortcut_in_use_is_refused(talkies) -> None:
    talkies.config.transform_keys = {"Shorter": "Control+Super+y"}
    with pytest.raises(ValueError, match="Shorter"):
        talkies.set_option("read_key", "Control+Super+y")


def test_the_key_reads_when_let_go_of(monkeypatch) -> None:
    asked, answered, made = [], threading.Event(), []

    class Listener:
        def __init__(self, callback, **_kwargs) -> None:
            made.append(callback)

    def handle(request):
        asked.append(request)
        answered.set()

    monkeypatch.setattr(daemon, "IS_MACOS", False)
    monkeypatch.setattr(daemon, "XInputHotkeyListener", Listener)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    instance = daemon.Daemon.__new__(daemon.Daemon)
    # ``begin`` would start a recording: there is none to call.
    instance.service = SimpleNamespace(config=Config(), handle=handle)
    instance._create_hotkey_listener()
    [callback] = made
    callback(f"transform_start:{readback.KEY_NAME}")
    callback(f"transform_cancel:{readback.KEY_NAME}")
    assert asked == []
    for action, command in (
        (f"transform_tap:{readback.KEY_NAME}", "read_toggle"),
        (f"transform_stop:{readback.KEY_NAME}", "read_toggle"),
        ("read_stop", "read_stop"),
    ):
        answered.clear()
        callback(action)
        assert answered.wait(5)
        assert asked[-1] == {"command": command, "source": "hotkey"}


# ---- the window ----------------------------------------------------------------------------------


def test_the_window_asks_for_an_item_and_its_buttons(tmp_path) -> None:
    asked = []

    def handle(request):
        asked.append(request)
        if request["command"] == "read_voices":
            return {"ok": True, "voices": [{"id": "a"}]}
        if request["command"] == "read_pause":
            return {"ok": False, "error": "Nothing is being read"}
        return {"ok": True}

    store = TranscriptStore(tmp_path / "history.sqlite3")
    service = SimpleNamespace(store=store, handle=handle)
    window = start_dashboard(service, port=0, token=KEY["X-Talkies-Token"])
    try:

        def send(path, body):
            with urlopen(_post(f"{window.url}{path}", body), timeout=5) as answer:
                return json.load(answer)

        assert send("api/read", {"transcript_id": 7, "text": "a part", "command": "stop"})["ok"]
        assert send("api/read/voices", {})["voices"] == [{"id": "a"}]
        with pytest.raises(HTTPError) as refused:
            send("api/read/pause", {})
        assert json.load(refused.value)["error"] == "Nothing is being read"
    finally:
        window.shutdown()
    assert asked[0] == {
        "command": "read_aloud",
        "source": "window",
        "transcript_id": 7,
        "text": "a part",
    }


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_settings_offers_the_key_the_voices_and_the_speeds(tmp_path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
Object.assign(settings.options, { read_key: "Control+Super+r", read_voice: "l", read_speed: 1 });
H.routes["/api/read/voices"] = () => ({ ok: true, voices: [
  { id: "a", name: "Aman", language: "en-IN", quality: "premium" },
  { id: "l", name: "Lekha", language: "hi-IN", quality: "" } ] });
await loadSettings();
go("settings");
await H.advance(0);
const group = () => page().split("<h2>Read aloud</h2>")[1].split("<h2>")[0];
const first = { voice: chosen("read_voice"), speed: chosen("read_speed"),
  aman: select("read_voice").includes(">Aman (Premium)<"),
  off: group().includes('data-read="no-key"') };
change("read_speed", "1.5", true);
change("read_voice", "a", false);
await H.advance(0);
await setValue("read_key", "");
return { first, sent: H.sent("/api/options").map((r) => r.body),
  after: group().includes("Choose a key…") && !group().includes('data-read="no-key"'),
  voices: H.sent("/api/read/voices").length };
""",
    )
    assert result == {
        "first": {"voice": "l", "speed": "1", "aman": True, "off": True},
        "sent": [
            {"key": "read_speed", "value": 1.5},
            {"key": "read_voice", "value": "a"},
            {"key": "read_key", "value": ""},
        ],
        "after": True,
        "voices": 1,
    }


# ---- the text ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "read"),
    [
        ("One. Two! Three?", ["One.", "Two!", "Three?"]),
        (
            "Ask Dr. Rao at 4.30 p.m. today. Then go.",
            ["Ask Dr. Rao at 4.30 p.m. today.", "Then go."],
        ),
        ("Version 0.2.1 is out", ["Version 0.2.1 is out"]),
        ("J. K. Rowling wrote it. She did.", ["J. K. Rowling wrote it.", "She did."]),
        ("कल मीटिंग है। समय चार बजे।", ["कल मीटिंग है।", "समय चार बजे।"]),
        ("# Plan\n\n- [ ] Call Priya\n- Send it", ["Plan", "Call Priya", "Send it"]),
        ("See [the notes](https://a.example/x) **now**.", ["See the notes now."]),
        ("It is at https://www.example.com/a/b?c=1.", ["It is at example.com"]),
        ("Run this:\n```\nrm -r x\n```\nThen wait.", ["Run this:", "Some code.", "Then wait."]),
        ("He said “go.” Then left.", ["He said “go.”", "Then left."]),
        ("...\n---\n", []),
        ("snake_case_name stays", ["snake_case_name stays"]),
    ],
)
def test_sentences(text, read) -> None:
    assert sentences(speakable(text)) == read


def test_a_long_sentence_is_read_in_parts() -> None:
    long = ", ".join(["and then we looked at the other one"] * 30) + "."
    parts = sentences(long)
    assert len(parts) > 2 and all(len(part) <= readback.LONG_SENTENCE for part in parts)
    assert " ".join(parts) == long


# ---- the voices ----------------------------------------------------------------------------------


def test_each_voice_is_offered_once_in_its_best_quality() -> None:
    voices = [
        {"id": "com.apple.voice.Aman", "name": "Aman (English (India))", "language": "en-IN"},
        {
            "id": "com.apple.voice.Aman.premium",
            "name": "Aman (English (India))",
            "language": "en-IN",
        },
        {"id": "com.apple.speech.synthesis.voice.Bells", "name": "Bells", "language": "en-US"},
        {"id": "com.apple.eloquence.en-US.Flo", "name": "Flo", "language": "en-US"},
    ]
    assert mac_voice.offered(voices) == [
        {
            "id": "com.apple.voice.Aman.premium",
            "name": "Aman",
            "language": "en-IN",
            "quality": "premium",
        }
    ]


def test_hindi_letters_are_read_by_a_hindi_voice() -> None:
    def voices() -> list[dict[str, str]]:
        return [{"id": "s", "language": "en-US"}, {"id": "l", "language": "hi-IN"}]

    assert mac_voice.voice_for("कल मीटिंग है", "s", voices) == "l"
    assert mac_voice.voice_for("Kal meeting hai", "s", voices) == "s"
    assert mac_voice.voice_for("Kal meeting hai", "gone", voices) == ""  # since removed


def test_words_are_counted_in_characters() -> None:
    at = mac_voice.code_points("👋 Hello Priya")
    assert at(3, 5) == (2, 5)
    assert mac_voice.code_points("Hello")(0, 5) == (0, 5)


def _breaks_down(asked, _told) -> None:
    """Instead of mac_voice.run_voice: gone as soon as it is asked for something."""

    asked.get(timeout=20)


def test_a_voice_that_breaks_down_is_said_to_have_failed(monkeypatch) -> None:
    monkeypatch.setattr(mac_voice, "run_voice", _breaks_down)
    heard: queue.Queue = queue.Queue()
    voice = mac_voice.MacVoice(lambda *what: heard.put(what))
    voice.say(7, "Hello", "", 1.0)
    assert heard.get(timeout=30) == ("failed", 7, 0, 0)


def test_linux_speaks_through_speech_dispatcher() -> None:
    ran, heard, ended = [], [], threading.Event()

    class Process:
        def __init__(self, command) -> None:
            ran.append(command)

        def wait(self) -> int:
            ended.wait(2)
            return 0

        def poll(self):
            return None

        def terminate(self) -> None:
            ended.set()

    voice = readback.SpeechDispatcher(lambda *what: heard.append(what), Process)
    voice.say(1, "-x Hello", "", 1.5)
    assert ran == [["spd-say", "--wait", "--rate", "30", "--", "-x Hello"]]
    voice.stop()
    assert ran[-1] == ["spd-say", "--cancel"]
    time.sleep(0.05)
    assert heard == []  # stopped is not done
    ended.set()
    voice.say(2, "Hello", "english", 1.0)
    for _ in range(100):
        if heard:
            break
        time.sleep(0.01)
    assert heard == [("done", 2, 0, 0)] and "english" in ran[-1]
    assert voice.resume() is False  # the sentence is said again


# ---- the player ----------------------------------------------------------------------------------


def _measure(text: str) -> float:
    return len(text) * 7.0


def test_the_word_being_read_is_found_on_its_line() -> None:
    sentence = "Ask Priya about the invoice, and then send it to Rohan before four on Wednesday."
    lines = reader_card.wrapped(sentence, 200, _measure)
    assert " ".join(line.text for line in lines) == sentence
    assert all(sentence[line.start :].startswith(line.text) for line in lines)
    at = sentence.index("Rohan")
    on = [(line, reader_card.lit(line, (at, 5))) for line in lines]
    assert [line.text[s : s + n] for line, (s, n) in on if n] == ["Rohan"]
    comma = sentence.index(", and")  # some voices give the comma with the word after it
    [(line, (start, length))] = [
        (line, reader_card.lit(line, (comma, 5)))
        for line in lines
        if reader_card.lit(line, (comma, 5))[1]
    ]
    assert line.text[start : start + length] == "and"


def test_a_long_sentence_moves_on_with_the_word() -> None:
    lines = [reader_card.Line(str(n), n * 10) for n in range(8)]
    assert [line.text for line in reader_card.in_view(lines, 0)] == ["0", "1", "2"]
    assert [line.text for line in reader_card.in_view(lines, 41)] == ["3", "4", "5"]
    assert [line.text for line in reader_card.in_view(lines, 75)] == ["5", "6", "7"]


def test_a_one_line_pill_has_pause_and_stop() -> None:
    state = _normalise_state(
        {"kind": "reading", "message": "Ask Priya.", "paused": False, "speed": 1.0, "word": [4, 5]}
    )
    content = pill_content(state)
    assert content.text == "Ask Priya." and content.auto_hide_ms == 0
    assert (content.action, content.control_text) == ("read_pause", "Pause")
    assert (content.second, content.second_text) == ("read_stop", "Stop")
    assert pill_content({**state, "paused": True}).control_text == "Go on"
    assert reader_card.word_update({"kind": "read_word", "start": 4, "length": 5}) == (4, 5)
    assert reader_card.word_update(state) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's player")
@pytest.mark.parametrize("look", ["light", "dark"])
def test_the_macs_player_follows_the_word_and_its_buttons_act(look: str) -> None:
    from talkies.macos_reader import ReaderCard

    actions: queue.Queue = queue.Queue()
    card = ReaderCard(actions, appearance=look, reduce_transparency=True)
    long = "and then we looked at the other one, " * 8
    state = _normalise_state(
        {
            "kind": "reading",
            "message": long.strip(),
            "place": "2 of 9",
            "speed": 1.25,
            "word": [0, 3],
            "follows": True,
        }
    )
    _width, height = card.render(state)
    assert card.layout.lines[0].start == 0 and not card.visible
    last = long.rindex("one")
    card.follow((last, 3))
    line = card.layout.lines[-1]
    assert reader_card.lit(line, (last, 3))[1] == 3
    assert card.controls["read_speed"]["label"].stringValue() == "1.25×"
    # The next sentence is short: the card doesn't jump about.
    assert card.render({**state, "message": "Then go.", "word": [0, 4]})[1] == height
    for control in card.controls.values():
        control["target"].act_(None)
    assert [actions.get_nowait() for _ in card.controls] == list(reader_card.ACTIONS)
    assert not card.panel.canBecomeKeyWindow()
