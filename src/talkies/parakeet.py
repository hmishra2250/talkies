"""NVIDIA Parakeet TDT: faster and more accurate than Whisper for dictation.

Measured on an M5 Mac with 16 GB on 36 of the owner's own dictations (median 24 s): Parakeet
TDT 0.6B v3 made 8.5% word errors against v2's 10.7% and Whisper small.en's 9.8%, and took
0.16 s for a clip under 15 s against v2's 0.14 s and small.en's 0.98 s. v2 also cut one 23 s
dictation to 8 of its 53 words, and v3 writes numbers as digits. v3 knows 25 European
languages; v2 only English. On Apple Silicon it runs on the GPU with MLX (parakeet-mlx);
elsewhere on the CPU with ONNX Runtime (onnx-asr, int8). Unlike Whisper it does not pad audio
to 30 seconds, so a short dictation costs little, and it writes nothing for silence.

Parakeet takes no prompt, so ``initial_prompt`` does not apply; the dictionary's replacements
still do, and with MLX the user's words are checked against the sound (own_words.py). Nor does it
take a language: v3 hears which of its languages is spoken. Recordings longer than 25 s are cut
into pieces where the speaker pauses, all of the audio kept (see chunks.py).
"""

from __future__ import annotations

import hashlib
import logging
import platform
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from typing import Any

from . import chunks, outbound, own_words, pcmm

LOG = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# Parakeet attends over the whole input at once; past about 30 s memory and time grow fast,
# so longer audio goes in pieces at most chunks.MAX_SECONDS (25 s) long, cut where it is quiet.
TRAILING_SILENCE = SAMPLE_RATE // 2
# Beam search for audio transcribed "carefully" (a stretch of a meeting the first pass left
# without words). Greedy decoding now and then skips several seconds of speech, and transcribed
# again greedily it skipped about half of those stretches once more; with 5 beams, about one in
# ten. It costs 3 to 5 times as much, so it is kept for those stretches.
BEAM_SIZE = 5

# model name -> (MLX repo, ONNX repo); v3 adds 24 European languages to English.
MODELS: dict[str, tuple[str, str]] = {
    "parakeet-tdt-0.6b-v2": (
        "mlx-community/parakeet-tdt-0.6b-v2",
        "istupakov/parakeet-tdt-0.6b-v2-onnx",
    ),
    "parakeet-tdt-0.6b-v3": (
        "mlx-community/parakeet-tdt-0.6b-v3",
        "istupakov/parakeet-tdt-0.6b-v3-onnx",
    ),
}
DEFAULT = "parakeet-tdt-0.6b-v3"
# The same v3 for MLX in half the bytes: its weights are kept as the bfloat16 that parakeet-mlx
# makes of the big file each time it loads it. It is downloaded first. It is one person's copy, so
# its weights are checked against this size and SHA-256, and the repository in MODELS stands behind
# it; a copy of that one that is here already is used as it is.
HALF_SIZE = "NielsPeter/parakeet-tdt-0.6b-v3-mlx-bf16"
HALF_SIZE_FILES = ["config.json", "model.safetensors"]
HALF_SIZE_BYTES = 1_254_184_375
HALF_SIZE_SHA256 = "77f8ac63bc6df3cf31cff8c6a1ea045c8c964de5ccee257fd54152cd9eaa091b"
# The default before v3 (English only). An install that has it and not v3 keeps dictating with
# it until v3 is downloaded.
PREVIOUS = "parakeet-tdt-0.6b-v2"
# The languages each model transcribes (ISO 639-1), from NVIDIA's model cards.
_EUROPEAN = "bg cs da de el en es et fi fr hr hu it lt lv mt nl pl pt ro ru sk sl sv uk"
LANGUAGES: dict[str, frozenset[str]] = {
    "parakeet-tdt-0.6b-v2": frozenset({"en"}),
    "parakeet-tdt-0.6b-v3": frozenset(_EUROPEAN.split()),
}
# The files onnx-asr reads for the int8 model; the float32 weights (2.4 GB) are not needed.
ONNX_FILES = ["config.json", "vocab.txt", "*.int8.onnx"]
# Each repository pinned to the commit Talkies was tested with, as diarize.py pins its models:
# a download fetches exactly that, whatever the repository's main branch holds since.
REVISIONS: dict[str, str] = {
    "NielsPeter/parakeet-tdt-0.6b-v3-mlx-bf16": "3bb541a66cce1e294603e14611568c2d0a9c9843",
    "mlx-community/parakeet-tdt-0.6b-v2": "8ae155301e23d820d82aa60d24817c900e69e487",
    "mlx-community/parakeet-tdt-0.6b-v3": "ed2b7e8c15f9aaa0b5772e2efb986255eaef7e15",
    "istupakov/parakeet-tdt-0.6b-v2-onnx": "adf8a747f5575a5305f17542fba5c695b2adea18",
    "istupakov/parakeet-tdt-0.6b-v3-onnx": "14bad591109f9512ad41f964d38c55b3c5d4a67e",
}
# The versions before, newest first. A copy of one still loads, and it is what a download fetches
# when the publisher has taken the pinned one away: in December 2026 the history of both ONNX
# repositories was written anew, and the commits pinned until then were gone for everybody who
# hadn't downloaded them. scripts/check-models.py looks for that each week.
EARLIER: dict[str, tuple[str, ...]] = {
    "istupakov/parakeet-tdt-0.6b-v2-onnx": ("0bbb45a3365852604aef28b538a8f066f4ccaa85",),
    "istupakov/parakeet-tdt-0.6b-v3-onnx": (
        "96a516af41686ac16739edcdf3f3292d8cab5789",  # the same files as the next
        "8f23f0c03c8761650bdb5b40aaf3e40d2c15f1ce",
    ),
}


def is_parakeet(model: str) -> bool:
    return model in MODELS


def speaks(model: str, language: str | None) -> bool:
    """Whether ``model`` transcribes ``language`` ("en", "de-AT", "pt_BR"). An empty language
    means any language, which only Whisper covers."""

    code = (language or "").lower().replace("_", "-").split("-")[0]
    return bool(code) and code in LANGUAGES.get(model, frozenset())


def use_mlx() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def runtime_installed() -> bool:
    return find_spec("parakeet_mlx" if use_mlx() else "onnx_asr") is not None


def repos(model: str) -> tuple[str, ...]:
    """The repositories that have the model for this computer, the one to download first."""

    mlx_repo, onnx_repo = MODELS[model]
    if not use_mlx():
        return (onnx_repo,)
    return (HALF_SIZE, mlx_repo) if model == DEFAULT else (mlx_repo,)


def repo(model: str) -> str:
    """The repository of the copy that is here, or else of the one a download fetches first."""

    choices = repos(model)
    if len(choices) > 1:
        try:
            return repo_of(model, model_path(model, offline=True))
        except Exception:  # noqa: BLE001 - not downloaded
            LOG.debug("No copy of %s is here", model)
    return choices[0]


def repo_of(model: str, path: Path | None) -> str:
    """The repository that ``path``, the model's folder, came from."""

    choices = repos(model)
    return next((name for name in choices if path and path.name in versions(name)), choices[-1])


def files(name: str) -> list[str] | None:
    """Which of a repository's files are fetched; None for all of them."""

    if name == HALF_SIZE:
        return HALF_SIZE_FILES
    return None if use_mlx() else ONNX_FILES


def versions(name: str) -> tuple[str, ...]:
    """The commits of a repository that Talkies was tested with, the one to download first."""

    pinned = REVISIONS.get(name)
    return (pinned, *EARLIER.get(name, ())) if pinned else ()


def outdated(model: str, path: Path) -> bool:
    """Whether ``path``, the model's folder, holds an earlier version than the pinned one."""

    return any(path.name in EARLIER.get(name, ()) for name in repos(model))


def model_path(
    model: str, *, offline: bool = True, larger: Callable[[str], None] | None = None
) -> Path:
    """The model's local folder, downloading it first unless ``offline``. ``larger`` hears the
    repository of the big file before that is fetched in the half-size one's place."""

    *first, last = repos(model)
    if not first:
        return _from_repo(model, last, offline=offline)
    # Two repositories have it: a copy from either does, and nothing is downloaded beside it.
    for name in (*first, last):
        try:
            path = _from_repo(model, name, offline=True)
        except Exception:  # noqa: BLE001 - not in the cache
            continue
        if _complete(name, path) and (offline or verified_copy(path)):
            return path
    if offline:
        raise FileNotFoundError(f"{model} isn't downloaded")
    for name in first:
        if (path := _half_size(model, name)) is not None:
            return path
    if larger is not None:
        larger(last)
    return _from_repo(model, last, offline=False)


def _complete(name: str, path: Path) -> bool:
    """Whether the weights in ``path`` are all there, by their size: this is asked often. Their
    bytes are checked when Talkies downloads them or is asked to (verified_copy)."""

    try:
        size = (path / "model.safetensors").stat().st_size
    except OSError:
        return False
    if name != HALF_SIZE:
        return size > 0
    return size == HALF_SIZE_BYTES and path.name in versions(name)


def verified_copy(path: Path) -> bool:
    """Whether the half-size file in ``path`` has the bytes it should; one that hasn't is removed.
    True for any other copy."""

    if path.name not in versions(HALF_SIZE):
        return True
    weights = path / "model.safetensors"
    if _complete(HALF_SIZE, path):
        with weights.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() == HALF_SIZE_SHA256:
                return True
    LOG.warning("%s isn't the file it was: it is removed, and not used", HALF_SIZE)
    for file in (weights.resolve(), weights):  # the cache's file, and its name in the folder
        file.unlink(missing_ok=True)
    return False


def _half_size(model: str, name: str) -> Path | None:
    """The half-size copy, downloaded and checked; None when it can't be had or isn't what it
    was, and the big one is fetched instead. No network at all is an error for both."""

    from huggingface_hub.errors import HfHubHTTPError

    try:
        path = _from_repo(model, name, offline=False)
    except HfHubHTTPError as exc:  # the repository, the commit or a file is gone, or refused
        LOG.warning("%s can't be downloaded (%s)", name, type(exc).__name__)
        return None
    return path if verified_copy(path) else None


def _from_repo(model: str, name: str, *, offline: bool) -> Path:
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import RevisionNotFoundError

    patterns = files(name)
    tested = versions(name)
    if offline:
        for revision in tested:
            try:
                return Path(
                    snapshot_download(
                        name, revision=revision, allow_patterns=patterns, local_files_only=True
                    )
                )
            except Exception:  # noqa: BLE001 - an earlier version, or a copy from before the pin
                LOG.debug("%s isn't here at %s", name, revision)
    with outbound.download(f"the speech model {model}", offline=offline):
        for revision in () if offline else tested:
            try:
                return Path(
                    snapshot_download(
                        name, revision=revision, allow_patterns=patterns, local_files_only=False
                    )
                )
            except RevisionNotFoundError:
                LOG.warning("%s has taken its version %s away", name, revision[:10])
                if revision == tested[-1]:
                    raise
        return Path(
            snapshot_download(
                name, revision=None, allow_patterns=patterns, local_files_only=offline
            )
        )


def available(model: str) -> bool:
    """Installed and downloaded, so it can load without the network."""

    if not is_parakeet(model) or not runtime_installed():
        return False
    try:
        model_path(model, offline=True)
    except Exception:
        return False
    return True


def _v3_logmel(x: Any, cfg: Any, *, offset: float = 2**-24) -> Any:
    """Pinned v3 frontend. Isolate the log offset and keep MLX magnitude and normalization."""
    import mlx.core as mx
    from parakeet_mlx.audio import hanning, stft

    # The pinned MLX v3 config has zero pad_to, a Hann window and per-feature CMVN.
    # Retain the library's L1 magnitude here. A different spectrum is a separate experiment.
    if cfg.pad_to or cfg.window not in ("hann", "hanning") or cfg.normalize != "per_feature":
        raise ValueError("Unsupported experimental Parakeet v3 preprocessor")
    if cfg.preemph is not None:
        x = mx.concatenate([x[:1], x[1:] - cfg.preemph * x[:-1]])
    frames = stft(
        x, cfg.n_fft, cfg.hop_length, cfg.win_length, hanning(cfg.win_length).astype(x.dtype)
    )
    parts = mx.abs(mx.view(frames, mx.float32))
    spectrum = mx.power(parts[..., 0::2] + parts[..., 1::2], cfg.mag_power)
    features = mx.log(cfg._filterbanks @ spectrum.T + offset)
    centered = features - mx.mean(features, axis=1, keepdims=True)
    scaled = centered / (mx.std(features, axis=1, keepdims=True) + 1e-5)
    return scaled.T[None, ...]


class ParakeetTranscriber:
    """The Transcriber interface (load, transcribe, transcribe_samples) for Parakeet."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self._small_offset = (
            getattr(config, "experimental_v3_log_offset", False) is True
            and config.model == DEFAULT
            and use_mlx()
        )
        self._model: Any = None
        self._listener: own_words.Listener | None = None
        self._path: Path | None = None
        self._pcmm = pcmm.selected(config.model)
        self._lock = Lock()
        # MLX binds its GPU streams to the thread that made them, and live transcription runs
        # on its own thread: so every load and inference runs on this one worker, in turn.
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="talkies-parakeet")
        self._untimed = False  # this onnx-asr model failed to give word times when asked

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def backend(self) -> str:
        if self._pcmm:
            return "onnx/cpu-pcmm"
        return "mlx/gpu" if use_mlx() else "onnx/cpu-int8"

    def runtime_identity(self) -> dict[str, Any]:
        """What actually ran, for a benchmark to record. parakeet-mlx casts the weights to
        bfloat16 when it loads them; onnx-asr is given the int8 files."""

        from .transcriber import snapshot_revision

        if self._pcmm:
            return {
                "runtime": "onnx",
                "device": "cpu",
                "precision": "int8-per-channel-matmul-fp32-conv-int8-decoder",
                "repository": "local/parakeet-v3-pcmm",
                "revision": pcmm.FILES["encoder-model.onnx"],
            }
        mlx = use_mlx()
        return {
            "runtime": "mlx" if mlx else "onnx",
            "device": "gpu" if mlx else "cpu",
            "precision": "bfloat16" if mlx else "int8",
            "repository": repo_of(self.config.model, self._path),
            "revision": snapshot_revision(self._path),
            **({"experimental_log_offset": 2**-24} if self._small_offset else {}),
        }

    def load(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is None:
                self._worker.submit(self._load).result()

    def _load(self) -> None:
        if self._model is not None:
            return
        if self._pcmm:
            try:
                pcmm.verify(self._pcmm)
            except (OSError, ValueError) as exc:
                LOG.warning("PCMM verification failed (%s). Using shipped v3.", type(exc).__name__)
                self._pcmm = None
        path = self._pcmm
        if path is None:
            path, _offline = outbound.or_here(
                lambda offline: model_path(self.config.model, offline=offline), self.config.offline
            )
        self._path = path
        started = time.perf_counter()
        if use_mlx():
            from parakeet_mlx import from_pretrained

            self._model = from_pretrained(str(path))
        else:
            import onnx_asr

            options = None
            try:
                import onnxruntime

                options = onnxruntime_options(onnxruntime, self.config.cpu_threads)
            except ImportError:
                pass
            self._model = onnx_asr.load_model(
                f"nemo-{self.config.model}",
                str(path),
                quantization=None if self._pcmm else "int8",
                sess_options=options,
            )
        # The first run compiles the GPU kernels (about a second); do it now, while the user
        # is still speaking, rather than after they let go.
        import numpy as np

        self._recognise(np.zeros(SAMPLE_RATE, dtype=np.float32))
        _release_memory()
        LOG.info("Parakeet ready in %.1f s", time.perf_counter() - started)

    @property
    def streaming_supported(self) -> bool:
        return use_mlx() and not self._pcmm

    def open_stream(self) -> Any:
        """A separate cache on the model's existing worker, without changing its attention."""
        if not self.loaded or not self.streaming_supported:
            raise RuntimeError("Streaming needs a ready Parakeet model on Apple silicon")
        return _Stream(self)

    def transcribe(self, audio_path: Path) -> tuple[str, dict[str, object]]:
        from faster_whisper.audio import decode_audio

        from .transcriber import TranscriptionError

        try:
            samples = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
            segments = self.transcribe_samples(samples)
        except Exception as exc:
            raise TranscriptionError(f"Transcription failed: {exc}") from exc
        text = " ".join(text for _start, _end, text in segments)
        metadata: dict[str, object] = {
            "language": self.config.language,
            "duration": round(len(samples) / SAMPLE_RATE, 2),
            "model": self.config.model,
            "backend": self.backend,
        }
        return text.strip(), metadata

    def transcribe_samples(self, samples: Any) -> list[tuple[float, float, str]]:
        """Mono float32 samples at 16 kHz -> (start, end, text) segments."""

        from .transcriber import keep_heard

        self.load()
        segments = self._worker.submit(self._recognise_all, samples, own_words.wanted()).result()
        self._worker.submit(_release_memory)
        heard, _dropped = keep_heard([_Segment(*segment) for segment in segments])
        return [(segment.start, segment.end, segment.text) for segment in heard]

    def transcribe_words(
        self, samples: Any, *, careful: bool = False
    ) -> list[tuple[float, float, str, list[float] | None]]:
        """Segments with when each of their words starts (None where the model doesn't say).

        ``careful`` decodes with beam search on MLX: slower, for short audio that greedy
        decoding left without words. ONNX Runtime decodes greedily either way.
        """

        from .transcriber import keep_heard

        self.load()
        segments = self._worker.submit(
            self._recognise_all, samples, own_words.wanted(), words=True, careful=careful
        ).result()
        self._worker.submit(_release_memory)
        heard, _dropped = keep_heard([_Segment(*segment) for segment in segments])
        return [(segment.start, segment.end, segment.text, segment.words) for segment in heard]

    def close(self) -> None:
        """Let go of the model and the worker thread, so the memory is freed."""

        def drop() -> None:
            self._model = None
            self._listener = None
            _release_memory()

        with self._lock:
            self._worker.submit(drop).result()
            self._worker.shutdown(wait=True)

    def _recognise_all(
        self,
        samples: Any,
        listed: tuple[str, ...] = (),
        *,
        words: bool = False,
        careful: bool = False,
    ) -> list[tuple[float, float, str, list[float] | None]]:
        """``listed``: the user's words to check for (own_words.wanted, asked on the thread that
        wants the text, as this runs on the model's)."""

        # Pieces that overlap are joined by when their words start: without word times (an
        # onnx-asr that can't give them) they only meet.
        timed = use_mlx() or hasattr(self._model, "with_timestamps")
        later = False

        def recognise(audio: Any, careful: bool) -> list[chunks.Result]:
            nonlocal later
            if later:
                # A long file goes in many pieces; without this MLX kept every piece's buffers
                # (3.6 GB at the peak for three minutes, against 2.2 GB for a dictation).
                _release_memory()
            later = True
            part = len(audio) < len(samples)  # joined by its word times, wanted or not
            return self._recognise(audio, words=words or part, careful=careful, listed=listed)

        heard = chunks.hear(
            samples, recognise, lambda: timed and not self._untimed, careful=careful
        )
        # Join overlapping pieces using the original model times first. The last sentence
        # can extend into the trailing silence we added, even for a single short recording.
        duration = len(samples) / SAMPLE_RATE
        results = []
        for start, end, text, times in heard:
            start, end = chunks.within_audio(start, end, duration)
            if times:
                clamped = [min(duration, max(0.0, t)) for t in times]
                # The desktop app can pass these pieces through InTurns, which
                # checks for gaps again before joining a long recording.
                if isinstance(times, chunks.WordStarts):
                    times = chunks.WordStarts(
                        clamped, (t for t in times.inner if 0 <= t < duration)
                    )
                else:
                    times = clamped
            results.append((start, end, text, times))
        return results

    def _decode(self, mel: Any, *, careful: bool, listed: tuple[str, ...]) -> Any:
        """parakeet-mlx's own ``generate``, with the user's words checked before the text is made
        of its pieces."""

        if not careful and not listed:
            return self._model.generate(mel)[0]
        import mlx.core as mx
        from parakeet_mlx import Beam, DecodingConfig
        from parakeet_mlx.alignment import sentences_to_result, tokens_to_sentences

        config = DecodingConfig(decoding=Beam(beam_size=BEAM_SIZE)) if careful else DecodingConfig()
        if not listed:
            return self._model.generate(mel, decoding_config=config)[0]
        features, lengths = self._model.encoder(mel if mel.ndim == 3 else mel[None])
        mx.eval(features, lengths)
        tokens = self._model.decode(features, lengths, config=config)[0][0]
        try:
            if self._listener is None:
                self._listener = own_words.Listener(self._model)
            changes = self._listener.changes(features, tokens, listed)
            tokens = _rewritten(tokens, changes, self._model.vocabulary)
        except Exception:  # noqa: BLE001 - the text as it was heard is still good
            LOG.exception("Couldn't check for the user's words")
        return sentences_to_result(tokens_to_sentences(tokens, config.sentence))

    def _recognise(
        self,
        samples: Any,
        *,
        words: bool = False,
        careful: bool = False,
        listed: tuple[str, ...] = (),
    ) -> list[tuple[float, float, str, list[float] | None]]:
        import numpy as np

        duration = len(samples) / SAMPLE_RATE
        # Audio that stops mid-word (a key released early) made Parakeet on MLX invent an
        # ending ("Thursday be-" became "Thursday because we're going to be able to do it").
        # Half a second of silence after it lets the decoder stop where the speech stops.
        samples = np.concatenate([samples, np.zeros(TRAILING_SILENCE, dtype=np.float32)])
        if use_mlx():
            import mlx.core as mx
            from parakeet_mlx.audio import get_logmel

            frontend = _v3_logmel if self._small_offset else get_logmel
            mel = frontend(mx.array(samples), self._model.preprocessor_config)
            result = self._decode(mel, careful=careful, listed=listed)
            sentences = [
                (float(item.start), float(item.end), item.text, _word_starts(item.tokens))
                for item in result.sentences
            ]
            return sentences or [(0.0, duration, result.text, None)]
        if words and not self._untimed:
            # The same decoding, with when each token starts: one segment, words timed.
            try:
                result = self._model.with_timestamps().recognize(samples, sample_rate=SAMPLE_RATE)
                tokens = [
                    _Token(str(token), float(start))
                    for token, start in zip(
                        result.tokens or [], result.timestamps or [], strict=True
                    )
                ]
                if str(result.text).strip() and not tokens:
                    self._untimed = True  # text without token times: no word times from it
                return [(0.0, duration, str(result.text), _word_starts(tokens))]
            except Exception:  # noqa: BLE001 - an onnx-asr without timestamps: just the text
                LOG.debug("No word times from onnx-asr", exc_info=True)
                self._untimed = True
        text = str(self._model.recognize(samples, sample_rate=SAMPLE_RATE))
        return [(0.0, duration, text, None)]


def _rewritten(tokens: list[Any], changes: list[own_words.Change], vocabulary: list[str]) -> list:
    """parakeet-mlx's ``tokens`` with the ``changes``, each in the time of what it replaces."""

    from parakeet_mlx.alignment import AlignedToken

    result, done = [], 0
    for change in changes:
        old = tokens[change.first : change.last]
        start, each = old[0].start, (old[-1].end - old[0].start) / len(change.ids)
        result += tokens[done : change.first]
        result += [
            AlignedToken(
                piece,
                vocabulary[piece].replace("▁", " "),
                start + at * each,
                each,
                min(token.confidence for token in old),
            )
            for at, piece in enumerate(change.ids)
        ]
        done = change.last
    return [*result, *tokens[done:]]


def _release_memory() -> None:
    """Hand memory freed by a transcription back to the system. Runs on the worker thread.

    MLX keeps freed GPU buffers for reuse: the service held 4.1 GB idle instead of 1.3 GB (the
    weights and little else); clearing costs about 10 ms. On Linux glibc keeps freed heap the
    same way: malloc_trim took the peak from 1.08 to 0.93 GB and idle from 0.99 to 0.77 GB, in
    no measurable time.
    """

    if use_mlx():
        try:
            import mlx.core as mx
        except ImportError:  # MLX absent (tests forcing the MLX path on Linux): nothing to release
            return
        mx.clear_cache()
    elif sys.platform.startswith("linux"):
        import ctypes
        from contextlib import suppress

        with suppress(OSError, AttributeError):  # not glibc (musl)
            ctypes.CDLL("libc.so.6").malloc_trim(0)


def onnxruntime_options(onnxruntime: Any, configured_threads: int = 0) -> Any:
    """Session options measured on Parakeet int8 (48 clips, 10-core Mac).

    Against ONNX Runtime's defaults with 8 threads: 4 threads without spinning took 10.7 s
    instead of 14.3 s and a fifth of the CPU (0.47 CPU-seconds a clip, not 2.4), and idle
    threads no longer poll. Without the memory arena, idle memory fell by about 0.5 GB.
    """

    from .transcriber import cpu_threads

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = configured_threads or min(4, cpu_threads())
    options.inter_op_num_threads = 1
    options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
    options.enable_cpu_mem_arena = False
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return options


class _Segment:
    __slots__ = ("start", "end", "text", "words")

    def __init__(
        self, start: float, end: float, text: str, words: list[float] | None = None
    ) -> None:
        self.start, self.end, self.text, self.words = start, end, text, words


class _Token:
    __slots__ = ("text", "start")

    def __init__(self, text: str, start: float) -> None:
        self.text, self.start = text, start


def _word_starts(tokens: list[Any]) -> list[float] | None:
    """When each word of a sentence starts: a token beginning with a space starts a word.

    None when that doesn't give one time per word of the text (so nothing is split wrongly).
    """

    starts = []
    inner = []
    space = True  # a word starts at the first token, and after a space
    for token in tokens:
        text = str(token.text)
        if (space or text.startswith(" ")) and text.strip():
            starts.append(round(float(token.start), 2))
        elif any(c.isalnum() for c in text):
            # Spelling out a single code may take longer than a whole sentence.
            # A late punctuation mark alone is no evidence of speech.
            inner.append(float(token.start))
        if text.strip():
            space = text.endswith(" ")
        elif text:
            space = True
    text = "".join(str(token.text) for token in tokens)
    if not starts or len(starts) != len(text.split()):
        return None
    return chunks.WordStarts(starts, inner) if inner else starts


class _Stream:
    """Every MLX operation stays on the thread which loaded this model."""

    def __init__(self, engine: ParakeetTranscriber) -> None:
        self.engine = engine
        self.context = None
        self.closed = False
        try:
            self.engine._worker.submit(self._open).result(timeout=10)
        except Exception:
            self.close()
            raise

    def _open(self) -> None:
        self.context = self.engine._model.transcribe_stream(
            context_size=(256, 32), keep_original_attention=True
        )
        self.context.__enter__()

    def _add(self, samples: Any) -> str:
        import mlx.core as mx

        self.context.add_audio(mx.array(samples))
        return self.context.result.text.strip()

    def add(self, samples: Any) -> str:
        if self.closed:
            raise RuntimeError("The stream has ended")
        return self.engine._worker.submit(self._add, samples).result(timeout=10)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.engine._worker.submit(self._close)

    def _close(self) -> None:
        if self.context is not None:
            self.context.__exit__(None, None, None)
            self.context = None
