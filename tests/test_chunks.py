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


def test_whisper_skips_only_silence() -> None:
    from talkies.transcriber import whisper_audio

    silence = np.zeros(10 * RATE, dtype=np.float32)
    assert whisper_audio(silence, True) is None
    assert whisper_audio(silence, False)[1] is None
    # A whisper Silero hears nothing of is all kept.
    whisper = quiet_speech(20.0)
    audio, parts = whisper_audio(whisper, True)
    assert audio is whisper and parts is None
    talk = quiet_speech(3.0, level=0.05)
    audio = np.concatenate((talk, silence[: 7 * RATE], talk[: 2 * RATE]))
    kept, parts = whisper_audio(audio, True)
    assert parts[0]["start"] == 0 and parts[0]["end"] == pytest.approx(3.4 * RATE, abs=1)
    assert parts[1]["start"] == pytest.approx(9.6 * RATE, abs=1) and parts[1]["end"] == 12 * RATE
    assert len(kept) == sum(part["end"] - part["start"] for part in parts)
    # A pause shorter than 2 s is kept with the speech either side.
    short = np.concatenate((talk, silence[:RATE], talk))
    assert whisper_audio(short, True)[1] is None


def test_whisper_is_given_the_audio_without_its_voice_filter(monkeypatch) -> None:
    from types import SimpleNamespace

    from talkies.transcriber import Transcriber

    calls = []

    class Model:
        def transcribe(self, samples, **options):
            calls.append((len(samples), options))
            # A line at 1 s of what it was given, which is 9 s into the whole audio.
            segment = SimpleNamespace(text="hello", start=4.0, end=5.0, words=None)
            return iter([segment]), None

    transcriber = Transcriber(TranscriptionConfig(model="small.en", vad_filter=True))
    transcriber._model = Model()
    monkeypatch.setattr(transcriber, "load", lambda: None)
    assert transcriber.transcribe_samples(np.zeros(5 * RATE, dtype=np.float32)) == []
    assert calls == []  # silence throughout: Whisper isn't asked
    transcriber.transcribe_samples(quiet_speech(40.0))
    assert calls[0] == (40 * RATE, {**calls[0][1], "vad_filter": False})
    assert "clip_timestamps" not in calls[0][1]
    talk = quiet_speech(3.0, level=0.05)
    audio = np.concatenate((talk, np.zeros(7 * RATE, dtype=np.float32), talk))
    assert transcriber.transcribe_samples(audio) == [(9.6 + 0.6, 9.6 + 1.6, "hello")]
    assert calls[1][0] == round(3.4 * RATE) + round(3.4 * RATE)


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


def test_whisper_hears_a_short_loud_ending_and_short_edge_silences() -> None:
    from talkies.transcriber import whisper_audio

    tail = np.concatenate((np.zeros(30 * RATE, dtype=np.float32), np.full(800, 0.006, np.float32)))
    assert whisper_audio(tail, True) is not None
    talk = quiet_speech(40.0, level=0.05)
    edges = np.concatenate((np.zeros(RATE, np.float32), talk, np.zeros(RATE, np.float32)))
    assert whisper_audio(edges, True)[1] is None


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


def test_whisper_times_are_restored_across_the_silence_left_out() -> None:
    from types import SimpleNamespace

    from talkies.transcriber import _restore

    parts = [
        {"start": round(2.6 * RATE), "end": round(34.9 * RATE)},
        {"start": 54.1 * RATE, "end": 56 * RATE},
    ]
    segments = [SimpleNamespace(start=1.0, end=32.3), SimpleNamespace(start=32.3, end=32.8)]
    restored = [(s.start, s.end) for s in _restore(iter(segments), parts)]
    assert restored == [(3.6, 34.9), (54.1, 54.6)]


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
