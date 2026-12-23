"""A command heard after speech that gave no words: the recording is never thrown away."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from test_edits import FieldInjector
from test_live import RATE, append, silence, tone, wav_header
from test_service import FakeRecorder, service

from talkies import unheard


def loud(mono: np.ndarray, rate: int) -> list[tuple[float, float]]:
    """In place of the voice detector: every tenth of a second that isn't silent is speech."""

    step = rate // 10
    return [
        (at / rate, (at + step) / rate)
        for at in range(0, len(mono), step)
        if np.abs(mono[at : at + step]).max() > 0.1
    ]


@pytest.fixture(autouse=True)
def detector(monkeypatch) -> None:
    monkeypatch.setattr("talkies.live.find_speech", loud)


@pytest.fixture
def dictate(tmp_path, monkeypatch):
    """Records ``seconds`` of speech, a pause and a second more, in which ``said`` is heard."""

    instance = service(tmp_path, monkeypatch)
    behavior = instance.config.behavior
    behavior.press_enter_command = behavior.spoken_edits = behavior.backtrack = True
    behavior.keep_dictation_audio = False
    instance.injector = FieldInjector()
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "TextEdit")

    def run(seconds: float, said: str) -> dict:
        class Records(FakeRecorder):
            def start(self, path: Path, **_options) -> None:
                super().start(path)
                path.write_bytes(wav_header(1))
                append(path, np.concatenate((tone(seconds), silence(1), tone(1))))

        instance.recorder = Records()
        instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
        instance.handle({"command": "start", "mode": "dictation"})
        path = instance.active.path
        finished = instance.handle({"command": "stop"})
        return {"finished": finished, "path": path, "pill": states[-1]}

    run.instance = instance
    return run


@pytest.mark.parametrize(
    ("said", "why", "pill"),
    [
        ("Press enter.", "Return not pressed: some speech gave no words", "Return not pressed"),
        ("Delete that.", "Not edited: some speech gave no words", "Not edited"),
        ("Change noon to one.", "Not edited: some speech gave no words", "Not edited"),
        ("Never mind.", "Only part of what was said gave words", "Couldn’t transcribe"),
    ],
)
def test_a_command_after_speech_without_words_does_nothing_and_loses_nothing(
    dictate, said, why, pill
) -> None:
    before = dictate(0, "Lunch at noon")["finished"]["transcript_id"]
    instance = dictate.instance
    field = instance.injector.field
    done = dictate(8, said)
    assert done["finished"]["status"] == "failed" and done["path"].exists()
    row = instance.store.get(done["finished"]["transcript_id"])
    assert row["status"] == "failed" and row["audio_path"] == str(done["path"])
    assert row["raw_text"] == said and json.loads(row["metadata_json"])["error"] == why
    assert (done["pill"]["message"], done["pill"]["detail"]) == (pill, "Audio saved")
    # Neither the app nor the dictation before was touched.
    assert instance.injector.returns == 0 and instance.injector.field == field
    assert instance.store.get(before)["text"] == "Lunch at noon"


def test_the_commands_alone_work_as_before(dictate) -> None:
    first = dictate(0, "Lunch at noon")["finished"]["transcript_id"]
    instance = dictate.instance
    done = dictate(0, "Change noon to one.")
    assert done["finished"]["status"] == "edited" and not done["path"].exists()
    assert instance.store.get(first)["text"] == "Lunch at one"
    done = dictate(0, "Press enter.")
    assert instance.injector.returns == 1 and not done["path"].exists()
    done = dictate(0, "Never mind.")
    assert done["finished"]["status"] == "empty" and not done["path"].exists()


def test_a_long_dictation_said_slowly_can_be_taken_back(dictate) -> None:
    said = "We could move the whole meeting to the end of next week instead. Never mind."
    done = dictate(8, said)  # 9 s of speech for its 15 words
    assert done["finished"]["status"] == "empty" and not done["path"].exists()


def test_without_a_voice_detector_the_command_is_done(dictate, monkeypatch) -> None:
    def broken(_mono, _rate):
        raise RuntimeError("no detector")

    monkeypatch.setattr("talkies.live.find_speech", broken)
    done = dictate(8, "Press enter.")
    assert dictate.instance.injector.returns == 1 and not done["path"].exists()


def test_a_command_alone_waits_for_nothing_to_load(dictate, monkeypatch) -> None:
    # Importing faster-whisper takes up to a second, the first time.
    monkeypatch.setitem(sys.modules, "faster_whisper.audio", None)
    asked = []
    monkeypatch.setattr(
        "talkies.live.find_speech", lambda *given: asked.append(given) or loud(*given)
    )
    dictate(0, "Press enter.")
    assert dictate.instance.injector.returns == 1 and not asked
    done = dictate(8, "Press enter.")
    assert len(asked) == 1 and done["path"].exists()  # a longer one does look


def test_how_much_speech_is_more_than_the_words_take(tmp_path) -> None:
    path = tmp_path / "a.wav"
    path.write_bytes(wav_header(1))
    append(path, tone(2.2))
    assert not unheard.missing(path, "press enter", None)  # said slowly
    append(path, tone(0.4))
    assert unheard.missing(path, "press enter", None)
    assert not unheard.missing(tmp_path / "gone.wav", "press enter", None)
    assert RATE == unheard.DETECTOR_RATE
