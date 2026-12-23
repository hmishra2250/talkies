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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import outbound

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
    with outbound.download("the model that tells voices apart (Nemotron)", offline=offline):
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


def providers() -> list[str]:
    """Where the model runs: an NVIDIA GPU when onnxruntime-gpu is installed (Talkies doesn't
    install it), else the CPU."""

    import onnxruntime

    gpu = "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    return ["CUDAExecutionProvider", "CPUExecutionProvider"] if gpu else ["CPUExecutionProvider"]


def load(*, threads: int = 2, offline: bool = True) -> Any:
    """An ONNX Runtime session for ``activity`` or a ``Stream``: on the GPU when one is set up
    (see ``providers``), with the CPU to fall back on, ``threads`` on the CPU."""

    import onnxruntime

    from .parakeet import onnxruntime_options

    path = str(model_files(offline=offline))
    chosen = providers()
    if len(chosen) > 1:
        try:
            return onnxruntime.InferenceSession(
                path, sess_options=onnxruntime_options(onnxruntime, threads), providers=chosen
            )
        except Exception:  # noqa: BLE001 - a GPU that won't start (a driver mismatch): the CPU
            pass
    return onnxruntime.InferenceSession(
        path,
        sess_options=onnxruntime_options(onnxruntime, threads),
        providers=["CPUExecutionProvider"],
    )


def activity(
    samples: np.ndarray,
    *,
    threads: int = 2,
    offline: bool = True,
    session: Any = None,
    progress: Callable[[float], None] | None = None,
) -> np.ndarray:
    """Per-speaker activity, [frames, 8] float32 probabilities, one frame per 10 ms.

    ``samples`` are 16 kHz mono float32. Speakers are numbered in the order they are first
    heard; a column stays near zero for a speaker never heard. There are ``len(samples) //
    160`` frames, as NeMo gives. ``progress`` hears the share done, now and then.
    """

    if session is None:
        session = load(threads=threads, offline=offline)
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    stream = Stream(session)
    # Fed a minute at a time, which gives the same frames as all at once (see ``Stream``).
    step = 60 * SAMPLE_RATE
    out = []
    for first in range(0, len(samples), step):
        out.append(stream.push(samples[first : first + step]))
        if progress is not None:
            progress(min(first + step, len(samples)) / len(samples))
    out.append(stream.finish())
    return np.concatenate(out)


@dataclass(frozen=True, slots=True)
class Profile:
    """How Nemotron streams, in encoder frames of 80 ms (see ``OFFLINE``)."""

    chunk: int  # frames given out per step
    right: int  # frames heard ahead of them first
    fifo: int  # recent frames every step hears again
    cache: int  # frames kept to recognise every speaker heard so far
    update: int  # frames moved from the FIFO to the cache at a time
    # Behind by two steps or more (a slow or busy computer), one step takes up to this many
    # frames instead of ``chunk``: the frames it hears again cost less spread over more, so a
    # stream that fell behind catches up. 0: always ``chunk``.
    most: int = 0

    @property
    def latency(self) -> float:
        """Seconds of audio heard after a moment before it has its probabilities."""

        return (self.chunk + self.right) * SUBSAMPLING * HOP / SAMPLE_RATE


OFFLINE = Profile(CHUNK, RIGHT_CONTEXT, FIFO, CACHE, UPDATE_PERIOD)


class Stream:
    """Nemotron fed audio as it arrives: each push gives the probabilities it can now decide.

    A step needs ``profile.chunk`` encoder frames heard and ``profile.right`` more after them;
    until ``finish`` the last frames wait for that. With ``OFFLINE`` this gives what a whole
    recording at once gives, frame for frame. Only the audio the next step reads is kept, so
    memory stays the same however long it runs.
    """

    def __init__(self, session: Any, profile: Profile = OFFLINE) -> None:
        self.session, self.profile = session, profile
        self.cache = SpeakerCache(
            cache=profile.cache, fifo=profile.fifo, update_period=profile.update
        )
        self._audio = np.zeros(0, np.float32)  # the recording from sample ``_base`` on
        self._base = 0
        self.heard = 0  # samples pushed so far
        self.next = 0  # the first encoder frame not yet given out
        self.steps = 0
        self.done = False

    @property
    def frames(self) -> int:
        """10 ms frames given out so far."""

        return (
            min(self.next * SUBSAMPLING, self.heard // HOP)
            if self.done
            else self.next * SUBSAMPLING
        )

    def push(self, samples: np.ndarray) -> np.ndarray:
        """Hear more of the recording; the frames decided since the last push, [n, 8]."""

        if self.done:
            raise RuntimeError("The stream is finished")
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if len(samples):
            self._audio = np.concatenate([self._audio, samples])
            self.heard += len(samples)
        # Encoder frames below ``ready`` have every sample their mel frames see (the last mel
        # frame of frame k reads up to 160 (8k + 7) + 256), and none is the recording's last.
        ready = max(0, (self.heard - 96) // (SUBSAMPLING * HOP))
        out = []
        chunk, right = self.profile.chunk, self.profile.right
        while self.next + chunk + right <= ready:
            size = chunk
            if self.profile.most > chunk and ready - self.next - right >= 2 * chunk:
                size = min(self.profile.most, ready - self.next - right)
            out.append(self._step(self.next, self.next + size, n_valid=None))
        return np.concatenate(out) if out else np.zeros((0, SPEAKERS), np.float32)

    def finish(self) -> np.ndarray:
        """The recording has ended: the frames still waiting, as far as its last."""

        if self.done:
            return np.zeros((0, SPEAKERS), np.float32)
        self.done = True
        n_valid = self.heard // HOP
        n_enc = -(-(n_valid + 1) // SUBSAMPLING)  # a centred STFT has one frame more
        out = [np.zeros((0, SPEAKERS), np.float32)]
        while n_valid and self.next < n_enc:
            out.append(self._step(self.next, min(self.next + self.profile.chunk, n_enc), n_valid))
        self._audio = np.zeros(0, np.float32)
        return np.concatenate(out)

    def _step(self, start: int, end: int, n_valid: int | None) -> np.ndarray:
        """Encoder frames ``start`` to ``end``, hearing ``profile.right`` more where there are
        any. ``n_valid`` is the recording's length in mel frames once it has ended."""

        n_mel = (n_valid + 1) if n_valid is not None else None
        stop = end + self.profile.right
        if n_mel is not None:
            stop = min(stop, -(-n_mel // SUBSAMPLING))
        last_mel = stop * SUBSAMPLING if n_mel is None else min(stop * SUBSAMPLING, n_mel)
        base = self._base // HOP
        mel = log_mel(self._audio, start * SUBSAMPLING - base, last_mel - base)
        cached = self.cache.embeds()
        chunk_mask = (
            np.ones(stop - start, bool)
            if n_valid is None
            else np.arange(start, stop) * SUBSAMPLING < n_valid
        )
        mask = np.concatenate([np.ones(len(cached), bool), chunk_mask])
        logits, chunk_embeds, silence = self.session.run(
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
        if n_valid is not None:
            frames = frames[: max(0, n_valid - start * SUBSAMPLING)]
        self.cache.update(chunk_embeds[0][: end - start], _pool(probs, mask), silence)
        self.next, self.steps = end, self.steps + 1
        # Keep from two mel frames (320 samples) before the next step's first sample it reads.
        keep = max(0, end * SUBSAMPLING * HOP - 2 * HOP)
        if keep > self._base:
            self._audio = self._audio[keep - self._base :]
            self._base = keep
        return frames.astype(np.float32, copy=False)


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
