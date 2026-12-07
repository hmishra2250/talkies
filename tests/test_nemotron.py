import math
import os
import wave
from pathlib import Path

import numpy as np
import pytest

from talkies import nemotron as nm


def _plain_log_mel(samples: np.ndarray) -> np.ndarray:
    """NeMo's front end written out over the whole signal at once, in float64."""

    x = samples.astype(np.float64)
    x = np.concatenate([x[:1], x[1:] - 0.97 * x[:-1]])
    padded = np.pad(x, 256)
    n_frames = 1 + len(samples) // 160
    window = np.zeros(512)
    window[56:456] = np.hanning(400)
    frames = np.stack([padded[i * 160 : i * 160 + 512] for i in range(n_frames)])
    power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
    mel = np.log(power @ nm.mel_filters().astype(np.float64) + 2.0**-24)
    mel[len(samples) // 160 :] = 0.0
    return mel


def test_mel_filters_are_slaney_triangles_checked_by_hand() -> None:
    filters = nm.mel_filters()
    assert filters.shape == (257, 128)
    # The top of the Slaney scale, 8 kHz, is 15 + 27 ln 8 / ln 6.4 = 45.245 mel; 129 steps of
    # 0.35074 mel are 23.383 Hz each below 1 kHz. The first filter rises from 0 Hz to 23.383 Hz
    # and falls to 46.766 Hz, with height 2 / 46.766; bin 1 is 31.25 Hz, on the way down.
    assert filters[0, 0] == 0.0
    assert filters[1, 0] == pytest.approx((46.766 - 31.25) / 23.383 * 2 / 46.766, rel=1e-3)
    assert filters[2, 0] == 0.0
    assert (filters >= 0).all() and (filters.max(axis=0) > 0).all()


def test_silence_is_the_log_guard_and_the_last_frame_is_masked() -> None:
    mel = nm.log_mel(np.zeros(16000, np.float32), 0, 101)
    assert mel.shape == (101, 128)
    assert mel[:100] == pytest.approx(math.log(2**-24))  # -16.6355
    assert not mel[100].any()  # frame len // 160: NeMo masks it to zero


def test_a_tone_lands_in_the_mel_band_around_it() -> None:
    t = np.arange(16000) / 16000
    mel = nm.log_mel(np.sin(2 * np.pi * 1000 * t).astype(np.float32), 0, 100)
    centres = np.argmax(nm.mel_filters(), axis=0) * 31.25
    assert abs(centres[mel[50].argmax()] - 1000) < 40


def test_front_end_read_in_pieces_matches_the_whole_signal() -> None:
    rng = np.random.default_rng(0)
    samples = (0.1 * rng.standard_normal(16000 * 3 + 77)).astype(np.float32)
    whole = _plain_log_mel(samples)
    assert len(whole) == 301
    pieces = np.concatenate([nm.log_mel(samples, a, b) for a, b in ((0, 7), (7, 160), (160, 301))])
    assert pieces.dtype == np.float32
    assert np.abs(pieces - whole).max() < 1e-3


def test_frame_scores_checked_by_hand() -> None:
    probs = np.zeros((1, 8), np.float32)
    probs[0, :2] = 0.9, 0.1
    scores = nm.frame_scores(probs)
    # Speaker 0: ln 0.9 - ln 0.25 (1 - 0.9, floored), plus ln 0.25 + ln 0.9 for no one else,
    # minus ln 0.5.
    assert scores[0, 0] == pytest.approx(2 * math.log(0.9) + math.log(2), abs=1e-5)
    assert (scores[0, 1:] == -np.inf).all()  # not speaking


def test_fifo_overflow_moves_at_least_the_update_period() -> None:
    cache = nm.SpeakerCache()
    assert [cache._popped(n) for n in (30, 40, 41, 340, 380)] == [0, 0, 41, 300, 340]


def _frames(n: int, start: int = 0) -> np.ndarray:
    """Embeddings that say which frame they were: the frame's number in column 0."""

    out = np.zeros((n, 512), np.float32)
    out[:, 0] = np.arange(start, start + n)
    return out


def test_cache_and_fifo_bookkeeping_over_chunks() -> None:
    cache = nm.SpeakerCache()
    silence = np.full(512, -1.0, np.float32)
    probs = np.zeros((380, 8), np.float32)
    probs[:, 0] = 0.9
    cache.update(_frames(340), probs, silence)
    # 340 frames into a FIFO of 40: 300 go to the cache, which then holds them all (264 at most,
    # compressed), and the last 40 stay in the FIFO.
    assert len(cache.cache) == 264 and cache.compressed
    assert list(cache.fifo[:, 0]) == list(range(300, 340))
    assert cache.embeds().shape == (304, 512)
    step = np.zeros((304 + 380, 8), np.float32)
    step[:, 0] = 0.9
    cache.update(_frames(340, 340), step, silence)
    assert len(cache.cache) == 264 and len(cache.cache_probs) == 264
    assert list(cache.fifo[:, 0]) == list(range(640, 680))


def test_a_short_recording_never_fills_the_cache() -> None:
    cache = nm.SpeakerCache()
    cache.update(_frames(30), np.zeros((30, 8), np.float32), np.zeros(512, np.float32))
    assert len(cache.cache) == 0 and len(cache.fifo) == 30 and not cache.compressed


def test_compression_keeps_each_speaker_in_order_with_a_silence_slot() -> None:
    cache = nm.SpeakerCache()
    probs = np.zeros((300, 8), np.float32)
    probs[:150, 0] = 0.95  # speaker 0 alone, then speaker 1 alone
    probs[150:, 1] = 0.95
    probs[10, 0] = 0.6  # a doubtful frame of speaker 0
    silence = np.full(512, -1.0, np.float32)
    embeds, kept = cache._compress(_frames(300), probs, silence)
    assert embeds.shape == (264, 512) and kept.shape == (264, 8)
    picked = embeds[:, 0]
    first = picked[(picked >= 0) & (picked < 150)]
    second = picked[picked >= 150]
    assert len(first) + len(second) == 256 and (np.diff(first) > 0).all()
    assert (np.diff(second) > 0).all()
    # Speaker 0's frames, its silence, speaker 1's frames, its silence, then the six unheard.
    assert picked[len(first)] == -1 and picked[len(first) + 1 + len(second)] == -1
    assert (picked == -1).sum() == 8 and not kept[picked == -1].any()
    assert 10 not in picked  # with enough clear frames, the doubtful one goes
    np.testing.assert_array_equal(kept[picked >= 0], probs[picked[picked >= 0].astype(int)])


class _FakeSession:
    """Stands in for the ONNX graph: speaker 0's logit is the first mel band, frame by frame."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, int, int]] = []

    def run(self, _outputs, feeds):
        features, cached, mask = (
            feeds["input_features"],
            feeds["cached_embeds"],
            feeds["attention_mask"],
        )
        n_enc = -(-features.shape[1] // 8)
        assert mask.shape == (1, cached.shape[1] + n_enc) and mask.dtype == np.int64
        self.calls.append((features.shape[1], cached.shape[1], int(mask.sum())))
        logits = np.full((1, (cached.shape[1] + n_enc) * 8, 8), -20.0, np.float32)
        band = np.zeros(n_enc * 8, np.float32)
        band[: features.shape[1]] = features[0, :, 0]
        logits[0, cached.shape[1] * 8 :, 0] = band / 10
        embeds = np.zeros((1, n_enc, 512), np.float32)
        return logits, embeds, np.zeros(512, np.float32)


def test_chunks_line_up_with_the_whole_recording() -> None:
    rng = np.random.default_rng(1)
    samples = (0.1 * rng.standard_normal(160 * 2720 * 2 + 160 * 500 + 37)).astype(np.float32)
    session = _FakeSession()
    out = nm.activity(samples, session=session)
    n = len(samples) // 160
    assert out.shape == (n, 8) and out.dtype == np.float32
    expected = 1 / (1 + np.exp(-nm.log_mel(samples, 0, n)[:, 0] / 10))
    assert np.abs(out[:, 0] - expected).max() < 1e-5
    # Three chunks of 340 encoder frames at most, each seeing 40 more ahead but the last; the
    # cache and FIFO are empty at first, then 264 + 40 frames.
    n_enc = -(-(n + 1) // 8)
    assert [c[0] for c in session.calls] == [380 * 8, 380 * 8, (n + 1) - 680 * 8]
    assert [c[1] for c in session.calls] == [0, 304, 304]
    # Only the last encoder frame, NeMo's masked mel frame alone, is left out.
    assert session.calls[-1][2] == 304 + (n_enc - 680) - ((n_enc - 1) * 8 >= n)


def test_nothing_to_hear_gives_no_frames() -> None:
    session = _FakeSession()
    assert nm.activity(np.zeros(100, np.float32), session=session).shape == (0, 8)
    assert session.calls == []


def _parity_files() -> tuple[Path, Path] | None:
    folder = os.environ.get("TALKIES_NEMOTRON_PARITY")
    if not folder or not nm.available():
        return None
    wav, ref = Path(folder) / "clip.wav", Path(folder) / "nemo.npz"
    return (wav, ref) if wav.exists() and ref.exists() else None


@pytest.mark.skipif(
    _parity_files() is None,
    reason="opt-in: needs the model cached and TALKIES_NEMOTRON_PARITY (clip.wav, nemo.npz)",
)
def test_parity_with_nemo_through_three_chunks() -> None:
    # clip.wav: the first 88 s of AMI ES2004a (Mix-Headset); nemo.npz: NeMo's probabilities,
    # from the whole meeting, for its first three chunks (3 x 27.2 s), which that much audio
    # decides (the third sees 3.2 s ahead). The second and third chunks hear the meeting only
    # through the speaker cache and FIFO, compressed once the cache fills: a chunk that ignored
    # them would number the speakers afresh, so each speaker's column is compared in order.
    wav, ref = _parity_files()  # type: ignore[misc]
    with wave.open(str(wav)) as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
    expected = np.load(ref)["probs"].reshape(-1, 8)
    got = nm.activity(samples)[: len(expected)]
    chunk = nm.CHUNK * nm.SUBSAMPLING
    assert len(got) == len(expected) == 3 * chunk
    for first in range(0, len(expected), chunk):
        part, want = got[first : first + chunk], expected[first : first + chunk]
        assert np.abs(part - want).mean() < 1e-4
        assert np.abs(part - want).max() < 0.02
        for speaker in range(8):
            agree = ((part[:, speaker] > 0.5) == (want[:, speaker] > 0.5)).mean()
            assert agree > 0.999, (first // chunk, speaker, agree)
    # Someone speaks in every chunk, so the comparison above is not of silence.
    assert all((expected[f : f + chunk] > 0.5).any() for f in range(0, len(expected), chunk))


def test_a_stream_fed_in_pieces_gives_what_the_whole_recording_gives() -> None:
    rng = np.random.default_rng(2)
    samples = (0.1 * rng.standard_normal(160 * 2720 * 2 + 160 * 500 + 37)).astype(np.float32)
    whole = nm.activity(samples, session=_FakeSession())
    stream = nm.Stream(_FakeSession())
    pieces = [stream.push(samples[i : i + 7919]) for i in range(0, len(samples), 7919)]
    pieces.append(stream.finish())
    assert np.array_equal(np.concatenate(pieces), whole)
    assert stream.frames == len(whole)
    # Only what the next step reads is kept: less than a chunk and its look-ahead.
    assert len(stream._audio) == 0
    with pytest.raises(RuntimeError):
        stream.push(samples[:10])


def test_a_live_profile_gives_each_step_once_it_has_heard_enough() -> None:
    profile = nm.Profile(chunk=25, right=7, fifo=188, cache=264, update=144)
    assert profile.latency == pytest.approx(2.56)
    session = _FakeSession()
    stream = nm.Stream(session, profile)
    # A step needs 32 encoder frames (2.56 s) heard, and a little more for the last mel frame.
    assert stream.push(np.zeros(160 * 8 * 32, np.float32)).shape == (0, 8)
    assert len(stream.push(np.zeros(96, np.float32))) == 25 * 8
    assert [call[0] for call in session.calls] == [32 * 8]
    out = stream.push(np.zeros(160 * 8 * 100, np.float32))
    assert len(out) == 4 * 25 * 8 and stream.steps == 5
    assert len(stream._audio) < 160 * 8 * 40  # the audio before the next step is let go
    rest = stream.finish()
    assert stream.frames == (160 * 8 * 132 + 96) // 160 == 125 * 8 + len(rest)


def test_the_gpu_only_when_onnxruntime_gpu_is_there(monkeypatch) -> None:
    import types

    fake = types.SimpleNamespace(get_available_providers=lambda: ["CPUExecutionProvider"])
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", fake)
    assert nm.providers() == ["CPUExecutionProvider"]
    fake.get_available_providers = lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert nm.providers() == ["CUDAExecutionProvider", "CPUExecutionProvider"]


def test_a_stream_that_fell_behind_catches_up_in_bigger_steps() -> None:
    profile = nm.Profile(chunk=40, right=7, fifo=188, cache=264, update=144, most=340)
    session = _FakeSession()
    stream = nm.Stream(session, profile)
    # Kept up: a step of 40 frames as soon as 47 are heard.
    stream.push(np.zeros(160 * 8 * 47 + 96, np.float32))
    assert stream.next == 40
    # 100 s behind: 340 frames at a time, then the steps it can no longer make bigger.
    stream.push(np.zeros(16000 * 100, np.float32))
    sizes = [call[0] // 8 for call in session.calls]
    assert sizes[:3] == [47, 347, 347] and stream.next + 47 > (160 * 8 * 47 + 96 + 1600000) // 1280
