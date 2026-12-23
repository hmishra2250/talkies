"""A recording's two ends as the user sees them: "Listening" only once the microphone is heard,
another microphone when the one chosen is slow, and the last word kept (hearing.py)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from mac_keyboard import eventually
from test_service import service

from talkies import edges
from talkies.capture import WavWriter
from talkies.overlay import pill_content

RATE = 16000
HEADSET = {"value": "headset", "label": "AirPods Pro", "kind": "bluetooth"}
BUILT_IN = {"value": "inside", "label": "MacBook Pro Microphone", "kind": "builtin"}


def sound(seconds: float, level: int = 3000) -> bytes:
    noise = np.random.default_rng(1).normal(0, level, int(RATE * seconds))
    return noise.clip(-32000, 32000).astype("<i2").tobytes()


class SlowRecorder:
    """A recorder whose microphone opens when the test says so."""

    def __init__(self) -> None:
        from talkies.config import AudioConfig

        self.config = AudioConfig(microphone="headset")
        self.process = None
        self.opened: list[str] = []
        self.writer: WavWriter | None = None

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.process = path, object()
        self.opened.append(self.config.microphone)
        self.endings: list[dict] = []
        self.writer = WavWriter(path, sample_rate=RATE, channels=2 if include_system_audio else 1)

    def hear(self, pcm: bytes) -> None:
        self.writer.write(pcm)

    def fail(self, why: str) -> None:
        """The microphone turns out not to open, once the recording has started."""

        self.endings.append(
            {"input": "microphone", "at": "2026-01-01T09:00:00+00:00", "error": why}
        )

    def abandon(self) -> None:
        self.process = None

    def stop(self) -> Path:
        self.process = None
        self.stopped = time.monotonic()
        return self.path


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.recorder = SlowRecorder()
    instance.config.audio.microphone = "headset"
    monkeypatch.setattr(edges, "SLOW_SECONDS", 60.0)  # or a busy computer looks like a slow one
    instance.pills, instance.cues, instance.notices = [], [], []
    monkeypatch.setattr("talkies.daemon.publish", instance.pills.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_: instance.notices.append(said))
    monkeypatch.setattr(instance.speakers, "play", instance.cues.append)
    monkeypatch.setattr(instance.speakers, "hush", instance.cues.append)
    monkeypatch.setattr(instance.speakers, "restore", lambda: instance.cues.append("restore"))
    monkeypatch.setattr("talkies.hearing.input_devices", lambda: [HEADSET, BUILT_IN])
    instance.config.behavior.sound_cues, instance.config.behavior.other_sound = True, "mute"
    yield instance
    if instance.active:
        instance.handle({"command": "cancel"})


def said(instance) -> list[str]:
    return [pill["message"] for pill in instance.pills if pill.get("message")]


def test_listening_is_said_when_the_microphone_is_heard_and_not_before(talkies) -> None:
    assert talkies.handle({"command": "start", "mode": "dictation"})["ok"]
    assert said(talkies) == ["Opening the microphone"]
    assert talkies.pills[-1]["kind"] == "work" and talkies.cues == []
    talkies.recorder.hear(bytes(3200))  # zeros: a headset switching over
    time.sleep(0.05)
    assert "Listening" not in said(talkies) and talkies.cues == []
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Listening")
    assert talkies.cues == ["start", "mute"]
    assert [notice[0] for notice in talkies.notices] == ["Listening…"]


def test_a_quick_microphone_shows_listening_at_once(talkies, monkeypatch) -> None:
    start = talkies.recorder.start

    def quick(path, **options):
        start(path, **options)
        talkies.recorder.hear(sound(0.05))

    monkeypatch.setattr(talkies.recorder, "start", quick)
    talkies.handle({"command": "start", "mode": "dictation"})
    assert said(talkies) == ["Listening"] and talkies.cues == ["start", "mute"]


def test_a_slow_microphone_is_named_and_the_built_in_one_offered(talkies, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.05)
    talkies.handle({"command": "start", "mode": "dictation"})
    assert eventually(lambda: said(talkies)[-1] == "AirPods Pro")
    pill = pill_content(talkies.pills[-1])
    assert (pill.action, pill.control, pill.control_text) == (
        "use_builtin_mic",
        "chip",
        "Built-in",
    )
    path, restarted = talkies.active.path, []
    monkeypatch.setattr(
        talkies.active.clock, "restart", lambda: restarted.append(talkies.recorder.opened[-1])
    )
    assert talkies.handle({"command": "use_builtin_mic"})["ok"]
    assert talkies.recorder.opened == ["headset", "inside"] and talkies.active.path == path
    assert restarted == ["inside"]  # or History would say that sound is missing
    assert said(talkies)[-1] == "Opening MacBook Pro Microphone"
    assert not talkies.pills[-1]["action"]  # there is no third
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Listening")
    # For this recording only: the headset is still the one chosen, and tried next time.
    assert talkies.config.audio.microphone == "headset"
    talkies.handle({"command": "stop"})
    talkies.handle({"command": "start", "mode": "dictation"})
    assert talkies.recorder.opened == ["headset", "inside", "headset"]


def test_words_said_into_the_other_microphone_are_not_skipped(talkies) -> None:
    class Live:
        cancelled = False

        def cancel(self) -> None:
            self.cancelled = True

    talkies.handle({"command": "start", "mode": "dictation"})
    if talkies.active.live is not None:
        talkies.active.live.cancel()
    kept = talkies.active.live = Live()
    assert talkies.handle({"command": "use_builtin_mic"})["ok"]
    assert talkies.active.live is kept and not kept.cancelled  # it had read nothing yet
    talkies.active.hearing._microphone = "headset"  # slow once more, and silent this time
    talkies.recorder.hear(bytes(32000))
    assert talkies.handle({"command": "use_builtin_mic"})["ok"]
    # It had read a second of silence, and would go on from there in a file that begins again.
    assert talkies.active.live is None and kept.cancelled


def test_a_meetings_microphone_is_named_and_not_swapped(talkies, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.05)
    talkies.handle({"command": "record_meeting"})
    assert eventually(lambda: said(talkies)[-1] == "Opening AirPods Pro")
    assert not talkies.pills[-1]["action"]
    assert not talkies.handle({"command": "use_builtin_mic"})["ok"]
    assert talkies.recorder.opened == ["headset"]


def test_the_built_in_microphone_is_not_offered_for_itself(talkies, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.05)
    talkies.config.audio.microphone = "inside"
    talkies.handle({"command": "start", "mode": "dictation"})
    assert eventually(lambda: said(talkies)[-1] == "Opening MacBook Pro Microphone")
    assert not talkies.pills[-1]["action"]


def test_a_late_click_does_not_cut_a_microphone_that_has_opened(talkies) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Listening")
    assert not talkies.handle({"command": "use_builtin_mic"})["ok"]
    assert talkies.recorder.opened == ["headset"]
    assert talkies.active is not None


def test_a_built_in_microphone_that_fails_leaves_the_first_one_opening(talkies) -> None:
    from talkies.audio import AudioError

    talkies.handle({"command": "start", "mode": "dictation"})
    start = talkies.recorder.start

    def fails(path, **options):
        if talkies.recorder.config.microphone == "inside":
            raise AudioError("in use")
        start(path, **options)

    talkies.recorder.start = fails
    answer = talkies.handle({"command": "use_builtin_mic"})
    assert not answer["ok"] and "in use" in answer["error"]
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Listening")


def test_a_microphone_found_missing_late_gives_way_to_the_systems(talkies) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    path = talkies.active.path
    talkies.recorder.fail("AirPods Pro isn't connected")
    assert eventually(lambda: talkies.recorder.opened == ["headset", "default"])
    assert eventually(lambda: said(talkies)[-1] == "Opening the microphone")
    default = ("Using the system default microphone", "headset isn’t connected")
    assert eventually(lambda: default in talkies.notices)  # told just after it is opened
    talkies.recorder.hear(sound(0.3))  # long enough for a word
    assert eventually(lambda: said(talkies)[-1] == "Listening")
    assert talkies.active.path == path and talkies.config.audio.microphone == "headset"
    assert talkies.handle({"command": "stop"})["text"]


def test_a_microphone_that_is_there_and_fails_late_is_told_at_once(talkies, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.input_devices", lambda: [HEADSET, BUILT_IN])
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.fail("in use by another app")
    assert eventually(lambda: said(talkies)[-1] == "Microphone didn’t open")
    assert talkies.recorder.opened == ["headset"]
    assert talkies.pills[-1]["action"] == "use_builtin_mic"
    assert talkies.handle({"command": "use_builtin_mic"})["ok"]
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Listening")


def test_no_other_microphone_is_tried_when_the_user_said_no(talkies) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.refusal = "Talkies isn’t allowed to use the microphone."
    talkies.recorder.fail("not allowed")
    assert eventually(lambda: said(talkies)[-1] == "Microphone didn’t open")
    assert talkies.recorder.opened == ["headset"] and not talkies.pills[-1]["action"]


def test_a_key_let_go_as_the_microphone_fails_starts_no_other(talkies, monkeypatch) -> None:
    looking, stopped = threading.Event(), threading.Event()

    def gone(_microphone):
        looking.set()
        return stopped.wait(5)

    monkeypatch.setattr(talkies, "_microphone_gone", gone)
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.fail("not connected")
    assert looking.wait(5)
    talkies.handle({"command": "stop"})
    stopped.set()
    time.sleep(0.05)
    assert talkies.recorder.opened == ["headset"] and talkies.recorder.process is None


def test_the_silent_microphone_warning_keeps_the_other_one_on_offer(talkies, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.05)
    talkies.handle({"command": "start", "mode": "dictation"})
    assert eventually(lambda: talkies.pills[-1].get("action") == "use_builtin_mic")
    talkies.check_recording(now=time.time() + 5)
    assert talkies.pills[-1]["message"] == "Microphone is silent"
    assert talkies.pills[-1]["action"] == "use_builtin_mic"
    talkies.recorder.hear(sound(4.0))
    assert eventually(lambda: "start" in talkies.cues)
    talkies.check_recording(now=time.time() + 4)
    assert talkies.pills[-1]["message"] == "Listening"


def test_a_key_let_go_before_the_microphone_opened_is_told_so(talkies) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.handle({"command": "stop"})
    assert said(talkies)[-1] == "The microphone hadn’t opened yet"
    assert "Listening" not in said(talkies) and "mute" not in talkies.cues
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.hear(bytes(6400))  # opened as far as the system says, but still silent
    talkies.transcriber.transcribe = lambda _path: ("", {})
    answer = talkies.handle({"command": "stop"})
    assert "hadn’t opened yet" in talkies.store.get(answer["transcript_id"])["text"] or (
        "hadn’t opened yet" in str(answer)
    )


def test_a_dictation_made_a_note_while_it_opens_still_says_what_is_true(talkies) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.handle({"command": "record_note", "source": "hotkey"})
    assert said(talkies)[-1] == "Opening the microphone"
    talkies.recorder.hear(sound(0.05))
    assert eventually(lambda: said(talkies)[-1] == "Voice note")


def test_a_meeting_is_heard_from_either_side(talkies) -> None:
    talkies.handle({"command": "record_meeting"})
    assert said(talkies)[-1] == "Opening the microphone"
    call = np.frombuffer(sound(0.05), dtype="<i2")
    talkies.recorder.hear(np.stack([np.zeros_like(call), call], axis=1).tobytes())
    assert eventually(lambda: said(talkies)[-1] == "Meeting")
    assert talkies.cues == []


# ---- the last word ---------------------------------------------------------------------------


def _speaking(talkies, *, still: bool) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.recorder.hear(sound(0.6, 20) + sound(0.6) + (b"" if still else sound(0.4, 20)))
    assert eventually(lambda: said(talkies)[-1] == "Listening")


def test_the_key_let_go_on_the_last_syllable_keeps_it(talkies) -> None:
    _speaking(talkies, still=True)
    began = time.monotonic()
    answer = talkies.handle({"command": "stop"})
    assert 0.3 <= talkies.recorder.stopped - began < 1.5  # it went on talking: the longest wait
    row = talkies.store.get(answer["transcript_id"])
    timing = json.loads(row["metadata_json"])["timing"]
    assert timing["last_word"] >= 0.3 and timing["last_word"] + timing["audio"] <= timing["total"]
    restored = talkies.cues.index("restore")
    assert talkies.cues[restored:] == ["restore", "stop"]


@pytest.mark.parametrize(
    "still, request_", [(False, {}), (True, {"source": "limit"}), (True, {"command": "cancel"})]
)
def test_nothing_is_waited_for_without_a_word_to_finish(talkies, still, request_) -> None:
    _speaking(talkies, still=still)
    waited = []
    last_word = edges.last_word
    talkies_edges = "talkies.edges.last_word"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(talkies_edges, lambda *a, **k: waited.append(last_word(*a, **k)))
        talkies.handle({"command": "stop", **request_})
    assert sum(waited) == 0


def test_the_next_press_ends_the_wait(talkies, monkeypatch) -> None:
    class Keys:
        waiting = True

    _speaking(talkies, still=True)
    talkies.hotkeys = Keys()
    waited = []
    last_word = edges.last_word

    def patient(*args, **options):  # it would wait far longer than a busy computer dawdles
        waited.append(last_word(*args, **{**options, "longest": 5.0}))

    monkeypatch.setattr(edges, "last_word", patient)
    talkies.handle({"command": "stop"})
    assert waited and waited[0] < 2.5
