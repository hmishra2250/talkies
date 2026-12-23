"""A dictation's text from the whole recording, when that adds no wait worth noticing."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import nano, qwen, whole
from talkies.live import LiveTranscript


class Hears:
    """Says how many seconds it was given, in more words the more there were; ``slips`` gives
    the text for some lengths."""

    def __init__(self, **slips: str) -> None:
        self.given: list[float] = []
        self.slips = {float(key[1:]): text for key, text in slips.items()}

    def __call__(self, mono: np.ndarray) -> list[tuple[float, float, str]]:
        seconds = round(len(mono) / RATE, 1)
        self.given.append(seconds)
        text = self.slips.get(round(seconds), f"{seconds:g} seconds" + " more" * round(2 * seconds))
        return [(0.0, seconds, text)] if text else []


@pytest.fixture
def recording(tmp_path) -> Path:
    path = tmp_path / "dictation.wav"
    path.write_bytes(wav_header(1))
    return path


def dictated(path: Path, hears, expected, *seconds: float) -> whole.WholeTranscript:
    """A dictation of ``seconds``, each said and followed by a pause, polled after each."""

    live = whole.WholeTranscript(path, hears, expected)
    for each in seconds:
        append(path, np.concatenate((tone(each - 0.4), silence(0.4))))
        live.step()
    return live


def proportional(seconds: float) -> float:
    return 0.01 * seconds  # a fast computer


def text(live: LiveTranscript) -> list[str]:
    return [segment.text.split(" more")[0] for segment in live.finish()]


def test_the_whole_takes_the_place_of_the_pieces_and_of_the_last_one(recording) -> None:
    hears = Hears()
    live = dictated(recording, hears, proportional, 12, 6)
    assert text(live) == ["18 seconds"]
    assert live.way == "whole" and live.seams == []
    # The last piece alone was never transcribed: the whole costs only what it adds to that.
    assert len(hears.given) == 2 and hears.given[-1] == 18.0


def test_a_short_dictation_is_one_piece_and_transcribed_once(recording) -> None:
    hears = Hears()
    live = dictated(recording, hears, proportional, 6)
    assert text(live) == ["6 seconds"]
    assert hears.given == [6.0] and live.way == "pieces"


@pytest.mark.parametrize(
    ("each", "way"),
    [(0.024, "whole"), (0.028, "pieces")],  # 12 s more to hear: 0.29 s, 0.34 s
)
def test_the_budget_is_on_the_wait_it_adds(recording, each, way) -> None:
    hears = Hears()
    live = dictated(recording, hears, lambda seconds: each * seconds, 12, 6)
    said = text(live)
    assert live.way == way
    assert len(said) == (1 if way == "whole" else 2)


def test_without_an_idea_of_the_time_the_pieces_are_used(recording) -> None:
    hears = Hears()
    live = dictated(recording, hears, lambda _seconds: None, 12, 6)
    assert len(text(live)) == 2 and live.way == "pieces"


def test_nothing_said_since_the_last_piece_counts_as_no_wait(recording) -> None:
    """Then the whole has to fit the budget by itself."""

    asked: list[float] = []

    def expected(seconds: float) -> float:
        asked.append(round(seconds, 1))
        return whole.BUDGET + 0.1

    live = dictated(recording, Hears(), expected, 12)
    append(recording, silence(2))
    text(live)
    assert asked == [14.0] and live.way == "pieces"


@pytest.mark.parametrize("instead", ["", "Only three words."])
def test_a_whole_that_lost_words_is_not_used(recording, instead) -> None:
    said = " ".join(["word"] * 10)
    hears = Hears(_12=said, _18=instead)
    live = dictated(recording, hears, proportional, 12.2, 5.8)
    assert len(text(live)) == 2 and live.way == "pieces"


def says(*by_length: tuple[float, int, float]):
    """A transcriber that finds, in audio up to so many seconds long, so many words up to an
    end."""

    def hears(mono: np.ndarray) -> list[tuple[float, float, str]]:
        seconds = len(mono) / RATE
        words, end = next((n, end) for upto, n, end in by_length if seconds <= upto)
        return [(0.0, end, " ".join(["word"] * words))]

    return hears


@pytest.mark.parametrize(
    ("words", "end", "way"),
    [
        (45, 17.6, "whole"),
        (30, 17.6, "pieces"),  # only as many as the first 12 s had
        (44, 15.0, "pieces"),  # enough, but the last 2.6 s of sound have none
    ],
)
def test_a_whole_without_its_last_sentence_is_not_used(recording, words, end, way) -> None:
    live = dictated(
        recording, says((7, 15, 5.6), (13, 30, 11.6), (20, words, end)), proportional, 12, 6
    )
    live.finish()
    assert live.way == way


def test_a_long_silence_at_the_end_is_not_expected_to_have_words(recording) -> None:
    live = dictated(recording, says((13, 30, 11.6), (30, 32, 13.0)), proportional, 12)
    append(recording, np.concatenate((tone(1), silence(5))))
    live.finish()
    assert live.way == "whole"


def test_a_whole_that_fails_leaves_the_pieces(recording) -> None:
    def hears(mono: np.ndarray) -> list[tuple[float, float, str]]:
        if len(mono) > 15 * RATE:
            raise RuntimeError("out of memory")
        return [(0.0, 1.0, "a piece")]

    live = dictated(recording, hears, proportional, 12, 6)
    assert text(live) == ["a piece", "a piece"]
    assert live.healthy and live.way == "pieces"


def test_a_transcription_that_broke_is_still_done_from_the_file(recording) -> None:
    live = whole.WholeTranscript(recording, Hears(), proportional)
    live.error = "no GPU"
    live.finish()
    assert not live.healthy


def test_the_log_says_which_way_and_how_long_and_no_words(recording, caplog) -> None:
    caplog.set_level(logging.INFO, logger="talkies.whole")
    dictated(recording, Hears(_18="Secret plans."), proportional, 12, 6).finish()
    assert "18.0 s" in caplog.text and "whole" in caplog.text
    assert "Secret" not in caplog.text


# ---- how long it should take -----------------------------------------------------------------


def engine(model: str = "small.en", loaded: bool = True, backend: str = "cuda") -> SimpleNamespace:
    return SimpleNamespace(
        config=SimpleNamespace(model=model),
        loaded=loaded,
        backend=backend,
        transcribe_samples=lambda _mono: [],
    )


def test_the_slowest_of_the_last_few_passes_is_what_to_expect() -> None:
    pace, one = whole.Pace(), engine()
    assert pace.expected(one, 10) is None
    pace.note(one, 12, 9.0)  # long ago
    for took in (0.2, 0.4, 0.3):
        pace.note(one, 12, took)
    assert pace.expected(one, 12) == pytest.approx(0.4)
    assert pace.expected(one, 24) == pytest.approx(0.4 * 32 / 20)


def test_another_model_or_processor_starts_afresh() -> None:
    pace = whole.Pace()
    pace.note(engine(), 12, 0.2)
    assert pace.expected(engine("large-v3"), 12) is None
    assert pace.expected(engine(backend="cpu"), 12) is None  # its GPU failed, say
    pace.note(engine(backend="cpu"), 12, 3.0)
    assert pace.expected(engine(), 12) is None


def test_a_pass_that_loads_the_model_says_nothing_about_the_next() -> None:
    pace, cold = whole.Pace(), engine(loaded=False)
    pace.timed(cold)(np.zeros(RATE))
    assert pace.expected(cold, 12) is None
    cold.loaded = True
    pace.timed(cold)(np.zeros(RATE))
    assert pace.expected(cold, 12) is not None


# ---- through the service ---------------------------------------------------------------------


class Loud(FakeRecorder):
    def start(self, path: Path, **_options) -> None:
        super().start(path)
        path.write_bytes(wav_header(1))
        append(path, tone(18))


class Speaks(FakeTranscriber):
    def __init__(self, model: str) -> None:
        self.config = SimpleNamespace(model=model)

    def transcribe_samples(self, mono):
        seconds = len(mono) / RATE
        return [(0.0, seconds, "whole" if seconds > 15 else "start" if seconds > 9 else "end")]


def _started(tmp_path, monkeypatch, *, model="small.en", mode="dictation", way="whole"):
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance = service(tmp_path, monkeypatch)
    instance.recorder, instance.transcriber = Loud(), Speaks(model)
    monkeypatch.setattr(instance, "_meeting_engine", lambda: (instance.transcriber, None))
    instance.config.behavior.dictation_text = way
    instance.handle({"command": "start", "mode": mode})
    return instance


@pytest.mark.parametrize(("way", "pasted"), [("pieces", "start end"), ("whole", "whole")])
def test_the_setting_decides(tmp_path, monkeypatch, way, pasted) -> None:
    instance = _started(tmp_path, monkeypatch, way=way)
    instance.active.live.step()
    finished = instance.handle({"command": "stop"})
    assert instance.injector.value.lower() == pasted
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata.get("way") == ("whole" if way == "whole" else None)


def test_it_is_off_unless_chosen() -> None:
    from talkies.config import Config

    assert Config().behavior.dictation_text == "pieces"


@pytest.mark.parametrize(
    ("model", "mode"),
    [(nano.MODEL, "dictation"), (qwen.MODEL, "dictation"), ("", "dictation")]
    + [("small.en", "note"), ("small.en", "meeting")],
)
def test_other_models_notes_and_meetings_are_as_they_were(
    tmp_path, monkeypatch, model, mode
) -> None:
    instance = _started(tmp_path, monkeypatch, model=model, mode=mode)
    try:
        assert type(instance.active.live) is LiveTranscript
    finally:
        instance.handle({"command": "cancel"})
