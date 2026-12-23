"""When each word was said, handed to the window for the one recording being listened to."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_service import service

from talkies import word_times
from talkies.dashboard import _DashboardContext


def test_times_are_steps_of_a_hundredth_of_a_second_from_the_line_on() -> None:
    lines = [
        {"start": 1.0, "end": 2.0, "text": "Good morning all", "words": [1.0, 1.31, 1.53]},
        {"start": 3.0, "end": 4.0, "text": "Yes", "words": [3.02]},
    ]
    assert word_times.for_window({"segments": lines}) == ["0 31 22", "2"]


def test_a_line_whose_words_do_not_match_its_times_has_none() -> None:
    lines = [
        {"start": 1.0, "end": 2.0, "text": "Good morning", "words": [1.0]},  # a word was replaced
        {"start": 3.0, "end": 4.0, "text": "Yes"},  # an older recording
        {"start": 5.0, "end": 6.0, "text": "Two words", "words": "broken"},
    ]
    assert word_times.for_window({"segments": lines}) == [None, None, None]
    assert word_times.for_window({}) == []


def test_the_window_asks_for_one_recording_and_gets_a_line_for_each_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    line = {"start": 0.0, "end": 1.0, "text": "Hello there", "speaker": "you"}
    transcript_id = instance.store.save(
        mode="meeting",
        text="Hello there Bye",
        audio_path=None,
        note_path=None,
        status="saved",
        duration_seconds=1.0,
        metadata={"segments": [{**line, "words": [0.0, 0.4]}, {**line, "text": "Bye"}]},
    )
    context = _DashboardContext.from_target(instance)
    assert context.word_times(transcript_id) == ["0 40", None]
    # The item itself still comes without them.
    assert "words" not in context.get(transcript_id)["metadata"]["segments"][0]
