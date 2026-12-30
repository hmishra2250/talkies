from __future__ import annotations

import json
import multiprocessing as mp
import queue
import re
import sys
import time
import unicodedata
import wave
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import TranscriptionConfig
from .transcriber import candidates, make_transcriber

try:
    import resource
except ImportError:  # pragma: no cover - resource is unavailable on Windows.
    resource = None

# Scripts written without spaces between words: Chinese, Japanese, Thai, Lao, Burmese and
# Khmer. Their words cannot be told apart from the text alone, so a reference in one of them
# is scored by characters (CER) instead of words.
UNSPACED_SCRIPT = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u31f0-\u31ff"
    "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003134f]"
)


@dataclass(frozen=True, slots=True)
class BenchmarkPair:
    audio_path: Path
    reference_text: str


@dataclass(frozen=True, slots=True)
class BenchmarkOptions:
    device: str = "auto"
    compute_type: str = "auto"
    language: str | None = "en"
    beam_size: int = 1
    vad_filter: bool = True
    initial_prompt: str = ""
    offline: bool = True
    # None scales the per-model worker deadline with the total audio duration.
    timeout_seconds: float | None = None
    native_language_beta: bool = False


def word_error_rate(reference: str, hypothesis: str, *, normalize: bool = True) -> float:
    """Word error rate; ``normalize=False`` keeps case and punctuation (raw WER). A reference
    in a script written without spaces is scored by characters instead (see error_unit)."""
    if normalize:
        unit = error_unit(reference)
        reference_words = _tokens(reference, unit)
        hypothesis_words = _tokens(hypothesis, unit)
    else:
        reference_words = _raw_tokens(reference)
        hypothesis_words = _raw_tokens(hypothesis)
    if not reference_words:
        return 0.0 if not hypothesis_words else 1.0
    return _edit_distance(reference_words, hypothesis_words) / len(reference_words)


def run_benchmark(
    pairs: Iterable[BenchmarkPair],
    model_names: Iterable[str],
    options: BenchmarkOptions | None = None,
) -> dict[str, Any]:
    benchmark_pairs = list(pairs)
    models = list(model_names)
    if not benchmark_pairs:
        raise ValueError("At least one benchmark pair is required")
    if not models:
        raise ValueError("At least one model name is required")

    options = options or BenchmarkOptions()
    _validate_pairs(benchmark_pairs)
    started_at = _iso_utc_now()
    results = [_benchmark_model_isolated(model, benchmark_pairs, options) for model in models]
    return {
        "schema_version": 1,
        "started_at": started_at,
        "options": {
            "device": options.device,
            "compute_type": options.compute_type,
            "language": options.language,
            "beam_size": options.beam_size,
            "vad_filter": options.vad_filter,
            "initial_prompt": options.initial_prompt,
            "offline": options.offline,
            "timeout_seconds": options.timeout_seconds,
        },
        "models": results,
    }


def benchmark_to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def load_pairs(path: Path) -> list[BenchmarkPair]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("Benchmark manifest must be a JSON array")
    pairs: list[BenchmarkPair] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ValueError(f"Benchmark manifest item {index} must be an object")
        try:
            audio = item["audio"]
            reference = item["reference"]
        except KeyError as exc:
            raise ValueError(f"Benchmark manifest item {index} is missing {exc.args[0]!r}") from exc
        pairs.append(BenchmarkPair((path.parent / str(audio)).expanduser(), str(reference)))
    return pairs


def write_report(report: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(benchmark_to_json(report), encoding="utf-8")


def _benchmark_model(
    model_name: str,
    pairs: list[BenchmarkPair],
    options: BenchmarkOptions,
) -> dict[str, Any]:
    config = TranscriptionConfig(
        model=model_name,
        device=options.device,
        compute_type=options.compute_type,
        language=options.language,
        beam_size=options.beam_size,
        vad_filter=options.vad_filter,
        initial_prompt=options.initial_prompt,
        native_language_beta=options.native_language_beta,
        offline=options.offline,
    )
    # Strict: a model that is not here (offline) or cannot be fetched (online) fails the run,
    # rather than letting Whisper stand in and score under the requested name.
    transcriber = make_transcriber(config, strict=True)
    actual_model = transcriber.config.model
    if model_name != "auto" and actual_model != candidates(config)[0]:
        raise RuntimeError(f"{model_name} was asked for, but {actual_model} would run")
    load_seconds: float | None = None
    load = getattr(transcriber, "load", None)
    if callable(load):
        started = time.perf_counter()
        load()
        load_seconds = time.perf_counter() - started
    case_results = []
    total_words = 0
    total_errors = 0
    total_raw_words = 0
    total_raw_errors = 0
    total_elapsed = 0.0
    total_audio = 0.0
    timed_elapsed = 0.0
    case_rtfs: list[float] = []
    peak_rss_mb: float | None = None
    units: set[str] = set()
    for pair in pairs:
        started = time.perf_counter()
        text, metadata = transcriber.transcribe(pair.audio_path)
        elapsed = time.perf_counter() - started
        # The engine says which model it ran; a different one means its words are not the
        # requested model's, whatever swapped it in.
        ran = metadata.get("model") if isinstance(metadata, dict) else None
        if ran is not None and ran != actual_model:
            raise RuntimeError(f"{model_name} was asked for, but {ran} ran")
        unit = error_unit(pair.reference_text)
        units.add(unit)
        reference_words = _tokens(pair.reference_text, unit)
        errors = _edit_distance(reference_words, _tokens(text, unit))
        words = len(reference_words)
        raw_reference = _raw_tokens(pair.reference_text)
        raw_errors = _edit_distance(raw_reference, _raw_tokens(text))
        raw_words = len(raw_reference)
        audio_seconds = _audio_seconds(pair.audio_path, metadata)
        rtf = elapsed / audio_seconds if audio_seconds else None
        total_words += words
        total_errors += errors
        total_raw_words += raw_words
        total_raw_errors += raw_errors
        total_elapsed += elapsed
        if audio_seconds and rtf is not None:
            total_audio += audio_seconds
            timed_elapsed += elapsed
            case_rtfs.append(rtf)
        peak_rss_mb = _peak_rss_mb()
        case_results.append(
            {
                "audio": str(pair.audio_path),
                "reference": pair.reference_text,
                "hypothesis": text,
                "metric": _METRICS[unit],
                "word_count": words,
                "word_errors": errors,
                "wer": _ratio(errors, words),
                "raw_word_count": raw_words,
                "raw_word_errors": raw_errors,
                "raw_wer": _ratio(raw_errors, raw_words),
                "elapsed_seconds": elapsed,
                "audio_seconds": audio_seconds,
                "real_time_factor": rtf,
                "peak_rss_mb": peak_rss_mb,
                "metadata": metadata,
            }
        )
    # Read after the run: a Whisper that gave up on CUDA has moved to the CPU by now.
    identity = getattr(transcriber, "runtime_identity", None)
    runtime = identity() if callable(identity) else {}
    return {
        "status": "ok",
        "model": model_name,
        "requested_model": model_name,
        "actual_model": actual_model,
        "runtime": runtime.get("runtime"),
        "device": runtime.get("device"),
        "precision": runtime.get("precision"),
        "repository": runtime.get("repository"),
        "revision": runtime.get("revision"),
        # "wer", "cer", or "wer+cer" when some references are scored by words and some by
        # characters; word_count and word_errors then count both units together.
        "metric": "+".join(_METRICS[unit] for unit in ("word", "character") if unit in units),
        "wer": _ratio(total_errors, total_words),
        "word_count": total_words,
        "word_errors": total_errors,
        "raw_wer": _ratio(total_raw_errors, total_raw_words),
        "raw_word_count": total_raw_words,
        "raw_word_errors": total_raw_errors,
        "load_seconds": load_seconds,
        "elapsed_seconds": total_elapsed,
        "audio_seconds": total_audio,
        "real_time_factor": timed_elapsed / total_audio if total_audio else None,
        "real_time_factor_median": _median(case_rtfs),
        "real_time_factor_max": max(case_rtfs) if case_rtfs else None,
        "peak_rss_mb": peak_rss_mb,
        "peak_rss_scope": "model_process",
        "cases": case_results,
    }


def _benchmark_model_isolated(
    model_name: str,
    pairs: list[BenchmarkPair],
    options: BenchmarkOptions,
) -> dict[str, Any]:
    context = _process_context()
    if context is None:
        result = _benchmark_model_result(model_name, pairs, options)
        if result["status"] == "ok":
            result["peak_rss_scope"] = "process_lifetime_not_comparable"
        return result

    result_queue = context.Queue(maxsize=1)
    process = context.Process(
        target=_benchmark_model_worker,
        args=(model_name, pairs, options, result_queue),
    )
    process.start()
    deadline = time.monotonic() + _timeout_seconds(pairs, options)
    result = None
    while time.monotonic() < deadline:
        try:
            result = result_queue.get(timeout=0.5)
            break
        except queue.Empty:
            if not process.is_alive():
                break
    process.join(timeout=2)
    if process.is_alive():
        process.terminate()
        process.join(timeout=2)
    result_queue.close()
    if result is None:
        result = {
            "status": "failed",
            "model": model_name,
            "requested_model": model_name,
            "error": f"Benchmark worker exited or timed out with status {process.exitcode}",
            "cases": [],
        }
    if result.get("status") == "ok":
        result["peak_rss_scope"] = "model_process"
    return result


def _benchmark_model_worker(
    model_name: str,
    pairs: list[BenchmarkPair],
    options: BenchmarkOptions,
    result_queue: mp.Queue,
) -> None:
    result_queue.put(_benchmark_model_result(model_name, pairs, options))


def _benchmark_model_result(
    model_name: str,
    pairs: list[BenchmarkPair],
    options: BenchmarkOptions,
) -> dict[str, Any]:
    try:
        return _benchmark_model(model_name, pairs, options)
    except Exception as exc:
        return {
            "status": "failed",
            "model": model_name,
            "requested_model": model_name,
            "error": f"{type(exc).__name__}: {exc}",
            "cases": [],
        }


def _process_context() -> mp.context.BaseContext | None:
    """How each model's worker process starts. On macOS a fresh interpreter (spawn): a forked
    child can't use Metal, so MLX failed there ("Unable to reach MTLCompilerService") and
    Parakeet could not be benchmarked at all."""

    methods = mp.get_all_start_methods()
    if sys.platform == "darwin" and "spawn" in methods:
        return mp.get_context("spawn")
    if "fork" in methods:
        return mp.get_context("fork")
    return None


def _validate_pairs(pairs: list[BenchmarkPair]) -> None:
    for index, pair in enumerate(pairs):
        if not pair.audio_path.exists():
            raise ValueError(f"Benchmark pair {index} audio does not exist: {pair.audio_path}")
        if not pair.audio_path.is_file():
            raise ValueError(f"Benchmark pair {index} audio is not a file: {pair.audio_path}")


_METRICS = {"word": "wer", "character": "cer"}


def error_unit(reference: str) -> str:
    """What a reference is scored in: "character" for a script written without spaces
    (Chinese, Japanese, Thai...), else "word"."""

    text = unicodedata.normalize("NFKC", reference)  # half-width katakana, for one
    return "character" if UNSPACED_SCRIPT.search(text) else "word"


def _tokens(text: str, unit: str = "word") -> list[str]:
    """The words (or characters) compared, after NFKC and casefolding: letters, digits and the
    marks that belong to them, in any script, with an apostrophe kept inside a word (don't).
    Punctuation and spacing do not count. Accents are kept: café and cafe are different words.
    For English this is the [a-z0-9]+('[a-z0-9]+)? the benchmark always used."""

    text = unicodedata.normalize("NFKC", text).casefold()
    if unit == "character":
        characters: list[str] = []
        for char in text:
            kind = unicodedata.category(char)[0]
            if kind == "M" and characters:
                characters[-1] += char  # a vowel sign or tone mark belongs to its letter
            elif kind in "LN":
                characters.append(char)
        return characters
    words: list[str] = []
    word = ""
    for index, char in enumerate(text):
        # One apostrophe between letters stays in the word (don't, o'clock), as before.
        inner_apostrophe = (
            char == "'"
            and word
            and "'" not in word
            and index + 1 < len(text)
            and _word_character(text[index + 1])
        )
        if _word_character(char) or inner_apostrophe:
            word += char
        elif word:
            words.append(word)
            word = ""
    if word:
        words.append(word)
    return words


def _word_character(char: str) -> bool:
    # Letters, digits, and the combining marks of scripts such as Devanagari, which Python's
    # \w leaves out and would split a word at.
    return unicodedata.category(char)[0] in "LMN"


def _raw_tokens(text: str) -> list[str]:
    return text.split()


def _wav_seconds(path: Path) -> float | None:
    try:
        with wave.open(str(path)) as audio:
            return audio.getnframes() / audio.getframerate()
    except (wave.Error, EOFError, OSError, ZeroDivisionError):
        return None


def _audio_seconds(path: Path, metadata: dict[str, Any]) -> float | None:
    duration = metadata.get("duration") if isinstance(metadata, dict) else None
    if isinstance(duration, int | float) and duration > 0:
        return float(duration)
    return _wav_seconds(path)


def _timeout_seconds(pairs: list[BenchmarkPair], options: BenchmarkOptions) -> float:
    if options.timeout_seconds is not None:
        return options.timeout_seconds
    audio = sum(_wav_seconds(pair.audio_path) or 0.0 for pair in pairs)
    return max(900.0, 300.0 + 4.0 * audio)


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _edit_distance(left: list[str], right: list[str]) -> int:
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for row_index, left_word in enumerate(left, start=1):
        current = [row_index]
        for column_index, right_word in enumerate(right, start=1):
            substitution = previous[column_index - 1] + (left_word != right_word)
            insertion = current[column_index - 1] + 1
            deletion = previous[column_index] + 1
            current.append(min(substitution, insertion, deletion))
        previous = current
    return previous[-1]


def _ratio(errors: int, words: int) -> float:
    return 0.0 if words == 0 and errors == 0 else errors / max(1, words)


def _peak_rss_mb() -> float | None:
    if resource is None:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = 1024 if sys.platform != "darwin" else 1024 * 1024
    return rss / divisor


def _iso_utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
