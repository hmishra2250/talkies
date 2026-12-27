"""Long audio reaches the recognizer whole: the voice detector chooses where to cut, never
what to keep (Run 2 found whispered dictations losing over half their audio)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from talkies import parakeet
from talkies.config import TranscriptionConfig

RATE = 16000


def quiet_speech(seconds: float, *, level: float = 0.012, seed: int = 7) -> np.ndarray:
    """Whisper-like audio: noise shaped into syllables (about 4 a second) and words, with short
    pauses, at a whisper's level. Silero hears little or none of it as speech."""

    rng = np.random.default_rng(seed)
    count = int(seconds * RATE)
    noise = rng.standard_normal(count).astype(np.float32)
    # a rough voiceless-speech band: the difference of two smoothings
    smooth = np.convolve(noise, np.ones(3) / 3, mode="same")
    band = smooth - np.convolve(noise, np.ones(40) / 40, mode="same")
    t = np.arange(count) / RATE
    syllables = 0.5 * (1 - np.cos(2 * np.pi * 4.1 * t))
    words = (np.sin(2 * np.pi * 0.37 * t) + np.sin(2 * np.pi * 0.23 * t + 1.0)) > -1.2
    floor = 0.0005 * rng.standard_normal(count).astype(np.float32)  # room tone
    signal = band * syllables * words
    signal *= level / max(1e-9, float(np.sqrt((signal**2).mean())))
    return (signal + floor).astype(np.float32)


def fed_coverage(samples: np.ndarray, fed: list[tuple[int, int]]) -> float:
    """The share of the non-silent quarter seconds of ``samples`` that some piece given to
    the recognizer holds in full."""

    window = RATE // 4
    count = len(samples) // window
    blocks = samples[: count * window].reshape(count, window).astype(np.float64)
    loud = np.sqrt((blocks**2).mean(axis=1)) >= 0.004  # live.SILENCE_RMS
    held = np.zeros(len(samples), dtype=bool)
    for start, end in fed:
        held[start:end] = True
    whole = held[: count * window].reshape(count, window).all(axis=1)
    return float((whole & loud).sum() / max(1, loud.sum()))


def recording_transcriber(monkeypatch, samples: np.ndarray, fed: list[tuple[int, int]]):
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = object()
    base = samples.__array_interface__["data"][0]

    def recognise(piece, **_options):
        start = (piece.__array_interface__["data"][0] - base) // piece.itemsize
        fed.append((start, start + len(piece)))
        return [(0.0, len(piece) / RATE, "words", None)]

    monkeypatch.setattr(transcriber, "_recognise", recognise)
    return transcriber


@pytest.mark.parametrize("seconds", [60.0, 141.5])
def test_quiet_speech_in_long_audio_all_reaches_the_model(monkeypatch, seconds) -> None:
    samples = quiet_speech(seconds)
    fed: list[tuple[int, int]] = []
    transcriber = recording_transcriber(monkeypatch, samples, fed)
    transcriber.transcribe_samples(samples)
    assert fed_coverage(samples, fed) == 1.0
    assert all(end - start <= 25 * RATE for start, end in fed)


def test_short_audio_is_one_piece_as_before() -> None:
    from talkies import chunks

    samples = quiet_speech(25.0)
    assert chunks.plan(samples) == [chunks.Piece(0, len(samples), 0.0, math.inf)]
    found = [(0.0, 2.0, "Ship it.", [0.0, 0.8])]
    assert chunks.join(chunks.plan(samples), [found]) == found


def test_pieces_cover_all_the_audio_and_stay_under_25_seconds() -> None:
    from talkies import chunks

    for seconds in (25.1, 49.0, 60.0, 141.5, 600.0):
        samples = quiet_speech(seconds, seed=int(seconds))
        pieces = chunks.plan(samples)
        assert pieces[0].start == 0 and pieces[-1].end == len(samples)
        for before, after in zip(pieces, pieces[1:], strict=False):
            assert after.start <= before.end  # no gap between them
            assert before.keep_to == after.keep_from
            assert after.start / RATE <= after.keep_from <= before.end / RATE
        assert all(piece.end - piece.start <= 25 * RATE for piece in pieces)


def test_a_cut_falls_in_a_pause_and_needs_no_overlap() -> None:
    from talkies import chunks

    rng = np.random.default_rng(4)
    speech = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    speech[int(21.0 * RATE) : int(21.6 * RATE)] *= 0.01  # the one pause, between 19 and 24 s
    pieces = chunks.plan(speech)
    assert len(pieces) == 2 and not pieces[0].overlaps
    assert 21.0 <= pieces[0].keep_to <= 21.6
    assert pieces[0].end == pieces[1].start


def test_the_speech_models_process_can_be_asked_where_there_is_speech(monkeypatch) -> None:
    """The voice detector is then not loaded here, and its answer chooses the cut."""

    from talkies import chunks

    monkeypatch.setattr(chunks, "speech_chances", lambda _: pytest.fail("loaded here"))
    asked = []

    def chances(region):
        asked.append(len(region) / RATE)
        frames = np.ones(-(-len(region) // chunks.FRAME))
        frames[60:80] = 0.0  # 1.9 to 2.6 s into what it is asked about: the only place unspoken
        return frames

    rng = np.random.default_rng(3)
    steady = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    first, _second = chunks.plan(steady, chances=chances)
    begins = 25.0 - asked[0]
    assert len(asked) == 1 and asked[0] < 6.5  # only where a cut is looked for
    assert begins + 1.9 < first.keep_to < begins + 2.6


def test_a_stretch_heard_again_is_cut_by_the_same_voice_detector(monkeypatch) -> None:
    """Not only the recording's own cuts: a hole over 12.5 s goes in pieces too."""

    from talkies import chunks

    monkeypatch.setattr(chunks, "speech_chances", lambda _: pytest.fail("loaded here"))
    asked = []

    def chances(region):
        asked.append(len(region))
        return np.zeros(-(-len(region) // chunks.FRAME))

    steady = (0.05 * np.random.default_rng(3).standard_normal(40 * RATE)).astype(np.float32)
    cuts = len(chunks.plan(steady, chances=chances)) - 1
    assert len(asked) == cuts == 1
    asked.clear()
    timed = iter([True, True, True])  # ... and once more when the model gives no times after all

    def recognise(_audio, _careful):
        return [(0.0, 1.0, "two words", [0.2, 0.6])]

    assert chunks.hear(steady, recognise, lambda: next(timed, False), chances=chances)
    assert len(asked) > 2 * cuts


def test_without_a_pause_pieces_overlap_by_a_second() -> None:
    from talkies import chunks

    rng = np.random.default_rng(3)
    steady = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)  # no pause anywhere
    first, second = chunks.plan(steady)
    assert first.overlaps and second.overlaps
    assert first.end - second.start == 2 * RATE
    assert first.end / RATE - first.keep_to == pytest.approx(1.0)


def fake_recognizer(words: list[tuple[float, float, str]], jitter: float = 0.04):
    """Hears the words wholly inside a piece (each start a little off), a word cut by the
    piece's start or end as a fragment, and sometimes invents one after a word cut at the end
    (as Parakeet did before the trailing silence)."""

    rng = np.random.default_rng(11)

    def recognise(begin: float, end: float) -> list[tuple]:
        heard, times = [], []
        for start, stop, text in words:
            if start >= begin and stop <= end:
                heard.append(text)
            elif start < end and stop > begin:
                heard.append(text[: max(1, len(text) // 2)] + "-")  # a fragment
            else:
                continue
            times.append(round(max(0.0, start - begin + rng.uniform(-jitter, jitter)), 2))
        if heard and heard[-1].endswith("-"):
            heard.append("because")
            times.append(times[-1] + 0.2)
        if not heard:
            return []
        return [(times[0], end - begin, " ".join(heard), times)]

    return recognise


def spoken(seconds: float, *, gap: float = 0.08, seed: int = 5) -> list[tuple[float, float, str]]:
    """Words back to back (no pauses), 0.2 to 0.6 s each."""

    rng = np.random.default_rng(seed)
    vocabulary = ["the", "a", "ship", "it", "on", "friday", "then", "we", "test", "merge"]
    words, time, number = [], 0.3, 0
    while time < seconds - 1:
        length = float(rng.uniform(0.2, 0.6))
        words.append((time, time + length, f"{vocabulary[number % len(vocabulary)]}{number}"))
        time += length + gap
        number += 1
    return words


@pytest.mark.parametrize("seconds", [40.0, 75.0, 180.0])
def test_words_at_seams_are_neither_doubled_nor_lost(monkeypatch, seconds) -> None:
    from talkies import chunks

    words = spoken(seconds)
    rng = np.random.default_rng(2)
    samples = (0.05 * rng.standard_normal(int(seconds * RATE))).astype(np.float32)  # no pauses
    hear = fake_recognizer(words)
    pieces = chunks.plan(samples)
    assert len(pieces) > 1 and all(piece.overlaps for piece in pieces)
    results = []
    for piece in pieces:
        offset = piece.start / RATE
        found = hear(offset, piece.end / RATE)
        results.append(
            [(offset + s, offset + e, t, [offset + w for w in times]) for s, e, t, times in found]
        )
    joined = chunks.join(pieces, results)
    text = " ".join(result[2] for result in joined).split()
    assert text == [word for _start, _stop, word in words]
    starts = [time for result in joined for time in result[3]]
    assert starts == sorted(starts)


def test_a_word_said_twice_across_a_seam_is_kept_twice() -> None:
    from talkies import chunks

    pieces = [chunks.Piece(0, 26 * RATE, 0.0, 25.0), chunks.Piece(24 * RATE, 40 * RATE, 25.0, 99)]
    left = [(20.0, 26.0, "go go now", [24.4, 24.8, 25.5])]
    right = [(24.0, 30.0, "go now later", [24.85, 25.52, 26.5])]
    joined = chunks.join(pieces, [left, right])
    assert " ".join(r[2] for r in joined) == "go go now later"


def test_a_word_said_again_across_a_pause_is_kept() -> None:
    from talkies import chunks

    # The first cut ran on past its cut; the second is in a pause, where the pieces only meet.
    pieces = [
        chunks.Piece(0, 21 * RATE, 0.0, 20.0),
        chunks.Piece(19 * RATE, 40 * RATE, 20.0, 40.0),
        chunks.Piece(40 * RATE, 60 * RATE, 40.0, math.inf),
    ]
    middle = [(30.0, 39.9, "go", [39.8])]
    last = [(40.0, 41.0, "go on", [40.1, 40.5])]
    joined = chunks.join(pieces, [[], middle, last])
    assert " ".join(r[2] for r in joined) == "go go on"


def test_a_loud_stretch_without_words_is_a_hole() -> None:
    from talkies import chunks

    rng = np.random.default_rng(9)
    speech = (0.05 * rng.standard_normal(30 * RATE)).astype(np.float32)
    speech[20 * RATE : 27 * RATE] *= 0.02  # a 7 s pause, quiet
    words = [(0.0, 10.0, "one two three", [1.0, 2.0, 9.0])]
    # 2 to 9 s and 9 to 30 s have no word (the 7 s pause between 20 and 27 s is quiet): the
    # words to take there, short of those already heard either side, with a little padding
    assert chunks.holes(speech, 0.0, 30.0, words) == [(2.3, 8.7), (9.3, 20.3), (26.7, 30.0)]
    times = [1.0, 3.5, 6.0, 8.5, 11.0, 13.5, 16.0, 18.5, 27.5]
    quiet = [(0.0, 30.0, " ".join(["w"] * len(times)), times)]
    assert chunks.holes(speech, 0.0, 30.0, quiet) == []
    # Nothing heard at all: wherever it is loud.
    assert chunks.holes(speech, 0.0, 30.0, []) == [(0.0, 20.3), (26.7, 30.0)]
    assert chunks.holes(np.zeros(30 * RATE, dtype=np.float32), 0.0, 30.0, []) == []
    # Without word times nothing can be said.
    assert chunks.holes(speech, 0.0, 30.0, [(0.0, 30.0, "words", None)]) == []


def test_a_piece_left_without_words_is_transcribed_again_in_halves(monkeypatch) -> None:
    rng = np.random.default_rng(1)
    samples = (0.05 * rng.standard_normal(50 * RATE)).astype(np.float32)
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = object()
    lengths = []

    def recognise(piece, **_options):
        seconds = len(piece) / RATE
        lengths.append(round(seconds))
        if seconds > 20:  # a long piece: nothing, as Parakeet now and then does
            return [(0.0, seconds, "", None)]
        return [(0.0, seconds, f"said {len(lengths)}", [0.5, 1.0])]

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)  # word times: pieces can overlap
    monkeypatch.setattr(parakeet, "_release_memory", lambda: None)  # fake recognizer has no GPU
    monkeypatch.setattr(transcriber, "_recognise", recognise)
    found = transcriber.transcribe_words(samples)
    # Both pieces came back empty, and each was transcribed again in pieces half as long.
    assert sum(length > 20 for length in lengths) == 2
    assert len(lengths) > 2 and max(length for length in lengths if length <= 20) <= 14
    starts = [word for _s, _e, _text, words in found for word in words]
    assert starts == sorted(starts) and starts[0] < 1.0 and starts[-1] > 40.0


def test_a_word_at_the_very_end_is_no_trouble() -> None:
    from talkies import chunks

    speech = np.full(10 * RATE, 0.05, dtype=np.float32)
    assert chunks.holes(speech, 0.0, 10.0, [(0.0, 10.0, "a b", [0.5, 9.9])]) == [(0.8, 9.6)]


# Found in review -----------------------------------------------------------------------------


def test_words_found_inside_a_line_go_between_its_words() -> None:
    from talkies import chunks

    pieces = chunks.split_at([(0.0, 12.0, "one ten", [1.0, 10.0])], [4.0])
    joined = sorted(pieces + [(4.0, 5.0, "four", [4.0])], key=lambda r: r[3][0])
    assert " ".join(r[2] for r in joined) == "one four ten"
    assert chunks.within([(0.0, 12.0, "one four ten", [1.0, 4.0, 10.0])], 3.0, 9.0) == [
        (4.0, 10.0, "four", [4.0])
    ]


def test_a_word_said_twice_at_the_cut_is_kept_twice() -> None:
    from talkies import chunks

    pieces = [chunks.Piece(0, 21 * RATE, 0.0, 20.0), chunks.Piece(19 * RATE, 40 * RATE, 20.0, 99)]
    both = [(19.0, 21.0, "go go", [19.875, 20.125])]
    assert " ".join(r[2] for r in chunks.join(pieces, [both, both])) == "go go"


def test_a_word_only_one_piece_heard_near_the_cut_is_kept() -> None:
    from talkies import chunks

    pieces = [chunks.Piece(0, 21 * RATE, 0.0, 20.0), chunks.Piece(19 * RATE, 40 * RATE, 20.0, 99)]
    words = [(19.0, 21.0, "only copy", [19.5, 20.5])]
    assert " ".join(r[2] for r in chunks.join(pieces, [[], words])) == "only copy"
    assert " ".join(r[2] for r in chunks.join(pieces, [words, []])) == "only copy"


def test_without_word_times_pieces_only_meet(monkeypatch) -> None:
    from talkies import chunks

    rng = np.random.default_rng(3)
    steady = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    first, second = chunks.plan(steady, overlap=False)
    assert first.end == second.start and not first.overlaps
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = object()  # an onnx-asr without with_timestamps
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    fed = []

    def recognise(piece, **_options):
        fed.append(len(piece))
        return [(0.0, len(piece) / RATE, f"part {len(fed)}", None)]

    monkeypatch.setattr(transcriber, "_recognise", recognise)
    assert [text for _s, _e, text in transcriber.transcribe_samples(steady)] == ["part 1", "part 2"]
    assert sum(fed) == len(steady)


def test_a_pause_in_the_last_second_is_used() -> None:
    from talkies import chunks

    rng = np.random.default_rng(6)
    speech = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    speech[int(24.3 * RATE) : int(24.95 * RATE)] *= 0.01
    first = chunks.plan(speech)[0]
    assert not first.overlaps and 24.3 <= first.keep_to <= 24.95


def _seam_text(left: list, right: list) -> str:
    from talkies import chunks

    pieces = [chunks.Piece(0, 21 * RATE, 0.0, 20.0), chunks.Piece(19 * RATE, 40 * RATE, 20.0, 99)]
    return " ".join(r[2] for r in chunks.join(pieces, [left, right]))


def test_a_shared_word_does_not_cost_a_word_only_one_piece_heard() -> None:
    left = [(19.0, 21.0, "pay now", [19.6, 19.9])]
    right = [(19.0, 22.0, "pay cash", [19.62, 21.1])]
    assert _seam_text(left, right) == "pay now cash"


def test_a_word_said_twice_with_times_a_little_apart_is_kept_twice() -> None:
    left = [(19.0, 21.0, "go go", [19.85, 20.10])]
    right = [(19.0, 21.0, "go go", [20.00, 20.25])]
    assert _seam_text(left, right) == "go go"


def test_a_word_heard_differently_by_each_piece_is_kept_once() -> None:
    # The same moment heard as two words: the piece whose side of the cut it is on wins.
    left = [(18.0, 21.0, "said now", [18.5, 19.9])]
    right = [(19.0, 22.0, "know then", [19.95, 21.0])]
    assert _seam_text(left, right) == "said now then"
    left = [(18.0, 21.0, "said now", [18.5, 20.2])]
    right = [(19.0, 22.0, "know then", [20.25, 21.0])]
    assert _seam_text(left, right) == "said know then"


def test_silence_in_a_long_recording_is_not_transcribed() -> None:
    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = object()
    fed = []
    transcriber._recognise = lambda piece, **_o: fed.append(len(piece)) or []
    assert transcriber.transcribe_samples(np.zeros(50 * RATE, dtype=np.float32)) == []
    assert fed == []


def test_when_word_times_fail_the_pieces_only_meet(monkeypatch) -> None:
    rng = np.random.default_rng(3)
    steady = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)

    class Model:  # an onnx-asr whose word times raise
        def with_timestamps(self):
            raise RuntimeError("no timestamps")

        def recognize(self, samples, sample_rate):
            return f"heard {len(samples)}"

    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = Model()
    texts = [text for _s, _e, text in transcriber.transcribe_samples(steady)]
    tail = parakeet.TRAILING_SILENCE
    assert sum(int(text.split()[1]) - tail for text in texts) == len(steady)


def test_a_repeated_word_is_paired_by_time_not_only_by_text() -> None:
    left = [(19.0, 21.0, "go go", [19.25, 19.95])]
    right = [(19.0, 21.0, "go", [20.02])]
    assert _seam_text(left, right) == "go go"


def test_a_word_after_a_shared_word_is_kept() -> None:
    left = [(19.0, 21.0, "pay", [19.6])]
    right = [(19.0, 22.0, "pay now", [19.6, 19.85])]
    assert _seam_text(left, right) == "pay now"


def test_words_start_after_a_space_token() -> None:
    from types import SimpleNamespace

    tokens = [SimpleNamespace(text=t, start=s) for t, s in [("we", 0.1), (" ", 0.3), ("5", 0.4)]]
    assert parakeet._word_starts(tokens) == [0.1, 0.4]


def test_when_word_times_fail_on_a_retry_the_pieces_only_meet(monkeypatch) -> None:
    from types import SimpleNamespace

    rng = np.random.default_rng(3)
    steady = (0.05 * rng.standard_normal(40 * RATE)).astype(np.float32)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    asked = []

    class Model:  # word times: nothing heard the first time, then they fail
        def with_timestamps(self):
            asked.append(1)
            if len(asked) > 1:
                raise RuntimeError("no timestamps")
            return SimpleNamespace(
                recognize=lambda *_a, **_k: SimpleNamespace(text="", tokens=[], timestamps=[])
            )

        def recognize(self, samples, sample_rate):
            return f"heard {len(samples)}"

    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = Model()
    texts = [text for _s, _e, text in transcriber.transcribe_samples(steady)]
    tail = parakeet.TRAILING_SILENCE
    assert len(asked) == 2 and transcriber._untimed
    assert sum(int(text.split()[1]) - tail for text in texts) == len(steady)


def test_a_word_both_heard_is_kept_even_beside_words_only_one_heard() -> None:
    left = [(19.0, 21.0, "we go", [19.84, 20.0])]
    right = [(19.0, 21.0, "go now", [20.0, 20.16])]
    assert _seam_text(left, right) == "we go now"


def test_a_repeated_word_is_paired_with_the_copy_at_its_time() -> None:
    from talkies import chunks

    pieces = [chunks.Piece(0, 21 * RATE, 0.0, 20.0), chunks.Piece(19 * RATE, 40 * RATE, 20.0, 99)]
    left = [(19.0, 21.0, "go go", [19.95, 20.15])]
    right = [(19.0, 21.0, "go", [19.95])]
    words = [w for r in chunks.join(pieces, [left, right]) for w in r[3]]
    assert words == [19.95, 20.15]


def test_one_word_heard_as_two_is_kept_once() -> None:
    left = [(19.0, 21.0, "ice-cream", [19.6])]
    right = [(19.0, 21.0, "ice cream", [19.6, 19.95])]
    assert _seam_text(left, right) in ("ice-cream", "ice cream")


def test_without_word_times_nothing_is_transcribed_again_forever(monkeypatch) -> None:
    steady = np.full(40 * RATE, 0.05, dtype=np.float32)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)

    class Model:
        def with_timestamps(self):
            raise RuntimeError("no timestamps")

        def recognize(self, samples, sample_rate):
            return ""

    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = Model()
    assert transcriber.transcribe_samples(steady) == []


def test_two_words_for_one_must_be_words_said_close_together() -> None:
    assert _seam_text([(19.0, 21.0, "maybe", [19.5])], [(19.0, 22.0, "may be", [19.5, 20.8])]) in (
        "maybe be",
        "may be",
    )
    assert _seam_text([(19.0, 21.0, "five", [19.9])], [(19.0, 21.0, "five +", [19.9, 20.1])]) == (
        "five +"
    )


def test_text_without_token_times_counts_as_no_word_times(monkeypatch) -> None:
    from types import SimpleNamespace

    steady = np.full(40 * RATE, 0.05, dtype=np.float32)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)

    class Model:
        def with_timestamps(self):
            return SimpleNamespace(
                recognize=lambda *_a, **_k: SimpleNamespace(text="hello", tokens=[], timestamps=[])
            )

        def recognize(self, samples, sample_rate):
            return "hello"

    transcriber = parakeet.ParakeetTranscriber(TranscriptionConfig(model="parakeet-tdt-0.6b-v3"))
    transcriber._model = Model()
    found = transcriber.transcribe_samples(steady)
    assert transcriber._untimed and len(found) == 2  # one "hello" per piece, pieces only meeting


def test_quieter_second_voice_in_a_gap_is_checked_but_background_is_left_alone() -> None:
    from talkies import chunks

    samples = np.full(12 * RATE, 0.09, dtype=np.float32)
    samples[int(4.75 * RATE) : 6 * RATE] = 0
    samples[6 * RATE :] = 0.014
    words = [(0.0, 4.8, "the louder voice", [0.2, 2.0, 4.2])]
    assert chunks.holes(samples, 0, 12, words, chances=lambda _: np.ones(256)) == [(5.7, 12)]
    assert not chunks.holes(samples, 0, 12, words, chances=lambda _: np.zeros(256))
    assert not chunks.holes(samples, 0, 12, words, chances=lambda _: 1 / 0)
    samples[6 * RATE :] = 0
    assert not chunks.holes(samples, 0, 12, words, chances=lambda _: np.ones(256))


@pytest.mark.parametrize(
    ("identifier", "letters"),
    [
        ("JX-3578-65", "dash three five seven eight dash six five"),
        ("P-E-R-R-Y.", "E R R Y."),
        ("3885728", "8 5 7 2 8"),
    ],
)
def test_recovery_inside_a_spelled_code_only_skips_a_matching_spelling(identifier, letters) -> None:
    from talkies import chunks

    words = [(0.0, 9.0, f"Code {identifier} today", [0.0, 1.0, 6.0])]
    assert chunks._repeats_code(words, [(1.5, 5.8, letters, None)])
    assert not chunks._repeats_code(words, [(1.5, 5.8, letters + " is wrong", None)])
    assert not chunks._repeats_code(words, [(6.3, 10.0, letters, None)])
    assert not chunks._repeats_code(words, [(1.5, 5.8, "five six seven nine", None)])


@pytest.mark.parametrize(
    ("identifier", "spelling"),
    [
        ("ZX-820-Z", "X dash eight two O dash Z."),
        ("527-550-0184", "two seven dash five five oh dash zero one eight four"),
        ("ABC-7281D", "BC-7281D."),
    ],
)
def test_retried_code_uses_last_word_start_and_zero_variants(identifier, spelling) -> None:
    from talkies import chunks

    words = [(0.0, 9.0, f"Code {identifier} today", [0.0, 1.0, 6.0])]
    times = np.linspace(1.6, 5.7, len(spelling.split())).tolist()
    # Segment ends include decoder padding. Its last token still starts inside the code.
    retried = [(1.6, 6.5, spelling, times)]
    assert chunks._repeats_code(words, retried)
    assert not chunks._repeats_code(words, [(6.4, 11, spelling, [t + 5 for t in times])])
    assert not chunks._repeats_code(words, [(1.6, 6.5, spelling + " is incorrect", None)])
    assert not chunks._repeats_code(words, [(1.6, 6.5, "AB-9148F.", times[:1])])


def test_subword_starts_cover_long_identifiers_without_hiding_real_skipped_speech():
    from talkies import chunks
    from talkies.parakeet import _Token, _word_starts

    # A single spoken identifier occupies six seconds. Word timing still needs
    # exactly one entry per word for seeking and aligning overlapping pieces.
    samples = np.full(32 * RATE, 0.08, dtype=np.float32)
    tokens = [_Token(" AZ", 0), _Token("-", 0.1), _Token("239", 2), _Token("016", 4)]
    times = _word_starts([*tokens, _Token(" next", 6)])
    assert times == [0, 6]
    found = chunks._from(20, [(0, 7, "AZ-239016 next", times)])
    assert found[0][3] == [20, 26]
    assert chunks.holes(samples, 20, 27, found) == []
    assert chunks.holes(samples, 20, 32, found) == [(26.3, 32)]


def test_delayed_punctuation_does_not_count_as_heard_speech():
    from talkies import chunks
    from talkies.parakeet import _Token, _word_starts

    samples = np.full(6 * RATE, 0.08, dtype=np.float32)
    times = _word_starts([_Token(" Yes", 0), _Token(".", 3), _Token(" no", 5.5)])
    assert chunks.holes(samples, 0, 6, [(0, 6, "Yes. no", times)]) == [(0.3, 5.2)]


def test_app_retry_keeps_evidence_inside_spelled_words(monkeypatch):
    from contextlib import nullcontext

    from talkies import chunks, model_turns

    engine = parakeet.ParakeetTranscriber(TranscriptionConfig(model=parakeet.DEFAULT))
    engine._model = object()
    calls = []

    def hear(piece, **_options):
        calls.append(len(piece))
        duration = len(piece) / RATE
        starts = chunks.WordStarts([0.0], [float(t) for t in range(1, int(duration))])
        return [(0.0, duration, "1234567890", starts)]

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "_release_memory", lambda: None)
    monkeypatch.setattr(engine, "_recognise", hear)
    samples = np.full(40 * RATE, 0.07, dtype=np.float32)
    try:
        model_turns.InTurns(engine, nullcontext).transcribe_words(samples)
        assert len(calls) == 2
    finally:
        engine.close()


def test_split_words_carry_only_their_own_token_evidence():
    from talkies import chunks

    words = chunks.WordStarts([0, 5, 10], [1, 3, 6, 8, 12])
    results = [(0, 15, "first second third", words)]
    parts = chunks.split_at(results, [4, 9])
    assert [part[3].inner for part in parts] == [[1, 3], [6, 8], [12]]
    assert chunks.within(results, 4, 9)[0][3].inner == [6, 8]
