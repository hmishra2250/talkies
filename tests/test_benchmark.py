from __future__ import annotations

import json
from pathlib import Path

import pytest

from talkies import benchmark
from talkies.benchmark import BenchmarkOptions, BenchmarkPair, run_benchmark, word_error_rate


def test_word_error_rate_ignores_case_and_simple_punctuation() -> None:
    assert word_error_rate("Hello, Talkies world", "hello talkies world") == 0.0
    assert word_error_rate("hello brave world", "hello world") == 1 / 3
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("", "extra words") == 1.0


def test_run_benchmark_reports_model_metrics_as_json(
    monkeypatch,
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")

    def fake_model_run(model: str, pairs: list[BenchmarkPair], options: BenchmarkOptions):
        assert pairs == [BenchmarkPair(audio_path=audio_path, reference_text="hello brave world")]
        assert options.offline is True
        return {
            "status": "ok",
            "model": model,
            "wer": 1 / 3 if model == "fast" else 0.0,
            "word_count": 3,
            "word_errors": 1 if model == "fast" else 0,
            "elapsed_seconds": 0.1,
            "peak_rss_mb": 42.0,
            "peak_rss_scope": "model_process",
            "cases": [{"metadata": {"backend": "fake"}}],
        }

    monkeypatch.setattr(benchmark, "_benchmark_model_isolated", fake_model_run)
    monkeypatch.setattr(benchmark, "_iso_utc_now", lambda: "2026-09-24T00:00:00Z")

    report = run_benchmark(
        [BenchmarkPair(audio_path=audio_path, reference_text="hello brave world")],
        ["fast", "accurate"],
    )

    assert report["started_at"] == "2026-09-24T00:00:00Z"
    assert report["options"]["offline"] is True
    assert report["models"][0]["model"] == "fast"
    assert report["models"][0]["wer"] == 1 / 3
    assert report["models"][0]["peak_rss_mb"] == 42.0
    assert report["models"][1]["model"] == "accurate"
    assert report["models"][1]["wer"] == 0.0
    assert report["models"][1]["cases"][0]["metadata"]["backend"] == "fake"

    encoded = benchmark.benchmark_to_json(report)
    assert json.loads(encoded) == report


def test_load_pairs_resolves_audio_relative_to_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "bench.json"
    manifest.write_text(
        json.dumps([{"audio": "audio/one.wav", "reference": "hello"}]),
        encoding="utf-8",
    )

    pairs = benchmark.load_pairs(manifest)

    assert pairs == [BenchmarkPair(audio_path=tmp_path / "audio/one.wav", reference_text="hello")]


def test_run_benchmark_validates_audio_exists(tmp_path: Path) -> None:
    missing = tmp_path / "missing.wav"

    with pytest.raises(ValueError, match="audio does not exist"):
        run_benchmark([BenchmarkPair(audio_path=missing, reference_text="hello")], ["small.en"])


def test_model_failure_is_reported_without_raising(monkeypatch, tmp_path: Path) -> None:
    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")

    class FailingTranscriber:
        def __init__(self, config, *, strict=False):
            self.config = config

        def transcribe(self, audio: Path):
            raise RuntimeError(f"{self.config.model} cannot load")

    monkeypatch.setattr(benchmark, "make_transcriber", FailingTranscriber)

    result = benchmark._benchmark_model_result(
        "broken",
        [BenchmarkPair(audio_path=audio_path, reference_text="hello")],
        BenchmarkOptions(),
    )

    assert result["status"] == "failed"
    assert result["model"] == "broken"
    assert result["error"] == "RuntimeError: broken cannot load"
    assert result["cases"] == []


def test_raw_word_error_rate_keeps_case_and_punctuation() -> None:
    assert word_error_rate("Hello, world.", "hello world", normalize=False) == 1.0
    assert word_error_rate("Hello, world.", "Hello, world.", normalize=False) == 0.0
    assert word_error_rate("Hello, world.", "hello world") == 0.0


def test_benchmark_model_reports_load_time_rtf_and_raw_wer(monkeypatch, tmp_path: Path) -> None:
    import wave

    audio_path = tmp_path / "two-seconds.wav"
    with wave.open(str(audio_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\0\0" * 32000)

    class FakeTranscriber:
        loads = 0

        def __init__(self, config, *, strict=False):
            self.config = config

        def load(self) -> None:
            FakeTranscriber.loads += 1

        def transcribe(self, audio: Path):
            return "hello brave world", {"duration": None}

    clock = iter([10.0, 10.5, 20.0, 21.0])
    monkeypatch.setattr(benchmark, "make_transcriber", FakeTranscriber)
    monkeypatch.setattr(benchmark.time, "perf_counter", lambda: next(clock))

    result = benchmark._benchmark_model(
        "fake",
        [BenchmarkPair(audio_path=audio_path, reference_text="Hello, brave world.")],
        BenchmarkOptions(),
    )

    assert FakeTranscriber.loads == 1
    assert result["load_seconds"] == 0.5
    assert result["wer"] == 0.0
    assert result["raw_wer"] == 2 / 3
    assert result["audio_seconds"] == 2.0
    assert result["real_time_factor"] == 0.5
    assert result["real_time_factor_median"] == 0.5
    assert result["cases"][0]["real_time_factor"] == 0.5
    assert result["cases"][0]["raw_word_errors"] == 2


def test_worker_timeout_scales_with_audio(tmp_path: Path) -> None:
    missing = BenchmarkPair(audio_path=tmp_path / "missing.wav", reference_text="x")

    assert benchmark._timeout_seconds([missing], BenchmarkOptions()) == 900.0
    assert benchmark._timeout_seconds([missing], BenchmarkOptions(timeout_seconds=5)) == 5
    assert benchmark._median([3.0, 1.0, 2.0, 4.0]) == 2.5
    assert benchmark._median([]) is None


def test_an_absent_parakeet_is_never_benchmarked_as_whisper(monkeypatch, tmp_path: Path) -> None:
    from talkies import parakeet, transcriber
    from talkies.config import TranscriptionConfig

    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")
    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda _name: True)
    whisper_runs = []
    monkeypatch.setattr(
        transcriber.Transcriber,
        "transcribe",
        lambda self, audio: whisper_runs.append(audio) or ("hello", {"model": "small.en"}),
    )

    # The app still lets Whisper stand in; a benchmark or compare asks strictly and is refused.
    assert transcriber.resolve_model(TranscriptionConfig(model="parakeet-tdt-0.6b-v3")) == (
        "small.en"
    )
    with pytest.raises(transcriber.ModelUnavailableError, match="parakeet-tdt-0.6b-v3"):
        transcriber.make_transcriber(
            TranscriptionConfig(model="parakeet-tdt-0.6b-v3", offline=True), strict=True
        )

    result = benchmark._benchmark_model_result(
        "parakeet-tdt-0.6b-v3",
        [BenchmarkPair(audio_path=audio_path, reference_text="hello")],
        BenchmarkOptions(offline=True),
    )

    assert result["status"] == "failed"
    assert "parakeet-tdt-0.6b-v3" in result["error"] and "download" in result["error"]
    assert result["cases"] == [] and whisper_runs == []


def test_online_a_named_parakeet_is_fetched_not_replaced(monkeypatch) -> None:
    from talkies import parakeet, transcriber
    from talkies.config import TranscriptionConfig

    monkeypatch.setattr(parakeet, "available", lambda _model: False)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    online = TranscriptionConfig(model="parakeet-tdt-0.6b-v2", offline=False)

    engine = transcriber.make_transcriber(online, strict=True)

    # Loading fetches the named model; if that fails, the load fails with it.
    assert isinstance(engine, parakeet.ParakeetTranscriber)
    assert engine.config.model == "parakeet-tdt-0.6b-v2"
    # Without its runtime it cannot run at all, online or not.
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: False)
    with pytest.raises(transcriber.ModelUnavailableError, match="runtime"):
        transcriber.make_transcriber(online, strict=True)


def test_a_model_that_answers_as_another_fails_the_benchmark(monkeypatch, tmp_path: Path) -> None:
    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")

    class SwappedTranscriber:
        def __init__(self, config, *, strict=False):
            self.config = config

        def transcribe(self, audio: Path):
            return "hello", {"model": "small.en", "backend": "cpu/int8"}

    monkeypatch.setattr(benchmark, "make_transcriber", SwappedTranscriber)

    result = benchmark._benchmark_model_result(
        "parakeet-tdt-0.6b-v3",
        [BenchmarkPair(audio_path=audio_path, reference_text="hello")],
        BenchmarkOptions(),
    )

    assert result["status"] == "failed"
    assert "small.en" in result["error"]


def test_each_result_records_which_model_ran_and_how(monkeypatch, tmp_path: Path) -> None:
    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")

    class FakeWhisper:
        def __init__(self, config, *, strict=False):
            from dataclasses import replace

            assert strict
            self.config = replace(config, model="small.en")

        def runtime_identity(self):
            return {
                "runtime": "ctranslate2",
                "device": "cpu",
                "precision": "int8",
                "repository": "Systran/faster-whisper-small.en",
                "revision": "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
            }

        def transcribe(self, audio: Path):
            return "hello", {"model": "small.en", "backend": "cpu/int8"}

    monkeypatch.setattr(benchmark, "make_transcriber", FakeWhisper)

    result = benchmark._benchmark_model(
        "whisper:small.en",
        [BenchmarkPair(audio_path=audio_path, reference_text="hello")],
        BenchmarkOptions(),
    )

    assert result["status"] == "ok"
    assert result["model"] == result["requested_model"] == "whisper:small.en"
    assert result["actual_model"] == "small.en"
    assert result["runtime"] == "ctranslate2"
    assert result["device"] == "cpu" and result["precision"] == "int8"
    assert result["revision"] == "d1d751a5f8271d482d14ca55d9e2deeebbae577f"


def test_unrelated_cyrillic_sentences_are_a_full_mismatch() -> None:
    assert word_error_rate("Привет, как дела?", "Сегодня идёт дождь") == 1.0
    assert word_error_rate("Привет, как дела?", "привет как дела") == 0.0
    assert benchmark._tokens("Ёлка — ЁЛКА") == ["ёлка", "ёлка"]


def test_accented_words_keep_their_letters() -> None:
    assert benchmark._tokens("Café naïve, Straße") == ["café", "naïve", "strasse"]
    # A decomposed accent (e + combining acute) reads as the composed letter.
    assert benchmark._tokens("café") == ["café"]
    assert word_error_rate("café", "cafe") == 1.0
    # Marks that are part of a letter in their script stay inside the word.
    assert benchmark._tokens("हिन्दी भाषा") == ["हिन्दी", "भाषा"]


def test_scripts_without_spaces_are_scored_by_characters(tmp_path: Path, monkeypatch) -> None:
    assert benchmark.error_unit("今天天气很好") == "character"
    assert benchmark.error_unit("ภาษาไทย") == "character"
    assert benchmark.error_unit("Hello there") == "word"
    assert word_error_rate("今天天气很好", "今天天气很好。") == 0.0
    assert word_error_rate("今天天气很好", "今天天气不好") == 1 / 6
    assert word_error_rate("今天天气很好", "我喜欢猫") == 1.0

    audio_path = tmp_path / "sample.wav"
    audio_path.write_bytes(b"not real wav data")

    class FakeTranscriber:
        def __init__(self, config, *, strict=False):
            self.config = config

        def transcribe(self, audio: Path):
            return "今天天气不好", {}

    monkeypatch.setattr(benchmark, "make_transcriber", FakeTranscriber)
    result = benchmark._benchmark_model(
        "fake",
        [BenchmarkPair(audio_path=audio_path, reference_text="今天天气很好")],
        BenchmarkOptions(language="zh"),
    )
    assert result["metric"] == "cer" and result["cases"][0]["metric"] == "cer"
    assert result["word_count"] == 6 and result["word_errors"] == 1


def test_english_tokens_are_what_they_were() -> None:
    old = __import__("re").compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")
    for text in (
        "Hello, Talkies world. I don't know; it's 5 o'clock.",
        "rock'n'roll -- e-mail: me@example.com, 3.5% of 1,200",
        "Don't 'quote' me—OK? It’s fine_ish.",
    ):
        assert benchmark._tokens(text) == old.findall(text.casefold())


def test_a_mac_benchmarks_each_model_in_a_fresh_interpreter(monkeypatch) -> None:
    import pickle

    # A forked child can't use Metal (MLX); the worker's arguments travel by pickle instead.
    monkeypatch.setattr(benchmark.sys, "platform", "darwin")
    monkeypatch.setattr(benchmark.mp, "get_all_start_methods", lambda: ["spawn", "fork"])
    assert benchmark._process_context().get_start_method() == "spawn"
    monkeypatch.setattr(benchmark.sys, "platform", "linux")
    assert benchmark._process_context().get_start_method() == "fork"
    pair = BenchmarkPair(audio_path=Path("a.wav"), reference_text="hello")
    assert pickle.loads(pickle.dumps((pair, BenchmarkOptions()))) == (pair, BenchmarkOptions())
