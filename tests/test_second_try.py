"""Speech that came back without a word is tried another way, and never ends in silence."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_edits import FieldInjector, _say
from test_heard import recorded
from test_live import RATE, append, silence, tone, wav_header
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import again, second_try, unheard, whole
from talkies.live import LiveTranscript

PARAKEET = "parakeet-tdt-0.6b-v3"
PLENTY = "these are quite enough words for four seconds of speech"  # over THIN


class Skips(FakeTranscriber):
    """Hears nothing in the audio as recorded, only in audio that ``works`` accepts."""

    def __init__(self, works=lambda _seconds: False, model=PARAKEET) -> None:
        self.config = SimpleNamespace(model=model, language="en")
        self.works = works
        self.text = "found it"
        self.given: list[float] = []

    def transcribe_samples(self, mono):
        self.given.append(round(len(mono) / RATE, 2))
        return [(0.6, 1.0, self.text)] if self.works(self.given[-1]) else []

    def transcribe(self, path):
        assert path.exists()
        return "", {"model": self.config.model}


@pytest.fixture(autouse=True)
def speech(monkeypatch):
    """Loud audio is speech."""

    def spans(mono, rate):
        return [(0.0, len(mono) / rate)] if np.abs(mono).max(initial=0) > 0.1 else []

    monkeypatch.setattr("talkies.live.find_speech", spans)


def heard(engine: Skips, sound: np.ndarray, tries=None) -> list:
    """What comes of one piece of a dictation: a pass, then the other ways."""

    live = LiveTranscript(Path("unused.wav"), engine.transcribe_samples)
    live.tries = tries or second_try.Tries(engine)
    return live._heard(sound)


def test_a_piece_that_gave_words_is_left_alone() -> None:
    engine = Skips(lambda _seconds: True)
    assert heard(engine, tone(2)) == [(0.6, 1.0, "found it")]
    assert engine.given == [2.0]


def test_the_same_audio_is_given_differently_never_again_as_it_was() -> None:
    engine = Skips(lambda seconds: seconds == 4.5)  # after half a second of silence
    engine.text = PLENTY
    [(start, end, text)] = heard(engine, tone(4))
    assert (round(start, 2), round(end, 2), text) == (0.1, 0.5, PLENTY)
    assert engine.given == [4.0, 4.5]


def test_then_in_two_cut_where_it_is_quietest() -> None:
    engine = Skips(lambda seconds: seconds < 3)
    found = heard(engine, np.concatenate((tone(2.4), silence(0.2), tone(2.4))))
    assert engine.given[:2] == [5.0, 5.5]
    assert engine.given[2:] == pytest.approx([2.5, 2.5], abs=0.1)
    assert [round(start, 1) for start, _end, _text in found] == pytest.approx([0.6, 3.1], abs=0.1)


@pytest.mark.parametrize("model", ["small.en", "cohere-transcribe-2.0-nano"])
def test_other_models_are_not_asked_again(model) -> None:
    engine = Skips(model=model)
    assert heard(engine, tone(4)) == []
    assert engine.given == [4.0]


def test_audio_without_speech_is_not_pressed_for_words() -> None:
    engine = Skips(lambda seconds: seconds != 4.0)
    assert heard(engine, silence(4)) == []
    assert engine.given == [4.0]


# ---- through the service ---------------------------------------------------------------------


def _dictate(
    tmp_path, monkeypatch, engine, sound, live: bool = True, polled: bool = False, configure=None
):
    """A dictation of ``sound``. ``polled``: a piece is taken while it is recorded; of a list,
    each part becomes a piece as it comes."""

    class Records(FakeRecorder):
        def start(self, path: Path, **_options) -> None:
            super().start(path)
            recorded(path, parts[0])

    parts = sound if isinstance(sound, list) else [sound]
    states: list[dict] = []
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance.config.behavior.live_transcription = live
    if configure is not None:
        configure(instance)
    instance.recorder, instance.transcriber = Records(), engine
    # The sound is there at once: on a busy computer less of it than time has passed.
    monkeypatch.setattr("talkies.shortfall.check", lambda *_args, **_how: None)
    instance.handle({"command": "start", "mode": "dictation"})
    if polled:
        instance.active.live.step()
    for part in parts[1:]:
        append(instance.active.path, part)
        instance.active.live.step()
    return instance, instance.handle({"command": "stop"}), states


@pytest.mark.parametrize("live", [True, False])
def test_the_words_found_are_pasted(tmp_path, monkeypatch, live) -> None:
    engine = Skips(lambda seconds: seconds == 4.5)
    instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, tone(4), live)
    assert finished["ok"] and instance.injector.value == "found it"


def test_speech_no_way_finds_words_in_is_kept_and_reported(tmp_path, monkeypatch) -> None:
    instance, finished, states = _dictate(tmp_path, monkeypatch, Skips(), tone(4))
    assert finished["status"] == "failed" and instance.injector.value == ""
    assert states[-1]["kind"] == "error" and states[-1]["detail"] == "Audio saved"
    row = instance.store.get(finished["transcript_id"])
    assert Path(row["audio_path"]).exists()
    error = json.loads(row["metadata_json"])["error"]
    assert error == "Speech was heard, but no words came back"


def test_a_silent_recording_is_not_said_to_hold_speech(tmp_path, monkeypatch) -> None:
    engine = Skips(lambda seconds: seconds == 4.5)
    # The hiss of a microphone: nothing but zeros is one that hadn't opened yet (hearing.py).
    hiss = np.random.default_rng(1).normal(0, 0.0005, 4 * RATE).astype(np.float32)
    instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, hiss)
    row = instance.store.get(finished["transcript_id"])
    assert json.loads(row["metadata_json"])["error"] == "No speech recognized"
    assert engine.given == []


def test_a_try_that_came_back_half_empty_is_followed_by_the_next() -> None:
    """The most words count, whichever way found them."""

    class Half(Skips):
        def transcribe_samples(self, mono):
            super().transcribe_samples(mono)
            by_way = {4.0: "", 4.5: "only a few words"}
            text = by_way.get(self.given[-1], self.text)
            return [(0.0, 1.0, text)] if text else []

    for text, best in ((PLENTY, [PLENTY, PLENTY]), ("one", ["only a few words"])):
        engine = Half()
        engine.text = text
        assert [found[2] for found in heard(engine, tone(4))] == best


def test_all_the_tries_for_a_recording_share_a_limit(monkeypatch) -> None:
    now = [0.0]
    monkeypatch.setattr(second_try.time, "monotonic", lambda: now[0])

    class Slow(Skips):
        def transcribe_samples(self, mono):
            now[0] += 2.0
            return super().transcribe_samples(mono)

    engine = Slow()
    tries = second_try.Tries(engine)
    assert heard(engine, tone(4), tries) == []
    assert len(engine.given) == 4  # itself, later (2 s), and both halves (4 s, 6 s)
    assert heard(engine, tone(4), tries) == []
    assert len(engine.given) == 5  # the next piece: only itself
    assert tries.unheard == pytest.approx(8.0)


def test_the_first_half_is_kept_when_the_time_runs_out(monkeypatch) -> None:
    """At 2.6 s a pass "later" and the first half fill the limit; the second half isn't begun."""

    now = [0.0]
    monkeypatch.setattr(second_try.time, "monotonic", lambda: now[0])

    class Slow(Skips):
        def transcribe_samples(self, mono):
            now[0] += 2.6
            return super().transcribe_samples(mono)

    engine = Slow(lambda seconds: seconds < 3)
    tries = second_try.Tries(engine)
    sound = np.concatenate((tone(2.4), silence(0.2), tone(2.4)))
    assert heard(engine, sound, tries) == [(0.6, 1.0, "found it")]
    assert len(engine.given) == 3
    assert tries.unheard == pytest.approx(2.5, abs=0.1)  # the other half


def test_a_dictation_without_words_is_not_tried_twice(tmp_path, monkeypatch) -> None:
    engine = Skips()
    engine.transcribe = lambda _path: pytest.fail("the file is the piece already tried")
    instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, tone(4))
    assert engine.given[:2] == [4.0, 4.5] and len(engine.given) == 4
    row = instance.store.get(finished["transcript_id"])
    error = json.loads(row["metadata_json"])["error"]
    assert error == "Speech was heard, but no words came back"


def test_a_piece_with_silence_after_it_is_heard_once_more_with_it(tmp_path, monkeypatch) -> None:
    """The file is then other audio than the piece was. The tries themselves aren't repeated."""

    engine, files = Skips(), []
    engine.transcribe = lambda path: (files.append(path) or "found in the file", {"model": "p"})
    sound = np.concatenate((tone(8), silence(8)))
    _instance, finished, _states = _dictate(tmp_path, monkeypatch, engine, sound, polled=True)
    assert finished["text"].lower().startswith("found in the file")
    assert len(files) == 1 and len(engine.given) == 4


def test_cancelling_ends_the_tries(tmp_path) -> None:
    begun = threading.Event()

    class Held(Skips):
        def transcribe_samples(self, mono):
            if len(self.given) == 1:  # the first of the tries, under way until the cancel
                begun.set()
                assert tries._cancelled.wait(30)
            return super().transcribe_samples(mono)

    engine, path = Held(), recorded(tmp_path / "a.wav", tone(13))
    tries = second_try.Tries(engine)
    live = LiveTranscript(path, engine.transcribe_samples, poll_seconds=0.01, tries=tries)
    live.start()
    assert begun.wait(30)
    live.cancel()
    assert not live._thread.is_alive()
    assert len(engine.given) == 2  # the pass under way, and none after it


def test_a_cancelled_dictation_is_not_tried_again(tmp_path, monkeypatch) -> None:
    class Records(FakeRecorder):
        def start(self, path: Path, **_options) -> None:
            super().start(path)
            recorded(path, tone(4))

    instance, engine = service(tmp_path, monkeypatch), Skips()
    instance.recorder, instance.transcriber = Records(), engine
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert engine.given == [4.0]


def test_a_hole_in_the_text_is_noted(tmp_path, monkeypatch) -> None:
    """One piece without words among others that have some."""

    engine = Skips(lambda seconds: seconds > 9)
    engine.text = PLENTY
    sound = np.concatenate((tone(11.6), silence(0.4), tone(2)))

    instance, finished, states = _dictate(tmp_path, monkeypatch, engine, sound, polled=True)
    row = instance.store.get(finished["transcript_id"])
    assert json.loads(row["metadata_json"])["words_missing"] == pytest.approx(2.0, abs=0.5)
    # What was heard is pasted, and the pill says that it may not be all.
    assert finished["status"] == "pasted" and Path(row["audio_path"]).exists()
    assert states[-1] == {
        "kind": "done",
        "message": f"{len(PLENTY.split())} words",
        "detail": "Words may be missing",
        "action": "undo_paste",
    }


def _with_a_hole(tmp_path, monkeypatch, seconds: float = 2.0, configure=None):
    """The service after a dictation ``seconds`` of whose speech gave no words."""

    engine = Skips(lambda given: given > 9)
    engine.text = PLENTY
    sound = np.concatenate((tone(11.6), silence(0.4), tone(seconds)))
    return engine, *_dictate(tmp_path, monkeypatch, engine, sound, polled=True, configure=configure)


def test_a_cough_without_words_is_not_said_on_the_pill(tmp_path, monkeypatch) -> None:
    _engine, instance, finished, states = _with_a_hole(tmp_path, monkeypatch, 0.4)
    assert states[-1]["detail"] != "Words may be missing"
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert "words_missing" not in metadata  # nor in History


def test_three_coughs_in_a_long_dictation_say_nothing(tmp_path, monkeypatch) -> None:
    """Each in a piece of its own: together over the limit, none by itself."""

    def loud(mono: np.ndarray) -> float:
        return float((np.abs(mono) > 0.1).mean()) * len(mono) / RATE

    class Coughs(Skips):
        """Has words for a piece with speech; hears nothing in a cough, whichever way."""

        def transcribe_samples(self, mono):
            self.given.append(round(loud(mono), 1))
            return [(0.6, 1.0, PLENTY)] if loud(mono) > 2 else []

    monkeypatch.setattr("talkies.live.find_speech", lambda mono, _rate: [(0.0, loud(mono))])
    said = np.concatenate((tone(11.6), silence(0.4)))
    cough = np.concatenate((silence(5), tone(0.6), silence(6.4)))
    engine, tries = Coughs(), []
    kept = second_try.Tries.noted
    monkeypatch.setattr(second_try.Tries, "noted", lambda one: tries.append(one) or kept(one))

    def in_pieces(instance) -> None:
        instance.config.behavior.dictation_text = "pieces"

    sound = [said, cough, said, cough, said, cough, said]
    instance, finished, states = _dictate(
        tmp_path, monkeypatch, engine, sound, polled=True, configure=in_pieces
    )
    assert sum(seconds > 2 for seconds in engine.given) == 4  # the pieces with speech
    assert finished["text"].count("quite enough words") == 4
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert tries[0].unheard >= second_try.WORTH_SAYING and "words_missing" not in metadata
    assert states[-1]["detail"] != "Words may be missing"


def test_copied_words_that_may_not_be_all_say_so_too(tmp_path, monkeypatch) -> None:
    def copies(instance) -> None:
        instance.config.behavior.paste = False

    _engine, _instance, _finished, states = _with_a_hole(tmp_path, monkeypatch, configure=copies)
    assert states[-1] == {"kind": "done", "message": "Copied", "detail": "Words may be missing"}


def test_the_recording_is_not_kept_against_the_setting(tmp_path, monkeypatch) -> None:
    """Text came back: only a recording without any is kept with the audio switched off."""

    def off(instance) -> None:
        instance.config.behavior.keep_dictation_audio = False

    _engine, instance, finished, states = _with_a_hole(tmp_path, monkeypatch, configure=off)
    assert states[-1]["detail"] == "Words may be missing"
    assert instance.store.get(finished["transcript_id"])["audio_path"] is None
    assert finished["audio_path"] is None


def test_transcribing_again_changes_the_text_only_for_more_words(tmp_path, monkeypatch) -> None:
    engine, instance, finished, states = _with_a_hole(tmp_path, monkeypatch)
    transcript_id = finished["transcript_id"]
    retry = {"command": "retry_transcript", "transcript_id": transcript_id}

    said = list(states)
    engine.transcribe = lambda _path: ("fewer words", {"model": "p"})
    answer = instance.handle(retry)
    assert answer["ok"] and answer["unchanged"] == again.NO_MORE_WORDS
    assert states == said  # the window that asked says it, not the pill
    row = instance.store.get(transcript_id)
    assert row["text"] == finished["text"] and row["status"] == "pasted"
    assert json.loads(row["metadata_json"])["words_missing"]

    engine.transcribe = lambda _path: (f"{PLENTY} and the rest of it", {"model": "p"})
    assert instance.handle(retry)["ok"]
    row = instance.store.get(transcript_id)
    assert row["text"].endswith("the rest of it")
    assert "words_missing" not in json.loads(row["metadata_json"])


def test_another_model_chosen_since_may_find_fewer_words(tmp_path, monkeypatch) -> None:
    """Better ones, it may be: only the model that left the hole is asked for more."""

    _engine, instance, finished, _states = _with_a_hole(tmp_path, monkeypatch)
    other = Skips(model="another-model")
    other.transcribe = lambda _path: ("fewer words", {"model": "another-model"})
    instance.transcriber = other
    retry = {"command": "retry_transcript", "transcript_id": finished["transcript_id"]}
    assert instance.handle(retry)["ok"]
    assert instance.store.get(finished["transcript_id"])["raw_text"] == "fewer words"


class Ends(Skips):
    """Hears ``first`` in the long first piece and ``last`` in the short one after it."""

    def __init__(self, first: str, last: str) -> None:
        super().__init__()
        self.first, self.last = first, last

    def transcribe_samples(self, mono):
        loud = float((np.abs(mono) > 0.1).mean()) * len(mono) / RATE
        text = self.last if loud < 1.7 else self.first
        return [(0.1, 1.0, text)] if text else []


def _ended(tmp_path, monkeypatch, first: str, last: str):
    """A dictation of 12 seconds, then a second more, with no audio kept, after another one."""

    def configure(instance) -> None:
        behavior = instance.config.behavior
        behavior.press_enter_command = behavior.spoken_edits = behavior.backtrack = True
        behavior.keep_dictation_audio = False
        instance.injector = FieldInjector()
        monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "TextEdit")
        _say(instance, "Lunch at noon")

    monkeypatch.setattr(unheard, "missing", lambda *_: False)  # the pieces say it
    sound = np.concatenate((tone(11.6), silence(0.4), tone(1.5)))
    return _dictate(
        tmp_path, monkeypatch, Ends(first, last), sound, polled=True, configure=configure
    )


def test_return_is_not_pressed_when_words_may_be_missing(tmp_path, monkeypatch) -> None:
    instance, finished, states = _ended(tmp_path, monkeypatch, "", f"{PLENTY}. Press enter.")
    assert finished["status"] == "pasted" and "enough words" in instance.injector.value
    assert instance.injector.submitted == instance.injector.returns == 0
    assert states[-1]["detail"] == "Not sent: press Return"
    assert states[-1]["action"] == "undo_paste"
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["submitted"] is False and metadata["send_held"] is True
    assert metadata["words_missing"] > 10


def test_return_is_pressed_when_every_piece_gave_words(tmp_path, monkeypatch) -> None:
    long = " ".join([PLENTY] * 3)
    instance, _finished, states = _ended(tmp_path, monkeypatch, long, "Press enter.")
    assert instance.injector.submitted == 1 and states[-1]["detail"] == "→ TextEdit"


@pytest.mark.parametrize("command", ["Press enter.", "Delete that.", "Never mind."])
def test_a_command_after_a_piece_without_words_is_not_done(tmp_path, monkeypatch, command) -> None:
    instance, finished, states = _ended(tmp_path, monkeypatch, "", command)
    assert finished["status"] == "failed" and states[-1]["detail"] == "Audio saved"
    [row, before] = instance.store.recent(5)
    assert row["raw_text"] == command and Path(row["audio_path"]).exists()
    assert before["text"] == instance.injector.field == "Lunch at noon"
    assert instance.injector.returns == instance.injector.submitted == 0


def test_a_whole_recording_without_words_is_not_tried_again(tmp_path) -> None:
    """Its pieces are there."""

    engine = Skips(lambda seconds: seconds < 14)
    engine.text = PLENTY
    path = tmp_path / "a.wav"
    path.write_bytes(wav_header(1))
    live = whole.WholeTranscript(
        path,
        engine.transcribe_samples,
        lambda s: 9.0 if s == whole.LONG_PIECE else 0.01 * s,  # so the first piece is of 12 s
        tries=second_try.Tries(engine),
    )
    for seconds in (12, 6):
        append(path, np.concatenate((tone(seconds - 0.4), silence(0.4))))
        live.step()
    live.finish()
    assert live.way == "pieces" and live.tries.unheard == 0
    assert len(engine.given) == 3  # the first piece, the whole, the last piece


def test_a_command_has_no_second_try(tmp_path, monkeypatch) -> None:
    """Its text comes from the file, not from what was heard live."""

    from test_whole import _started

    instance = _started(tmp_path, monkeypatch, model=PARAKEET, mode="command")
    try:
        assert type(instance.active.live) is LiveTranscript and instance.active.live.tries is None
    finally:
        instance.active.live.cancel()
