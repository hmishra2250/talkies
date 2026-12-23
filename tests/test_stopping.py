"""A hands-free dictation that ends when you stop talking (stopping.py): when it does, when it
never does, and what the pill's ring says of it."""

from __future__ import annotations

import json
import wave

import numpy as np
import pytest
from mac_keyboard import eventually
from test_service import service

from talkies import stopping
from talkies.overlay import LIVE_KINDS, Ring, _normalise_state, pill_content, ring_update
from talkies.pauses import Pauses

RATE = 16000


def loud(samples) -> np.ndarray:
    """A voice detector for sound made of numbers: what is loud is speech."""

    frames = np.asarray(samples)[: len(samples) // 512 * 512].reshape(-1, 512)
    return (np.sqrt((frames**2).mean(axis=1)) > 0.02).astype(float)


def voice(seconds: float) -> np.ndarray:
    return np.random.default_rng(1).normal(0, 0.1, round(seconds * RATE))


def rest(seconds: float) -> np.ndarray:
    return np.random.default_rng(2).normal(0, 0.0001, round(seconds * RATE))


# ---- the ear -------------------------------------------------------------------------------------


def test_the_last_speech_is_found_where_it_ended() -> None:
    ear = stopping.Ear(loud)
    ear.listen(rest(1.0), 1.0)
    assert ear.spoke is None and ear.heard == 1.0
    ear.listen(np.concatenate((rest(1.0), voice(0.5), rest(0.5))), 2.0)
    assert ear.spoke == pytest.approx(1.5, abs=0.04)
    ear.listen(rest(2.0), 5.0)
    assert ear.spoke == pytest.approx(1.5, abs=0.04)  # and stays there


def test_a_key_or_a_click_is_no_speech() -> None:
    ear = stopping.Ear(loud)
    click = np.concatenate((rest(0.6), voice(0.03), rest(0.4), voice(0.03), rest(0.6)))
    ear.listen(click, len(click) / RATE)
    assert ear.spoke is None


def test_a_quiet_voice_is_made_louder_for_the_detector_and_the_room_is_not_made_a_voice() -> None:
    ear = stopping.Ear(loud)
    ear.listen(np.concatenate((rest(0.5), voice(0.5) * 0.06, rest(0.2))), 1.2)
    assert ear.spoke == pytest.approx(1.0, abs=0.04)
    ear = stopping.Ear(loud)
    ear.listen(rest(2.0) * 5 + 0.05, 2.0)  # a room's hiss, on a microphone with an offset
    assert ear.spoke is None


def test_a_recording_at_another_rate_is_heard_at_the_detectors(tmp_path) -> None:
    path = tmp_path / "x.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(48000)
        tone = np.sin(np.arange(48000) * 2 * np.pi * 200 / 48000) * 0.5
        out.writeframes((np.repeat(tone, 2) * 32767).astype("<i2").tobytes())
    samples, written = stopping._read(path, 0.5)
    assert written == 1.0 and len(samples) == RATE // 2
    assert np.abs(samples).max() == pytest.approx(0.5, abs=0.01)


# ---- a dictation -------------------------------------------------------------------------------


@pytest.fixture
def talk(tmp_path, monkeypatch):
    """Dictates hands-free: ``talk(sound)`` records it and looks after each tenth of a second."""

    said: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", lambda state: said.append(state))
    monkeypatch.setattr(stopping.Stopping, "start", lambda _self: None)
    monkeypatch.setattr(stopping.chunks, "speech_chances", loud)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.finish_when_quiet = "normal"
    clock = [100.0]

    def begin(**start) -> None:
        said.clear()
        talk.sound = np.zeros(0)
        start = {"command": "start", "mode": "dictation", "hands_free": True, **start}
        assert instance.handle(start)["ok"]
        if instance.active.stopping is not None:
            instance.active.stopping._clock = lambda: clock[0]

    def talk(sound: np.ndarray) -> float | None:
        """When it ended by itself, in seconds of the recording; None when it goes on."""

        active = instance.active
        for at in range(0, len(sound), RATE // 10):
            talk.sound = np.concatenate((talk.sound, sound[at : at + RATE // 10]))
            clock[0] += 0.1
            with wave.open(str(active.path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes((np.clip(talk.sound, -1, 1) * 32767).astype("<i2").tobytes())
            if active.stopping is None or not active.stopping.look():
                return len(talk.sound) / RATE if instance.active is None else None
        return None

    talk.begin, talk.service, talk.said = begin, instance, said
    talk.rings = lambda: [ring_update(state)[0] for state in said if ring_update(state)]
    return talk


def _wait(instance) -> None:
    eventually(lambda: not instance._finishing)


@pytest.mark.parametrize(("length", "after"), [("short", 2.5), ("normal", 3.5), ("long", 6.0)])
def test_it_ends_after_the_silence_chosen_and_is_pasted(talk, length, after) -> None:
    talk.service.config.behavior.finish_when_quiet = length
    talk.begin()
    assert talk(np.concatenate((rest(1), voice(2)))) is None
    ended = talk(rest(8))
    assert ended == pytest.approx(3 + after, abs=0.15)
    _wait(talk.service)
    assert talk.service.injector.value == "hello\nworld"
    ring = stopping.LENGTHS[length].ring
    assert talk.rings() == [pytest.approx(ring, abs=0.15)]  # it began to empty, once


def test_speaking_again_fills_the_ring_at_once(talk) -> None:
    talk.begin()
    talk(np.concatenate((voice(1), rest(3))))
    assert len(talk.rings()) == 1 and talk.rings()[0] == pytest.approx(2.0, abs=0.15)
    assert talk(voice(0.2)) is None
    assert talk.rings()[1:] == [None]
    assert talk(rest(3)) is None  # and the time begins again
    assert talk(rest(1)) is not None


def test_nothing_said_for_six_seconds_closes_the_microphone_and_is_never_transcribed(
    talk, monkeypatch
) -> None:
    talk.begin()
    heard = []
    monkeypatch.setattr(talk.service.transcriber, "transcribe", heard.append)
    assert talk(rest(9)) == pytest.approx(6.1, abs=0.15)
    _wait(talk.service)
    assert heard == [] and talk.service.injector.value == ""
    said = [state for state in talk.said if not ring_update(state)]
    assert said[-1]["message"] == "Didn’t hear anything"
    row = talk.service.store.recent(limit=1)[0]  # what a very quiet voice said can be had back
    assert json.loads(row["metadata_json"])["error"] == "Didn’t hear anything"


def test_going_on_after_a_pause_there_is_time_to_begin_in(talk, monkeypatch) -> None:
    talk.begin()
    talk(voice(1))
    active = talk.service.active
    assert isinstance(active.pauses, Pauses)
    active.pauses.begin(1.0)
    assert talk(rest(5)) is None and talk.rings() == []  # paused: nothing is counted
    active.pauses.end()
    assert talk(rest(5.8)) is None  # longer than after a word
    assert talk(rest(0.5)) is not None
    _wait(talk.service)
    assert talk.service.injector.value == "hello\nworld"  # there were words before


def test_a_key_locked_late_counts_the_words_before_it(talk) -> None:
    talk.begin(hands_free=False)
    active = talk.service.active
    assert active.stopping is None
    assert talk(np.concatenate((voice(2), rest(3)))) is None
    talk.service.handle({"command": "hands_free"})
    assert active.stopping is not None
    assert "ring" in talk.said[-1]
    assert talk(rest(5.8)) is None
    assert talk(rest(0.5)) is not None
    _wait(talk.service)
    assert talk.service.injector.value == "hello\nworld"


def test_off_until_chosen_and_never_for_a_held_key_a_note_or_an_agents_question(talk) -> None:
    active = talk.service
    for change, start in (
        ({"finish_when_quiet": "off"}, {}),
        ({}, {"hands_free": False}),
        ({}, {"mode": "note"}),
    ):
        talk.service.config.behavior.finish_when_quiet = "normal"
        for key, value in change.items():
            setattr(talk.service.config.behavior, key, value)
        talk.begin(**start)
        assert active.active.stopping is None
        assert not any(state.get("ring") for state in talk.said)
        talk.service.handle({"command": "cancel"})
        _wait(talk.service)
    talk.service.config.behavior.finish_when_quiet = "normal"
    talk.begin()
    talk.service.active.question = object()  # what is said goes to an agent the moment it ends
    assert stopping.wanted(talk.service, talk.service.active) is None


def test_a_dictation_that_becomes_a_note_no_longer_ends_by_itself(talk) -> None:
    talk.begin()
    talk(voice(1))
    talk.service.record_note(from_keys=True)
    assert not talk.said[-1].get("ring")
    assert talk(rest(8)) is None and talk.service.active.mode == "note"


def test_without_a_voice_detector_nothing_ends_by_itself(talk, monkeypatch) -> None:
    talk.begin()
    assert talk.said[-1]["ring"] is True

    def broken(_samples):
        raise ImportError("no voice detector")

    stops = talk.service.active.stopping
    stops._ear._chances = broken
    with pytest.raises(ImportError):
        talk(voice(1))
    monkeypatch.setattr(stopping.time, "sleep", lambda _s: None)
    talk.sound = np.concatenate((talk.sound, voice(0.5)))
    stops._ear.heard = 0.0
    stops._run()
    assert talk.service.active is not None and not stops.working
    assert not talk.said[-1].get("ring")  # the pill no longer promises it


def test_a_recorder_that_cant_be_stopped_goes_on(talk, monkeypatch) -> None:
    talk.begin()
    handle, asked = talk.service.begin, []
    monkeypatch.setattr(talk.service, "begin", lambda request: asked.append(request) or {})
    talk(np.concatenate((voice(1), rest(4))))
    assert len(asked) == 1 and asked[0]["source"] == "quiet"
    talk(rest(3))
    assert len(asked) == 1  # not again and again
    talk.service.active.unsaid = False
    monkeypatch.setattr(talk.service, "begin", handle)
    assert talk(rest(4)) is not None


def test_press_enter_still_sends_and_nothing_else_does(talk) -> None:
    for text, sent in (("Sounds good. Press enter.", True), ("Sounds good.", False)):
        talk.service.transcriber.transcribe = lambda _path, text=text: (text, {"model": "fake"})
        talk.begin()
        assert talk(np.concatenate((voice(1), rest(5)))) is not None
        _wait(talk.service)
        row = talk.service.store.recent(limit=1)[0]
        assert json.loads(row["metadata_json"]).get("submitted", False) is sent
        assert talk.service.injector.submitted == 1  # the first, and no more


# ---- the pill ------------------------------------------------------------------------------------


def test_the_ring_empties_by_the_clock_and_fills_at_once() -> None:
    ring = Ring()
    assert ring.share(5.0) == 1.0
    ring.take((2.0, 2.0), 10.0)
    assert [ring.share(10.0 + s) for s in (0, 1, 2, 9)] == [1.0, 0.5, 0.0, 0.0]
    ring.take((None, 2.0), 11.0)
    assert ring.share(11.0) == 0.5 and ring.share(11.0 + Ring.REFILL) == 1.0
    ring.take((0.5, 2.0), 20.0)
    ring.full()
    assert ring.share(20.0) == 1.0


def test_a_ring_is_no_state_of_its_own() -> None:
    assert ring_update(stopping.ring(1.5, 2.0)) == (1.5, 2.0)
    assert ring_update(stopping.ring(None, 2.0)) == (None, 2.0)
    assert ring_update({"kind": "ring", "left": "?"}) == (None, 1.0)
    assert ring_update({"kind": "live"}) is None and ring_update("live") is None


def test_only_a_hands_free_pill_has_a_ring() -> None:
    for kind in ("live", "handsfree", "paused", "work", "done"):
        state = _normalise_state({"kind": kind, "ring": True})
        assert bool(state.get("ring")) is (kind == "handsfree")
        if kind in LIVE_KINDS:
            assert pill_content(state).ring is (kind == "handsfree")
