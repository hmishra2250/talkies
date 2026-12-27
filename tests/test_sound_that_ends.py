"""The sound of a recording ends before the user ends it. The microphone goes (a headset that
drops): what was heard is pasted as ever, and the pill says that words may be missing. Or the disk
is full: the pill says so, and how much of the sound there is."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import threading
import time
import wave

import numpy as np
import pytest
from test_linux_pill import layout
from test_service import _command_model, service

from talkies import audio, capture, store, wavparts
from talkies.config import Config, data_dir
from talkies.daemon import TalkiesService
from talkies.injector import (
    FOCUS_CHANGED,
    PASTE_UNCERTAIN,
    AccessibilityRequired,
    FocusChanged,
    InjectionError,
    NotWhereStarted,
)
from talkies.mcp import answer_text
from talkies.questions import ANSWERING, Question

LOW = "low"  # never shown on a Mac


class Voice:
    """Speaks in real time, until its microphone is ``gone``. ``quiet``: from when on nothing is
    said; ``muted``: digital silence. Or until it is ``stuck``, and delivers nothing more, or
    ``dead``, and delivers zeros. ``gated``: it makes zeros of every pause in speech."""

    def __init__(
        self, *, gone=None, quiet=None, muted=False, stuck=None, dead=None, gated=False
    ) -> None:
        self.began = time.monotonic()
        self.gone, self.quiet, self.muted = gone or threading.Event(), quiet, muted
        self.stuck, self.dead = stuck or threading.Event(), dead or threading.Event()
        self.gated = gated
        self.sent = 0

    def read(self) -> bytes | None:
        now = time.monotonic() - self.began
        if self.gone.is_set():
            return None
        count = int(now * 16000) - self.sent
        if count < 320 or self.stuck.is_set():
            return b""
        at = np.arange(self.sent, self.sent + count) / 16000
        self.sent += count
        loud = 0.3 if self.quiet is None or now < self.quiet else 0.002
        if self.muted or self.dead.is_set():
            loud = 0.0
        elif self.gated:  # a breath of 0.2 s in every 0.6 s
            loud = np.where(at % 0.6 < 0.4, loud, 0.0)
        return (32767 * loud * np.sin(2 * np.pi * 180 * at)).astype("<i2").tobytes()

    def flush(self) -> bytes:
        return self.read() or b""

    def close(self) -> None: ...


class Opening(Voice):
    """A headset that is still being switched on."""

    def read(self) -> bytes:
        return b""


class Recorder(capture.PyAVRecorder):
    voice: dict = {}

    def _microphone(self, rate, channels):
        voice = dict(self.voice)
        return lambda: voice.pop("kind", Voice)(**voice)

    def _speaker_side(self, include):
        return ("the call", None) if include else (None, None)


class Model:
    loaded, backend = True, "fake"
    said = "one two three"

    def transcribe(self, path):
        with wave.open(str(path)) as sound:
            assert sound.getnframes()
        return self.said, {"model": "fake"}


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(Recorder, "voice", {})
    monkeypatch.setattr(capture, "DeviceSource", lambda *_a, **_k: Voice())  # the call
    instance.recorder = Recorder(instance.config.audio)
    instance.transcriber = Model()
    instance.pills, instance.notices = [], []
    monkeypatch.setattr("talkies.daemon.publish", instance.pills.append)
    monkeypatch.setattr(
        "talkies.daemon.notify",
        lambda title, text="", urgency="normal", **_how: (
            instance.notices.append((title, text)) if urgency != LOW else None
        ),
    )
    monkeypatch.setattr("talkies.hearing.input_devices", lambda *_a, **_k: [])
    monkeypatch.setattr("talkies.finishing.heard.nothing_said", lambda *_a, **_k: False)
    return instance


def record(
    talkies, mode="dictation", *, gone=0.0, seconds=0.5, how="stop", then=None, room=True, **voice
):
    """Something is said for ``seconds``; then the microphone goes, ``gone`` seconds before the
    end, or ``then`` happens. Talkies looks at the recording now and then, as ever."""

    Recorder.voice = {"gone": threading.Event(), **voice}
    assert talkies.handle({"command": "start", "mode": mode})["ok"]

    path, rate = talkies.active.path, 64000 if mode == "meeting" else 32000

    def wait(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.05)
            talkies.check_recording()

    if room:  # a busy computer may take its time
        assert eventually(lambda: path.stat().st_size > rate * seconds)
        wait(0.05)
    else:
        wait(seconds)
    if then is not None:
        then()
        wait(0.3)
    if gone:
        Recorder.voice["gone"].set()
        wait(gone)
    return talkies.handle({"command": how})


def eventually(true, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while not (done := true()) and time.monotonic() < end:
        time.sleep(0.02)
    return done


def said(talkies) -> tuple[str, str]:
    pill = talkies.pills[-1]
    return pill["message"], pill.get("detail", "")


def kept(talkies, done) -> dict:
    return json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])


# ---- the microphone goes -------------------------------------------------------------------------


def test_a_dictation_whose_microphone_went_is_pasted_and_says_so(talkies) -> None:
    done = record(talkies, gone=1.3)
    assert done["status"] == "pasted" and talkies.injector.value == "one two three"
    assert said(talkies) == ("3 words", "Words may be missing")
    assert talkies.pills[-1]["kind"] == "done" and talkies.pills[-1]["action"] == "undo_paste"
    assert kept(talkies, done)["audio_missing"]["missing_seconds"] > 0.5
    # And while it records, once: not that the microphone is silent.
    assert "Mic stopped" in [pill["message"] for pill in talkies.pills]
    assert talkies.notices == [
        (
            "Your microphone stopped",
            "Talkies has what you said until then. Say the rest again.",
        )
    ]


def test_a_note_whose_microphone_went_is_saved_and_says_so(talkies) -> None:
    done = record(talkies, "note", gone=1.3)
    assert done["status"] == "saved" and done["text"]
    assert said(talkies) == ("Words may be missing", "Note saved")


def test_a_command_whose_microphone_went_is_done_and_says_so(talkies, monkeypatch) -> None:
    _command_model(monkeypatch, "An answer.")
    done = record(talkies, "command", gone=1.3)
    assert done["ok"] and talkies.injector.value == "An answer."
    assert said(talkies) == ("Words may be missing", "Typed")


def test_a_meeting_goes_on_with_the_call_and_ends_as_ever(talkies) -> None:
    done = record(talkies, "meeting", gone=1.3)
    assert said(talkies)[0] == "Meeting saved" and "audio_missing" not in kept(talkies, done)
    ((title, text),) = talkies.notices
    assert title == "Your microphone stopped" and text.endswith("; the call kept recording.")


def test_nothing_is_sent_or_edited_when_the_end_wasnt_heard(talkies) -> None:
    record(talkies)
    talkies.transcriber.said = "running late press enter"
    record(talkies, gone=1.3)
    assert said(talkies) == ("2 words", "Not sent: press Return")
    assert talkies.injector.submitted == 0
    talkies.transcriber.said = "press enter"
    record(talkies, gone=1.3)
    assert said(talkies)[0] == "Return not pressed" and talkies.injector.returns == 0


@pytest.mark.parametrize("mode", ["dictation", "note"])
@pytest.mark.parametrize(
    "recorded",
    [
        {"gone": 0.05},  # let go just after the last word, as the headset went
        {"seconds": 1.4, "quiet": 0.4},  # a pause in speech
        {"seconds": 3.0, "muted": True},
        {},
        {"gone": 1.3, "how": "cancel"},
    ],
)
def test_no_words_are_said_to_be_missing_when_none_are(talkies, mode, recorded) -> None:
    done = record(talkies, mode, **recorded)
    assert not [pill for pill in talkies.pills if "missing" in str(pill)]
    assert not [notice for notice in talkies.notices if "missing" in str(notice)]
    if "how" not in recorded:
        assert done["ok"] and "audio_missing" not in kept(talkies, done)


def test_the_end_of_a_long_recording_is_missed_too() -> None:
    from talkies import shortfall

    ended = [{"input": "microphone"}]
    assert shortfall.missing(3600.0, 3590.0, endings=ended, stopped=True)
    assert shortfall.missing(3600.0, 3599.7, endings=ended, stopped=True) is None


def test_an_agent_is_told_that_the_end_of_its_answer_wasnt_heard(talkies) -> None:
    question = Question(1, "Deploy now?", "Claude Code", "shop", "a", 0.0, state=ANSWERING)
    talkies.questions._current = question
    talkies.config.behavior.mcp_ask_by_voice = True

    def gone() -> None:
        talkies.active.question = question

    done = record(talkies, gone=1.3, then=gone)
    assert done["ok"] and question.as_dict()["answer"] == "one two three"
    assert question.as_dict()["words_missing"] is True
    assert said(talkies) == ("Answered Claude Code", "Words may be missing")
    assert "may be missing" in answer_text(question.as_dict())
    whole = {**question.as_dict(), "words_missing": False}
    assert "missing" not in answer_text(whole) and "one two three" in answer_text(whole)


def test_a_dictation_held_and_pasted_later_says_so_then(talkies, monkeypatch) -> None:
    inject = talkies.injector.inject

    def moved(*_a, **_k):
        raise NotWhereStarted("moved")

    monkeypatch.setattr(talkies.injector, "inject", moved)
    assert record(talkies, gone=1.3)["status"] == "held"
    monkeypatch.setattr(talkies.injector, "inject", inject)
    assert talkies.paste_held()["ok"] and talkies.injector.value == "one two three"
    assert said(talkies) == ("3 words", "Words may be missing")


# ---- the microphone stays, and its sound doesn't -------------------------------------------------


def fails(how: str, seconds: float = 1.4):
    """Its microphone gets ``stuck`` or goes ``dead``, and ``seconds`` of words go by."""

    event = threading.Event()

    def then() -> None:
        event.set()
        time.sleep(seconds)

    return {how: event, "then": then}


@pytest.mark.parametrize("how", ["stuck", "dead"])
def test_a_microphone_that_fails_and_stays_open_is_one_that_stopped(talkies, how) -> None:
    done = record(talkies, **fails(how))
    assert done["status"] == "pasted" and talkies.injector.value == "one two three"
    assert said(talkies) == ("3 words", "Words may be missing")
    missing = kept(talkies, done)["audio_missing"]
    assert missing["missing_seconds"] >= 1.2
    assert missing["recorded_seconds"] > missing["missing_seconds"]

    done = record(talkies, "note", **fails(how))
    assert done["status"] == "saved" and said(talkies) == ("Words may be missing", "Note saved")

    talkies.transcriber.said = "running late press enter"
    record(talkies, **fails(how))
    assert said(talkies) == ("2 words", "Not sent: press Return")
    assert talkies.injector.submitted == 0


@pytest.mark.parametrize("how", ["stuck", "dead"])
def test_a_command_is_done_and_says_so_too(talkies, monkeypatch, how) -> None:
    _command_model(monkeypatch, "An answer.")
    assert record(talkies, "command", **fails(how))["ok"]
    assert said(talkies) == ("Words may be missing", "Typed")


@pytest.mark.parametrize("how", ["stuck", "dead"])
def test_the_pill_says_so_while_it_records(talkies, how) -> None:
    begun = []

    def then() -> None:
        # Minutes of speech before it, which must not hide the seconds without any.
        begun.append(talkies.active.started_at.timestamp())
        talkies.check_recording()
        assert talkies.active.warning is None
        Recorder.voice[how].set()
        assert eventually(lambda: talkies.check_recording() or talkies.active.warning, 20)
        assert talkies.active.warning == "Microphone is silent"

    record(talkies, "note", seconds=5.0, then=then, **{how: threading.Event()})
    assert ("Microphone is silent", "") in [
        (pill["message"], pill.get("detail", "")) for pill in talkies.pills
    ]
    assert [title for title, _text in talkies.notices] == ["The microphone is silent"]


def test_the_call_is_written_on_when_the_microphone_is_stuck(talkies, monkeypatch) -> None:
    monkeypatch.setattr(capture, "STUCK_SECONDS", 0.5)

    def then() -> None:
        Recorder.voice["stuck"].set()
        path = talkies.active.path
        size = path.stat().st_size + 64000 * 2
        assert eventually(lambda: path.stat().st_size > size)  # now, not at the stop

    done = record(talkies, "meeting", then=then, stuck=threading.Event())
    assert done["ok"] and said(talkies)[0] == "Meeting saved"


def test_a_side_that_was_stuck_comes_back_in_its_place(tmp_path) -> None:
    second = 16000

    def sound(level: int, seconds: float) -> bytes:
        return np.full(round(seconds * second), level, "<i2").tobytes()

    path = tmp_path / "a.wav"
    writer = capture.WavWriter(path, sample_rate=second, channels=2)
    mixer = capture.Mixer(writer, 2)
    mixer.push(0, sound(1, 1.0))
    for _ in range(30):
        mixer.push(1, sound(2, 1.0))
    assert writer.data_bytes == 30 * second * 4  # nothing waits for the microphone any more
    for _ in range(5):
        mixer.push(0, sound(1, 1.0))
        mixer.push(1, sound(2, 1.0))
    mixer.finish()
    writer.close()
    with wave.open(str(path)) as file:
        both = np.frombuffer(file.readframes(file.getnframes()), "<i2").reshape(-1, 2)
    assert (both[:, 1] == 2).all() and len(both) == 35 * second
    assert (both[:second, 0] == 1).all() and (both[30 * second :, 0] == 1).all()
    assert not both[second : 30 * second, 0].any()


def test_a_microphone_that_makes_zeros_of_silence_is_well(talkies) -> None:
    """One with noise suppression: its user has only stopped speaking."""

    done = record(talkies, seconds=1.5, gated=True, **fails("dead", 1.5))
    assert done["ok"] and "audio_missing" not in kept(talkies, done)
    assert said(talkies)[0] == "3 words" and "missing" not in str(talkies.pills)

    # "Yes" has no pause to know it by, but Talkies has heard this microphone before.
    done = record(talkies, seconds=0.2, gated=True, **fails("dead", 1.5))
    assert done["ok"] and "audio_missing" not in kept(talkies, done)
    assert "missing" not in str(talkies.pills)
    talkies.config.audio.microphone = "Another one"
    record(talkies, seconds=0.2, **fails("dead", 1.5))
    assert said(talkies) == ("3 words", "Words may be missing")


@pytest.mark.parametrize(
    ("sound", "since", "missing"),
    [
        ([(1, 2.0), (0, 0.8)], 0.0, 0.0),  # muted, as the last word was over
        ([(1, 2.0), (0, 1.5)], 0.0, 1.5),
        ([(1, 2.0), (0, 25.0)], 0.0, 25.0),
        ([(0, 5.0)], 0.0, 0.0),  # it never opened
        ([(0, 2.0), (1, 2.0), (0, 1.5)], 0.0, 1.5),  # it took its time to
        ([(1, 1.0), (0, 0.3), (1, 1.0), (0, 1.5)], 0.0, 0.0),  # noise suppressed
        ([(1, 1.0), (0, 1.0)], 2.0, 0.0),  # stopped while paused: the second is the pause's
        ([(1, 1.0), (0, 1.0), (1, 1.0), (0, 1.5)], 2.0, 1.5),
        ([(1, 1.0), (0, 1.0), (0, 3.0)], 2.0, 3.0),  # it didn't open after the pause
    ],
)
def test_which_zeros_are_missing_sound(tmp_path, sound, since, missing) -> None:
    from talkies.shortfall import zeros_at_end

    path = tmp_path / "a.wav"
    pcm = b"".join(np.full(round(s * 16000), loud, "<i2").tobytes() for loud, s in sound)
    path.write_bytes(capture.wav_header(16000, 1) + pcm)
    zeros, between = zeros_at_end(path, since)
    assert (0.0 if between else zeros) == pytest.approx(missing, abs=0.01)


@pytest.mark.parametrize("how", ["stuck", "dead"])
def test_a_microphone_that_failed_before_a_pause_is_told_of(talkies, how) -> None:
    fault = fails(how)

    def then() -> None:
        fault["then"]()
        assert talkies.handle({"command": "pause"})["ok"]
        Recorder.voice = {}  # another one, say
        assert talkies.handle({"command": "resume"})["ok"]
        size = talkies.active.path.stat().st_size
        assert eventually(lambda: talkies.active.path.stat().st_size > size + 32000)

    done = record(talkies, "note", **{**fault, "then": then})
    assert said(talkies) == ("Words may be missing", "Note saved")
    assert kept(talkies, done)["audio_missing"]["missing_seconds"] >= 0.8


def test_a_microphone_that_doesnt_open_again_after_a_pause_is_told_of(talkies) -> None:
    def then() -> None:
        assert talkies.handle({"command": "pause"})["ok"]
        Recorder.voice = {"kind": Opening}
        assert talkies.handle({"command": "resume"})["ok"]
        time.sleep(1.5)  # and the user speaks

    done = record(talkies, "note", then=then)
    assert said(talkies) == ("Words may be missing", "Note saved")
    assert kept(talkies, done)["audio_missing"]["missing_seconds"] >= 1.4


def test_a_note_stopped_while_it_is_paused_lacks_nothing(talkies) -> None:
    def pause() -> None:
        assert talkies.handle({"command": "pause"})["ok"]
        time.sleep(1.5)

    done = record(talkies, "note", then=pause)  # the pause leaves a second of zeros in the file
    assert said(talkies)[0] == "Note saved" and "audio_missing" not in kept(talkies, done)


# ---- it never began ------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["stop", "cancel"])
@pytest.mark.parametrize("mode", ["dictation", "note", "command"])
def test_a_key_tapped_before_the_microphone_opened_ends_quietly(talkies, mode, how) -> None:
    Recorder.voice = {"kind": Opening}
    assert talkies.handle({"command": "start", "mode": mode})["ok"]
    path = talkies.active.path
    assert not talkies.handle({"command": how})["ok"]
    assert said(talkies) == ("The microphone hadn’t opened yet", "")
    assert talkies.pills[-1]["kind"] == "quiet" and talkies.notices == []
    assert not path.exists() and talkies.active is None


def test_a_command_whose_microphone_fails_says_why(talkies) -> None:
    class Broken(Opening):
        def read(self):
            raise audio.AudioError("the device went away")

    Recorder.voice = {"kind": Broken}
    talkies.handle({"command": "start", "mode": "command"})
    assert eventually(lambda: talkies.recorder.endings)
    talkies.handle({"command": "stop"})
    assert said(talkies)[0] == "The microphone hadn’t opened yet"
    assert talkies.notices[-1] == ("Something went wrong", "the device went away")


# ---- a command's result that can't be pasted -----------------------------------------------------


@pytest.mark.parametrize(
    ("refusal", "pill", "unsaved"),
    [
        (
            FocusChanged(FOCUS_CHANGED),
            ("Couldn’t paste", "It’s on the clipboard"),
            "Not pasted: another app came to the front",
        ),
        (
            InjectionError("The paste failed"),
            ("Couldn’t paste", "Saved in history"),
            "Not pasted: The paste failed",
        ),
        (
            FocusChanged(PASTE_UNCERTAIN),
            ("Check it was pasted", "You moved just then"),
            "Check it was pasted: you moved just then",
        ),
        (
            AccessibilityRequired("Pasting needs Accessibility permission"),
            ("Allow Accessibility", "Text is on the clipboard"),
            "Not pasted: that needs the Accessibility permission",
        ),
    ],
)
def test_a_command_whose_paste_is_refused_says_where_the_result_is(
    talkies, full, monkeypatch, refusal, pill, unsaved
) -> None:
    _command_model(monkeypatch, "An answer.")
    copied = []

    def refuse(text, *, paste=True, **_where):
        if paste:
            raise refusal
        copied.append(text)

    monkeypatch.setattr(talkies.injector, "inject", refuse)
    done = record(talkies, "command")
    assert not done["ok"] and said(talkies) == pill
    assert talkies.store.get(done["transcript_id"])["text"] == "An answer."
    assert len(talkies.notices) == 1

    done = record(talkies, "command", then=lambda: full("History"))
    assert not done["ok"] and done["status"] == "failed"
    title, text = talkies.notices[-1]
    assert title == "Not in History" and len(talkies.notices) == 2
    assert text == f"{unsaved}. The disk is full. The result is on the clipboard"
    assert done["error"] == f"{title}. {text}" and "istory" not in said(talkies)[1]
    assert talkies.pills[-1]["kind"] == "error"
    there = isinstance(refusal, AccessibilityRequired) or "on the clipboard" in str(refusal)
    assert copied == ([] if there else ["An answer."])


# ---- the disk is full ----------------------------------------------------------------------------

FULL = sqlite3.OperationalError("database or disk is full")
NO_ROOM = "Nothing more is recorded. Talkies has what was said until then."


@pytest.fixture
def full(talkies, monkeypatch):
    """Fills the disk, as far as a recording or History can tell."""

    def no_room(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    def refuse(**_row):
        raise FULL

    def fill(*what: str) -> None:
        if "sound" in what:
            monkeypatch.setattr(capture.WavWriter, "write", no_room)
        if "History" in what:
            monkeypatch.setattr(talkies.store, "save", refuse)

    return fill


def pills_after(talkies, message: str) -> list[tuple[str, str]]:
    at = [pill["message"] for pill in talkies.pills].index(message)
    return [(pill["message"], pill.get("detail", "")) for pill in talkies.pills[at:]]


def fills(full, *what: str, seconds: float = 0.8):
    """The disk fills up, and ``seconds`` of words go by."""

    def then() -> None:
        full(*what)
        time.sleep(seconds)

    return then


def test_what_was_dictated_before_the_disk_was_full_is_pasted(talkies, full) -> None:
    talkies.transcriber.said = "running late press enter"
    done = record(talkies, seconds=1.0, then=fills(full, "sound"))
    assert done["status"] == "pasted" and talkies.injector.value == "running late"
    assert said(talkies) == ("2 words", "Not sent: press Return")
    assert talkies.injector.submitted == 0
    (row,) = talkies.store.search()
    assert row["status"] == "pasted" and row["duration_seconds"] >= 0.5
    assert kept(talkies, done)["audio_missing"]["missing_seconds"] >= 0.7
    assert talkies.notices == [("The disk is full", NO_ROOM)]


def test_the_full_disk_is_named_though_the_key_was_let_go_at_once(talkies, full) -> None:
    looks, talkies.check_recording = talkies.check_recording, lambda *_a: None
    done = record(talkies, seconds=1.0, then=fills(full, "sound"))
    assert done["status"] == "pasted" and said(talkies) == ("3 words", "Words may be missing")
    assert talkies.notices == [("The disk is full", NO_ROOM)]
    talkies.check_recording = looks


def test_a_dictation_pasted_from_a_full_disk_that_history_has_no_room_for(talkies, full) -> None:
    done = record(talkies, seconds=1.0, then=fills(full, "sound", "History"))
    assert done["ok"] and talkies.injector.value == "one two three"
    assert said(talkies) == ("Pasted, but not in History", "Words may be missing")
    title, text = talkies.notices[-1]
    assert title == "Pasted, but not in History"
    assert text == "The disk is full. Words may be missing. The sound is kept"
    (row,) = TalkiesService(Config()).store.search()
    assert row["mode"] == "dictation" and row["duration_seconds"] > 0.3


@pytest.mark.parametrize("fault", ["no words", "the model"])
def test_a_beginning_without_words_is_kept_and_the_disk_named(talkies, full, fault) -> None:
    def broken(_path):
        raise RuntimeError("The model stopped")

    if fault == "the model":
        talkies.transcriber.transcribe = broken
    talkies.transcriber.said = ""
    done = record(talkies, seconds=1.0, then=fills(full, "sound"))
    assert not done["ok"] and talkies.injector.value == ""
    message, detail = said(talkies)
    assert message == "Disk full" and detail.startswith("First ") and detail.endswith(" s kept")
    title, text = talkies.notices[-1]
    assert title == "The disk is full" and "Talkies kept the sound of the first" in text
    assert text.endswith("Make room on the disk, then transcribe it in History.")
    assert "icrophone" not in text
    (row,) = talkies.store.search()
    assert row["status"] == "failed"


def test_a_dictation_cancelled_on_a_full_disk_is_only_kept(talkies, full) -> None:
    done = record(talkies, seconds=1.0, then=fills(full, "sound"), how="cancel")
    assert done["status"] == "cancelled" and talkies.injector.value == ""
    assert said(talkies) == ("Cancelled", "")  # with Undo: what was kept can be brought back


@pytest.mark.parametrize("mode", ["note", "meeting"])
def test_a_disk_that_fills_up_is_named_and_what_is_kept_is_said(talkies, full, mode) -> None:
    done = record(talkies, mode, seconds=1.0, then=lambda: full("sound"))
    assert not done["ok"] and "of the first" in done["error"]
    (row,) = talkies.store.search()
    assert row["status"] == "failed" and row["duration_seconds"] >= 0.5
    kept = "First 1 s kept" if row["duration_seconds"] < 1.5 else "First 2 s kept"
    assert pills_after(talkies, "Disk full")[-1] == ("Disk full", kept)
    assert "silent" not in str(talkies.pills) + str(talkies.notices)
    first, last = talkies.notices
    assert first == ("The disk is full", NO_ROOM)
    assert last[0] == "The disk is full" and "transcribe it in History" in last[1]


@pytest.mark.parametrize("mode", ["note", "meeting"])
def test_with_no_room_in_history_either_the_sound_comes_back(talkies, full, mode) -> None:
    record(talkies, mode, then=lambda: full("sound", "History"))
    message, detail = said(talkies)
    assert message == "Disk full" and detail.startswith("First ") and detail.endswith(" s kept")
    title, text = talkies.notices[-1]
    assert title == "The disk is full"
    assert text.startswith("Talkies kept the sound of the first ")
    assert text.endswith("It will be in History when Talkies next starts and has room.")
    (row,) = TalkiesService(Config()).store.search()
    assert row["mode"] == mode and row["duration_seconds"] > 0.3


@pytest.mark.parametrize("in_place", [True, False])
def test_made_private_as_the_disk_is_full_it_comes_back_private(
    talkies, full, monkeypatch, in_place
) -> None:
    """What was noted beside the sound before says that it isn't, and can't be written anew."""

    replace, opened = store.Path.replace, store.Path.open

    def no_room(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    def make_private() -> None:
        about = {"started_at": talkies.active.started_at.isoformat()}
        assert talkies.handle({"command": "meeting_notes", "text": "- the offer", **about})["ok"]
        full("sound", "History")
        monkeypatch.setattr(store.Path, "replace", no_room)
        if not in_place:
            monkeypatch.setattr(store.Path, "open", no_room)
        assert talkies.handle({"command": "set_private", "private": True, **about})["ok"]
        monkeypatch.setattr(store.Path, "open", opened)
        assert not list(talkies.active.path.parent.glob("*.tmp"))

    record(talkies, "meeting", then=make_private)
    monkeypatch.setattr(store.Path, "replace", replace)
    (row,) = TalkiesService(Config()).store.search()
    assert store.is_private(row)
    assert json.loads(row["metadata_json"]).get("notes") == ("- the offer" if in_place else None)


@pytest.mark.parametrize("fails", ["the save", "the model"])
def test_a_note_that_history_has_no_room_for_ends_the_pill(talkies, full, fails) -> None:
    if fails == "the model":
        talkies.transcriber.said = ""
    done = record(talkies, "note", then=lambda: full("History"))
    assert not done["ok"] and said(talkies) == ("Disk full", "Audio kept")
    ((title, text),) = talkies.notices
    assert title == "The disk is full" and "Talkies kept the sound. It will be in History" in text
    assert "first" not in text  # all of it is there
    (row,) = TalkiesService(Config()).store.search()
    assert row["mode"] == "note"


def test_a_disk_that_fills_up_after_a_pause_leaves_both_parts(talkies, full) -> None:
    def pause_and_fill() -> None:
        assert talkies.handle({"command": "pause"})["ok"]
        assert talkies.handle({"command": "resume"})["ok"]
        full("sound")

    record(talkies, "note", then=pause_and_fill)
    (row,) = talkies.store.search()
    assert said(talkies)[0] == "Disk full" and row["duration_seconds"] >= 0.4


@pytest.mark.parametrize("mode", ["note", "meeting"])
def test_room_made_in_a_pause_and_it_records_on(talkies, full, monkeypatch, mode) -> None:
    write = capture.WavWriter.write

    def looked(message: str) -> bool:
        talkies.check_recording()
        return said(talkies)[0] == message

    def make_room() -> None:
        full("sound")
        assert eventually(lambda: looked("Disk full"))
        time.sleep(1.5)  # words that nothing records: a slow computer can hide a third of a second
        assert talkies.handle({"command": "pause"})["ok"]
        monkeypatch.setattr(capture.WavWriter, "write", write)
        assert talkies.handle({"command": "resume"})["ok"]
        size = talkies.active.path.stat().st_size
        assert eventually(lambda: talkies.active.path.stat().st_size > size + 32000)
        assert eventually(lambda: not looked("Disk full"))
        assert not talkies.recorder.disk_full and talkies.active.warning is None

    done = record(talkies, mode, then=make_room)
    assert done["ok"] and done["text"] and done["status"] == "saved"
    assert kept(talkies, done)["audio_missing"]["missing_seconds"] >= 0.6
    assert "kept" not in str(talkies.pills)
    told = [title for title, _text in talkies.notices]
    if mode == "note":
        assert said(talkies) == ("Words may be missing", "Note saved")
        assert told == ["The disk is full"]
    else:
        assert told == ["The disk is full", "Part of that recording is missing"]


def test_a_part_the_disk_cut_in_half_a_sample_doesnt_garble_the_next(tmp_path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(capture.wav_header(16000, 2) + bytes(4000) + b"\1\2\3")
    with wavparts.next_part(path, channels=2, rate=16000) as sink:
        sink.write(b"\1\0\2\0")
    assert path.read_bytes()[-4:] == b"\1\0\2\0" and (path.stat().st_size - 44) % 4 == 0


def test_a_full_disk_lets_go_of_the_call_too() -> None:
    """Nothing more can be written, so nothing more is read: neither is it kept in memory."""

    ours, theirs = os.pipe()
    call = capture.PipeSource(os.fdopen(ours, "rb", buffering=0), sample_rate=16000)

    class Full:
        sample_rate, channels = 16000, 2

        def write(self, _pcm) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        def close(self) -> None: ...

    class Slow(Voice):  # as the microphone's helper is, to end
        def close(self) -> None:
            time.sleep(0.5)

    os.write(theirs, bytes(16000))  # ahead of the microphone, which so meets the full disk
    recording = capture.Capture(Full(), [Slow(), call])
    recording.start()
    broken = False

    def helper_lets_go() -> bool:
        nonlocal broken
        try:
            os.write(theirs, bytes(640))
        except BrokenPipeError:
            broken = True
        return broken and not recording.running()

    try:
        assert eventually(helper_lets_go)
    finally:
        os.close(theirs)
        recording.stop()
    assert recording.full is not None and recording.endings == []


def test_history_out_of_reach_for_another_reason_isnt_called_a_full_disk(talkies, monkeypatch):
    def locked(**_row):
        raise sqlite3.OperationalError("database is locked")

    record(talkies, "note", then=lambda: monkeypatch.setattr(talkies.store, "save", locked))
    assert said(talkies) == ("Not in History", "Audio kept")
    ((title, text),) = talkies.notices
    assert title == "Not in History" and text.startswith("Another program is using it. ")


def test_a_command_with_no_room_for_its_sound_changes_nothing(talkies, full, monkeypatch) -> None:
    asked = _command_model(monkeypatch, "An answer.")
    done = record(talkies, "command", then=lambda: full("sound"))
    assert not done["ok"] and asked == [] and talkies.injector.value == ""
    assert said(talkies) == ("Disk full", "Nothing changed")
    assert talkies.notices[-1] == ("The disk is full", "Make room on it, then try again.")
    assert TalkiesService(Config()).store.search() == []


def test_a_command_history_has_no_room_for_is_done(talkies, full, monkeypatch) -> None:
    _command_model(monkeypatch, "An answer.")
    done = record(talkies, "command", then=lambda: full("History"))
    assert done["ok"] and talkies.injector.value == "An answer."
    assert said(talkies) == ("Not in History", "Typed")
    assert talkies.notices == [("Typed, but not in History", "The disk is full")]


def test_a_disk_with_no_room_at_all(talkies, full, monkeypatch) -> None:
    full("sound")
    record(talkies, seconds=0.2, room=False)
    assert said(talkies) == ("Disk full", "Nothing recorded")
    record(talkies, "note", seconds=2.8, room=False)
    assert said(talkies) == ("Disk full", "Nothing recorded")
    assert "icrophone" not in str(talkies.notices)

    def cant(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device", "/a/path")

    monkeypatch.setattr(capture.WavWriter, "__init__", cant)
    assert not talkies.handle({"command": "start", "mode": "dictation"})["ok"]
    assert said(talkies) == ("Can’t record", "Disk full")
    assert talkies.notices[-1] == ("The disk is full", "Make room on it, then try again.")


@pytest.mark.parametrize("mode", ["dictation", "meeting"])
def test_a_disk_pulled_out_isnt_the_microphones_fault(talkies, tmp_path, mode) -> None:
    disk, away = tmp_path / "disk", tmp_path / "away"
    disk.mkdir()
    folder = data_dir() / "recordings"
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.symlink_to(disk)

    def pulled_out() -> None:
        disk.rename(away)
        talkies.check_recording()

    record(talkies, mode, seconds=0.6, then=pulled_out)
    assert said(talkies) == ("Folder gone", "Connect its disk")
    ((title, text),) = talkies.notices  # once
    assert title == "The recording’s folder is gone" and "Connect its disk" in text
    (row,) = talkies.store.search()
    assert kept(talkies, {"transcript_id": row["id"]})["error"] == text
    talkies.handle({"command": "set_private", "transcript_id": row["id"], "private": True})
    refused = talkies.handle({"command": "start", "mode": mode})
    assert "is on a disk that isn’t there. Connect it" in refused["error"]
    away.rename(disk)  # the same entry has its sound, also after a restart, and stays private
    (again,) = TalkiesService(Config()).store.search()
    assert again["id"] == row["id"] and store.is_private(again)
    assert talkies.retry_transcript(row["id"])["text"] == "one two three"


def test_what_ffmpeg_says_of_a_full_disk_is_heard() -> None:
    recorder = audio.AudioRecorder(Config().audio)
    recorder._watch = type("Watch", (), {"errors": ["size= 12kB time=00:00:01"]})()
    assert not recorder.disk_full
    recorder._watch.errors = ["av_interleaved_write_frame(): No space left on device"]
    assert recorder.disk_full


# ---- on the pill ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pill", "shown"),
    [
        ({"kind": "live", "message": "Mic stopped", "side": "pause"}, "Mic stopped"),
        ({"kind": "handsfree", "message": "Mic stopped", "side": "pause"}, "Mic stopped"),
        (
            {"kind": "done", "message": "Words may be missing", "detail": "Note saved"},
            "Words may be missing",
        ),
        ({"kind": "handsfree", "message": "Disk full", "side": "pause"}, "Disk full"),
    ],
)
def test_the_pill_has_room_for_it(pill, shown) -> None:
    assert layout({**pill, "started_at": time.time()}, elapsed=65).label == shown
