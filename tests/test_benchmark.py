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
        def __init__(self, config):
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

        def __init__(self, config):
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
