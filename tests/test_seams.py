"""The pieces of a dictation joined, without a full stop where the speaker only took a breath."""

from __future__ import annotations

import numpy as np
import pytest
from test_live import append, silence, tone, wav_header

from talkies.live import LiveTranscript
from talkies.seams import joined


@pytest.mark.parametrize(
    ("before", "after", "text"),
    [
        ("We moved it.", "because Sam is away.", "We moved it because Sam is away."),
        ("Send the report.", "to Priya, please.", "Send the report to Priya, please."),
        ("It works.", "and, I think, it’s fast.", "It works and, I think, it’s fast."),
        ("I called.", "it’s fine.", "I called it’s fine."),
        # A new sentence, by its capital.
        ("We moved it.", "Because Sam is away, we wait.", None),
        # Names that begin a sentence in small letters.
        ("The build is green.", "npm install works too.", None),
        ("I sold it.", "iPhone prices fell.", None),
        # The full stop is the word's own, or no full stop.
        ("Tea, coffee, etc.", "and some water.", None),
        ("He lives in the U.S.", "and likes it.", None),
        ("Ask Dr.", "or a nurse.", None),
        ("Wait..", "and see.", None),
        ("Is it done?", "and dusted?", None),
        ("It is done", "and dusted.", None),
        ("Vamos mañana.", "porque hoy llueve.", None),
    ],
)
def test_a_full_stop_goes_only_where_the_sentence_goes_on(before, after, text) -> None:
    assert joined([before, after], [1]) == (text or f"{before} {after}")


def test_only_where_pieces_meet() -> None:
    """Within a piece the model saw both sides of the full stop."""

    texts = ["It works.", "and it is fast.", "and it is small."]
    assert joined(texts, [2]) == "It works. and it is fast and it is small."
    assert joined(texts, []) == " ".join(texts)


def test_nothing_and_empty_pieces() -> None:
    assert joined([], []) == ""
    assert joined([" ", "Hello.", "", "and goodbye. "], [1, 3]) == "Hello and goodbye."


def test_live_transcription_says_where_its_pieces_begin(tmp_path) -> None:
    path = tmp_path / "note.wav"
    path.write_bytes(wav_header(1))
    said = iter([["One.", "Two."], [], ["Three."]])
    live = LiveTranscript(
        path, lambda _mono: [(0.0, 1.0, text) for text in next(said)], chunk_seconds=4
    )
    for _ in range(3):
        append(path, np.concatenate((tone(3.5), silence(0.5))))
        live.step()
    live.finish()
    assert [segment.text for segment in live.segments()] == ["One.", "Two.", "Three."]
    assert live.seams == [2]
