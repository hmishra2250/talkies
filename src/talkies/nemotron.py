"""NVIDIA Nemotron 3 Diarization on ONNX Runtime: who speaks when, up to eight people.

The model hears a meeting in chunks of 27 s and gives, every 10 ms, the probability that each
of up to eight speakers is talking, the speakers numbered in the order they are first heard.
What it remembers of earlier chunks is a speaker cache: at most 264 frames (of 80 ms), chosen
to keep every speaker heard so far, and a FIFO of the 40 most recent frames. So memory stays
the same whether the meeting lasts ten minutes or three hours.

The ONNX export (onnx-community) holds the network only: the mel front end, the speaker cache
and the FIFO are here, in numpy, following NeMo's streaming Sortformer and the Transformers
port of it. With the settings NeMo calls "very high latency (offline)", this reproduces NeMo's
own probabilities on six AMI meetings (see ``tests/test_nemotron.py``).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
# The ONNX export of nvidia/Nemotron-3-Diarization (licence OpenMDW-1.1), pinned to a revision.
MODEL = (
    "onnx-community/Nemotron-3-Diarization-ONNX",
    "353b6f8ad2cac3580e982d7fbdf0a010786b0406",
    ("onnx/model.onnx", "onnx/model.onnx_data"),
)
SPEAKERS = 8

# The front end (preprocessor_config.json): NeMo's log-mel spectrogram, not normalised.
N_FFT = 512
WIN_LENGTH = 400
HOP = 160  # samples, so one mel frame every 10 ms
N_MELS = 128
PREEMPHASIS = 0.97
LOG_GUARD = 2.0**-24
SUBSAMPLING = 8  # mel frames stacked into one encoder frame of 80 ms

# The streaming profile NeMo's model card calls "very high latency (offline)", in encoder
# frames: chunks of 340 (27.2 s) seeing 40 more ahead, a FIFO of the 40 frames before the
# chunk, and a speaker cache of 264, topped up 300 frames at a time from the FIFO.
CHUNK = 340
RIGHT_CONTEXT = 40
FIFO = 40
CACHE = 264
UPDATE_PERIOD = 300

# How the cache is compressed when it overflows (config.json "streaming_config"). Each speaker
# has CACHE // SPEAKERS frames, one of them kept for silence; the rest go to its frames that
# best say it alone is speaking.
SILENCE_FRAMES = 1
SCORE_THRESHOLD = 0.25
LATEST_BOOST = 0.05
_BUDGET = CACHE // SPEAKERS - SILENCE_FRAMES
MIN_POSITIVE = math.floor(_BUDGET * 0.5)
STRONG_BOOSTED = math.floor(_BUDGET * 0.75)
WEAK_BOOSTED = math.floor(_BUDGET * 1.5)


def model_files(*, offline: bool = True) -> Path:
    """The ONNX graph, its weights beside it, downloading both first unless ``offline``."""

    from huggingface_hub import hf_hub_download

    repo, revision, names = MODEL
    paths = [
        Path(hf_hub_download(repo, name, revision=revision, local_files_only=offline))
        for name in names
    ]
    return paths[0]


def available() -> bool:
    """Installed and downloaded, so meetings can be diarized without the network."""

    try:
        import onnxruntime  # noqa: F401

        model_files()
    except Exception:
        return False
    return True


def load(*, threads: int = 2, offline: bool = True) -> Any:
    """An ONNX Runtime session on the CPU, for ``activity``."""

    import onnxruntime

    from .parakeet import onnxruntime_options

    return onnxruntime.InferenceSession(
        str(model_files(offline=offline)),
        sess_options=onnxruntime_options(onnxruntime, threads),
        providers=["CPUExecutionProvider"],
    )


def activity(
    samples: np.ndarray, *, threads: int = 2, offline: bool = True, session: Any = None
) -> np.ndarray:
    """Per-speaker activity, [frames, 8] float32 probabilities, one frame per 10 ms.

    ``samples`` are 16 kHz mono float32. Speakers are numbered in the order they are first
    heard; a column stays near zero for a speaker never heard. There are ``len(samples) //
    160`` frames, as NeMo gives.
    """

    if session is None:
        session = load(threads=threads, offline=offline)
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    n_valid = len(samples) // HOP
    out = np.zeros((n_valid, SPEAKERS), np.float32)
    if n_valid == 0:
        return out
    n_mel = n_valid + 1  # a centred STFT has one frame more; NeMo masks it
    n_enc = -(-n_mel // SUBSAMPLING)
    cache = SpeakerCache()
    for start in range(0, n_enc, CHUNK):
        end = min(start + CHUNK, n_enc)
        stop = min(end + RIGHT_CONTEXT, n_enc)
        mel = log_mel(samples, start * SUBSAMPLING, min(stop * SUBSAMPLING, n_mel))
        cached = cache.embeds()
        # An encoder frame counts when its first mel frame is one NeMo keeps.
        chunk_mask = np.arange(start, stop) * SUBSAMPLING < n_valid
        mask = np.concatenate([np.ones(len(cached), bool), chunk_mask])
        logits, chunk_embeds, silence = session.run(
            None,
            {
                "input_features": mel[None],
                "cached_embeds": cached[None],
                "attention_mask": mask[None].astype(np.int64),
            },
        )
        probs = _sigmoid(logits[0])
        first = len(cached) * SUBSAMPLING
        frames = probs[first : first + (end - start) * SUBSAMPLING]
        lo = start * SUBSAMPLING
        hi = min(lo + len(frames), n_valid)
        out[lo:hi] = frames[: hi - lo]
        cache.update(chunk_embeds[0][: end - start], _pool(probs, mask), silence)
    return out


def _sigmoid(x: np.ndarray) -> np.ndarray:
    # exp overflows to inf for very negative logits, which correctly gives 0.
    with np.errstate(over="ignore"):
        return (1.0 / (1.0 + np.exp(-x))).astype(np.float32)


def _pool(probs: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """10 ms probabilities averaged to the encoder's 80 ms frames, zero on masked frames."""

    pooled = probs.reshape(-1, SUBSAMPLING, SPEAKERS).mean(axis=1)
    return pooled * mask[:, None]


class SpeakerCache:
    """The arrival-order speaker cache and FIFO, in encoder frames (pre-encoder embeddings).

    Each chunk joins the FIFO. When the FIFO overflows, its oldest frames (at least
    ``UPDATE_PERIOD``) move to the cache; when the cache overflows, it is compressed to the
    ``CACHE`` frames that best represent each speaker, grouped by speaker in arrival order.
    """

    def __init__(
        self,
        *,
        cache: int = CACHE,
        fifo: int = FIFO,
        update_period: int = UPDATE_PERIOD,
        hidden: int = 512,
    ) -> None:
        self.cache_len, self.fifo_len, self.update_period = cache, fifo, update_period
        self.cache = np.zeros((0, hidden), np.float32)
        self.cache_probs = np.zeros((0, SPEAKERS), np.float32)
        self.fifo = np.zeros((0, hidden), np.float32)
        self.compressed = False

    def embeds(self) -> np.ndarray:
        """What the next chunk attends to before itself: the cache, then the FIFO."""

        return np.concatenate([self.cache, self.fifo])

    def update(self, chunk: np.ndarray, probs: np.ndarray, silence: np.ndarray) -> None:
        """Push a chunk's frames, given this step's pooled probabilities for every input frame.

        ``probs`` covers the cache, the FIFO, the chunk and its look-ahead, in that order.
        """

        n_cache, n_fifo = len(self.cache), len(self.fifo)
        fifo = np.concatenate([self.fifo, chunk])
        popped = self._popped(len(fifo))
        if not popped:
            self.fifo = fifo
            return
        fifo_probs = probs[n_cache : n_cache + n_fifo + len(chunk)]
        # Until it is first compressed the cache holds plain frames in order, and this step's
        # probabilities for them are the freshest. After, only those kept with them apply.
        stored = self.cache_probs if self.compressed else probs[:n_cache]
        cache = np.concatenate([self.cache, fifo[:popped]])
        cache_probs = np.concatenate([stored, fifo_probs[:popped]]).astype(np.float32)
        if len(cache) > self.cache_len:
            cache, cache_probs = self._compress(cache, cache_probs, silence)
            self.compressed = True
        self.cache, self.cache_probs, self.fifo = cache, cache_probs, fifo[popped:]

    def _popped(self, n_fifo: int) -> int:
        if n_fifo <= self.fifo_len:
            return 0
        return min(max(self.update_period, n_fifo - self.fifo_len), n_fifo)

    def _compress(
        self, embeds: np.ndarray, probs: np.ndarray, silence: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        n = len(embeds)
        scores = frame_scores(probs)
        scores[self.cache_len :] += LATEST_BOOST  # the frames just arrived from the FIFO
        scores = _boost(scores, STRONG_BOOSTED, -2.0 * math.log(0.5))
        scores = _boost(scores, WEAK_BOOSTED, -math.log(0.5))
        # Each speaker's silence slot always wins a place, and holds the learned silence.
        scores = np.concatenate([scores, np.full((SILENCE_FRAMES, SPEAKERS), np.inf, np.float32)])
        embeds = np.concatenate([embeds, silence.reshape(1, -1).astype(np.float32)])
        probs = np.concatenate([probs, np.zeros((1, SPEAKERS), np.float32)])
        n_scored = n + SILENCE_FRAMES
        flat = scores.T.reshape(-1)  # speaker by speaker, frames in order within each
        top = np.argpartition(-flat, self.cache_len - 1)[: self.cache_len]
        # A pick worth nothing (not speech) becomes silence, and sorts after every real pick.
        sentinel = n_scored * SPEAKERS
        top = np.sort(np.where(flat[top] == -np.inf, sentinel, top))
        frames = np.where(top == sentinel, n, np.minimum(top % n_scored, n))
        return embeds[frames], probs[frames]


def frame_scores(probs: np.ndarray) -> np.ndarray:
    """How well each 80 ms frame represents each speaker alone; -inf where it does not speak.

    The log-odds that the speaker talks, plus the log-probability that no one else does.
    """

    log_p = np.log(np.maximum(probs, SCORE_THRESHOLD))
    log_q = np.log(np.maximum(1.0 - probs, SCORE_THRESHOLD))
    scores = (log_p - log_q + log_q.sum(axis=1, keepdims=True) - math.log(0.5)).astype(np.float32)
    speech = probs > 0.5
    scores[~speech] = -np.inf
    positive = scores > 0
    # A speaker with enough frames heard clearly keeps only those.
    enough = positive.sum(axis=0, keepdims=True) >= MIN_POSITIVE
    scores[~positive & speech & enough] = -np.inf
    return scores


def _boost(scores: np.ndarray, count: int, boost: float) -> np.ndarray:
    """Add ``boost`` to each speaker's ``count`` best frames, so every speaker keeps some."""

    count = min(count, len(scores))
    top = np.argpartition(-scores, count - 1, axis=0)[:count]
    out = scores.copy()
    np.add.at(out, (top, np.arange(SPEAKERS)[None, :].repeat(count, 0)), np.float32(boost))
    return out


def mel_filters() -> np.ndarray:
    """[257, 128] triangular mel filters, Slaney scale and area-normalised (librosa's default)."""

    def hz_to_mel(f: np.ndarray) -> np.ndarray:
        f = np.asarray(f, np.float64)
        linear = f / (200.0 / 3)
        log = 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0)
        return np.where(f >= 1000.0, log, linear)

    def mel_to_hz(m: np.ndarray) -> np.ndarray:
        m = np.asarray(m, np.float64)
        linear = m * (200.0 / 3)
        log = 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0))
        return np.where(m >= 15.0, log, linear)

    fft_hz = np.linspace(0, SAMPLE_RATE / 2, N_FFT // 2 + 1)
    edges = mel_to_hz(np.linspace(hz_to_mel(0.0), hz_to_mel(SAMPLE_RATE / 2), N_MELS + 2))
    lower = (fft_hz[:, None] - edges[None, :-2]) / np.diff(edges)[None, :-1]
    upper = (edges[None, 2:] - fft_hz[:, None]) / np.diff(edges)[None, 1:]
    filters = np.maximum(0.0, np.minimum(lower, upper))
    filters *= 2.0 / (edges[2:] - edges[:-2])[None, :]
    return filters.astype(np.float32)


_FILTERS: np.ndarray | None = None


def _window() -> np.ndarray:
    # torch.hann_window(400, periodic=False), centred in the 512-point frame as torch.stft does.
    window = np.zeros(N_FFT, np.float32)
    left = (N_FFT - WIN_LENGTH) // 2
    window[left : left + WIN_LENGTH] = np.hanning(WIN_LENGTH)
    return window


def log_mel(samples: np.ndarray, first: int, stop: int) -> np.ndarray:
    """Mel frames ``first`` to ``stop`` of the whole recording, [frames, 128] float32.

    Frame by frame the same as NeMo's front end over the whole file: pre-emphasis, a centred
    512-point STFT (zero padded at both ends) with a 400-sample Hann window, power, 128 mel
    bands, log. Only the samples these frames see are read, so a long meeting is never held
    as features. Frames at ``len(samples) // 160`` and beyond are zero, as NeMo masks them.
    """

    global _FILTERS
    if _FILTERS is None:
        _FILTERS = mel_filters()
    n = len(samples)
    count = stop - first
    if count <= 0:
        return np.zeros((0, N_MELS), np.float32)
    # Frame i covers samples [160 i - 256, 160 i + 256); one more before, for pre-emphasis.
    lo = first * HOP - N_FFT // 2 - 1
    hi = (stop - 1) * HOP + N_FFT // 2
    seen = np.zeros(hi - lo, np.float32)
    a, b = max(lo, 0), min(hi, n)
    if a < b:
        seen[a - lo : b - lo] = samples[a:b]
    emphasised = seen[1:] - np.float32(PREEMPHASIS) * seen[:-1]
    # The STFT's padding comes after pre-emphasis: outside the recording, it is zero.
    index = np.arange(lo + 1, hi)
    emphasised[(index < 0) | (index >= n)] = 0.0
    frames = np.lib.stride_tricks.sliding_window_view(emphasised, N_FFT)[::HOP][:count]
    spectrum = np.fft.rfft(frames * _window(), axis=1)
    power = (spectrum.real**2 + spectrum.imag**2).astype(np.float32)
    mel = np.log(power @ _FILTERS + np.float32(LOG_GUARD)).astype(np.float32)
    mel[np.arange(first, stop) >= n // HOP] = 0.0
    return mel
