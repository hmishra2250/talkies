"""The sound of a recording ends before the user ends it: the microphone goes (a headset that
drops). What was heard is pasted as ever, and the pill says that words may be missing."""

from __future__ import annotations

import json
import time
import wave

import numpy as np
import pytest
from test_linux_pill import layout
from test_service import _command_model, service

from talkies import capture

LOW = "low"  # never shown on a Mac


class Voice:
    """Speaks in real time. ``ends``: seconds in, the microphone goes. ``quiet``: from when on
    nothing is said; ``muted``: digital silence."""

    def __init__(self, *, ends=None, quiet=None, muted=False) -> None:
        self.began = time.monotonic()
        self.ends, self.quiet, self.muted = ends, quiet, muted
        self.sent = 0

    def read(self) -> bytes | None:
        now = time.monotonic() - self.began
        if self.ends is not None and now >= self.ends:
            return None
        count = int(now * 16000) - self.sent
        if count < 320:
            return b""
        at = np.arange(self.sent, self.sent + count) / 16000
        self.sent += count
        loud = 0.0 if self.muted else 0.3 if self.quiet is None or now < self.quiet else 0.002
        return (32767 * loud * np.sin(2 * np.pi * 180 * at)).astype("<i2").tobytes()

    def flush(self) -> bytes:
        return self.read() or b""

    def close(self) -> None: ...


class Recorder(capture.PyAVRecorder):
    voice: dict = {}

    def _microphone(self, rate, channels):
        voice = dict(self.voice)
        return lambda: Voice(**voice)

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


def record(talkies, seconds: float, mode="dictation", how="stop", meanwhile=None, **voice) -> dict:
    """``seconds`` after its first sound it is ended; it is looked at now and then, as ever."""

    Recorder.voice = voice
    assert talkies.handle({"command": "start", "mode": mode})["ok"]
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.1)
        if meanwhile is not None and time.monotonic() > end - seconds / 2:
            meanwhile, _now = None, meanwhile()
        talkies.check_recording()
    return talkies.handle({"command": how})


def said(talkies) -> tuple[str, str]:
    pill = talkies.pills[-1]
    return pill["message"], pill.get("detail", "")


def kept(talkies, done) -> dict:
    return json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])


# ---- the microphone goes -------------------------------------------------------------------------


def test_a_dictation_whose_microphone_went_is_pasted_and_says_so(talkies) -> None:
    done = record(talkies, 1.4, ends=0.4)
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
    done = record(talkies, 1.4, "note", ends=0.4)
    assert done["status"] == "saved" and done["text"]
    assert said(talkies) == ("Words may be missing", "Note saved")


def test_a_command_whose_microphone_went_is_done_and_says_so(talkies, monkeypatch) -> None:
    _command_model(monkeypatch, "An answer.")
    done = record(talkies, 1.4, "command", ends=0.4)
    assert done["ok"] and talkies.injector.value == "An answer."
    assert said(talkies) == ("Words may be missing", "Typed")


def test_a_meeting_goes_on_with_the_call_and_ends_as_ever(talkies) -> None:
    done = record(talkies, 1.4, "meeting", ends=0.4)
    assert said(talkies)[0] == "Meeting saved" and "audio_missing" not in kept(talkies, done)
    ((title, text),) = talkies.notices
    assert title == "Your microphone stopped" and text.endswith("; the call kept recording.")


def test_nothing_is_sent_or_edited_when_the_end_wasnt_heard(talkies) -> None:
    record(talkies, 0.4)
    talkies.transcriber.said = "running late press enter"
    record(talkies, 1.2, ends=0.4)
    assert said(talkies) == ("2 words", "Not sent: press Return")
    assert talkies.injector.submitted == 0
    talkies.transcriber.said = "press enter"
    record(talkies, 1.2, ends=0.4)
    assert said(talkies)[0] == "Return not pressed" and talkies.injector.returns == 0


@pytest.mark.parametrize("mode", ["dictation", "note"])
@pytest.mark.parametrize(
    ("seconds", "how", "voice"),
    [
        (0.7, "stop", {"ends": 0.6}),  # let go just after the last word, as the headset went
        (1.4, "stop", {"quiet": 0.4}),  # a pause in speech
        (3.0, "stop", {"muted": True}),
        (0.4, "stop", {}),
        (1.4, "cancel", {"ends": 0.4}),
    ],
)
def test_no_words_are_said_to_be_missing_when_none_are(talkies, mode, seconds, how, voice) -> None:
    done = record(talkies, seconds, mode, how, **voice)
    assert not [pill for pill in talkies.pills if "missing" in str(pill)]
    assert not [notice for notice in talkies.notices if "missing" in str(notice)]
    if how == "stop":
        assert done["ok"] and "audio_missing" not in kept(talkies, done)


def test_the_end_of_a_long_recording_is_missed_too() -> None:
    from talkies import shortfall

    ended = [{"input": "microphone"}]
    assert shortfall.missing(3600.0, 3590.0, endings=ended, stopped=True)
    assert shortfall.missing(3600.0, 3599.7, endings=ended, stopped=True) is None


@pytest.mark.parametrize(
    ("pill", "shown"),
    [
        ({"kind": "live", "message": "Mic stopped", "side": "pause"}, "Mic stopped"),
        ({"kind": "handsfree", "message": "Mic stopped", "side": "pause"}, "Mic stopped"),
        (
            {"kind": "done", "message": "Words may be missing", "detail": "Note saved"},
            "Words may be missing",
        ),
    ],
)
def test_the_pill_has_room_for_it(pill, shown) -> None:
    assert layout({**pill, "started_at": time.time()}, elapsed=65).label == shown
