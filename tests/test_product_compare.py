"""A comparison never treats missing, changed or failed inputs as perfect results."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "product_compare.py"
spec = importlib.util.spec_from_file_location("product_compare", SCRIPT)
bench = importlib.util.module_from_spec(spec)
if SCRIPT.exists():
    spec.loader.exec_module(bench)


def test_normalized_words_keep_negation_and_currency():
    assert bench.words("Don't deploy on Friday. $15,000") == bench.words(
        "Don't deploy on Friday, fifteen thousand dollars"
    )
    assert bench.words("deploy on Friday") != bench.words("Do not deploy on Friday")
    assert bench.words("fifteen thousand euros") != bench.words("fifteen thousand dollars")
    assert bench.words("3.14") == bench.words("three point one four")


def test_wer_counts_errors_and_insertions_in_silence():
    assert bench.errors(["one", "two", "three"], ["one", "three"]) == 1
    assert bench.errors([], ["hallucination"]) == 1
    assert bench.errors(["one"], ["two", "three"]) == 2


def test_facts_require_the_complete_phrase_and_respect_literal_case():
    fact = {"id": "do-not-deploy", "kind": "phrase", "any": ["do not deploy on Friday"]}
    assert bench.check_fact(fact, "Do not deploy on Friday.")
    assert not bench.check_fact(fact, "Do deploy on Friday.")
    exact = {"id": "flag", "kind": "literal", "any": ["--period 2026-10"]}
    assert bench.check_fact(exact, "python task.py --period 2026-10")
    assert not bench.check_fact(exact, "python task.py --. 2026-10")
    assert not bench.check_fact(exact, "python task.py --Period 2026-10")
    assert not bench.check_fact(exact, "python task.py --period 2026-100")


def test_literal_fact_does_not_match_inside_another_identifier():
    fact = {"id": "path", "kind": "literal", "any": ["src/ledger.py"]}
    assert bench.check_fact(fact, "Open src/ledger.py, please.")
    assert not bench.check_fact(fact, "Open oldsrc/ledger.py")
    assert not bench.check_fact(fact, "Open src/ledger.py.bak")


def test_scripted_reference_retains_all_critical_facts():
    fixture = bench.fixture_spec()
    assert len(fixture["meeting"]["turns"]) == 15
    meeting = " ".join(row["text"] for row in fixture["meeting"]["turns"])
    assert len(meeting.split()) == 193
    for case in fixture.values():
        reference = case.get("written_reference") or " ".join(t["text"] for t in case["turns"])
        assert all(bench.check_fact(fact, reference) for fact in case["facts"])


def test_results_pin_audio_and_failed_or_missing_cases_stay_unscored(tmp_path):
    audio = tmp_path / "clean.wav"
    audio.write_bytes(b"same audio")
    manifest = {
        "schema": 1,
        "cases": {
            "clean": {
                "audio": "clean.wav",
                "sha256": bench.digest(audio),
                "reference": "hello world",
                "facts": [],
            }
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    results = tmp_path / "results"
    results.mkdir()
    empty = bench.score(tmp_path)
    assert empty["rows"] == []
    assert empty["unscored"] == ["clean"]
    row = {
        "case": "clean",
        "product": "Example",
        "version": "1.0",
        "workflow": "file",
        "audio_sha256": bench.digest(audio),
        "manifest_sha256": bench.digest(tmp_path / "manifest.json"),
        "status": "failed",
        "text": None,
    }
    (results / "one.json").write_text(json.dumps(row))
    failed = bench.score(tmp_path)
    assert failed["rows"][0]["wer"] is None
    row.update(status="ok", text="")
    (results / "one.json").write_text(json.dumps(row))
    assert bench.score(tmp_path)["rows"][0]["wer"] == 1.0
    audio.write_bytes(b"changed audio")
    with pytest.raises(ValueError, match="audio changed"):
        bench.score(tmp_path)


def test_edited_manifest_invalidates_previous_outputs(tmp_path):
    (tmp_path / "clean.wav").write_bytes(b"same")
    manifest = {
        "schema": 1,
        "cases": {
            "clean": {
                "audio": "clean.wav",
                "sha256": bench.digest(tmp_path / "clean.wav"),
                "reference": "hello",
                "facts": [],
            }
        },
    }
    m = tmp_path / "manifest.json"
    m.write_text(json.dumps(manifest))
    bench.store_result(tmp_path, "clean", "App", "1.0", "file", "hello")
    manifest["cases"]["clean"]["reference"] = "different"
    m.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="manifest changed"):
        bench.score(tmp_path)


def test_import_is_explicit_and_cannot_silently_replace_a_result(tmp_path):
    (tmp_path / "clip.wav").write_bytes(b"clip")
    m = {
        "schema": 1,
        "cases": {
            "clean": {
                "audio": "clip.wav",
                "sha256": bench.digest(tmp_path / "clip.wav"),
                "reference": "hi",
                "facts": [],
            }
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ValueError, match="version"):
        bench.store_result(tmp_path, "clean", "App", "", "file", "hi")
    bench.store_result(tmp_path, "clean", "App", "1.0", "file", "hi")
    with pytest.raises(FileExistsError):
        bench.store_result(tmp_path, "clean", "App", "1.0", "file", "edited hi")
    assert bench.score(tmp_path)["rows"][0]["word_errors"] == 0


def test_audio_interruption_preserves_sample_count_and_overlaps():
    spec = {
        "turns": [{"speaker": "A", "text": "one"}, {"speaker": "B", "text": "two"}],
        "overlap_before": [1],
    }
    clean, _ = bench.compose(spec, [[2000] * 32000, [3000] * 32000], overlap=False)
    mixed, turns = bench.compose(spec, [[2000] * 32000, [3000] * 32000], overlap=True)
    assert turns[1]["start"] < turns[0]["end"]
    assert len(mixed[0]) < len(clean[0])
    assert len(mixed[0]) == len(mixed[1])


def test_variants_remain_distinct_and_silence_never_looks_perfect(tmp_path):
    (tmp_path / "silence.wav").write_bytes(b"silent")
    m = {
        "schema": 1,
        "cases": {
            "silence": {
                "audio": "silence.wav",
                "sha256": bench.digest(tmp_path / "silence.wav"),
                "reference": "",
                "facts": [],
            }
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    bench.store_result(tmp_path, "silence", "App", "1.0", "file", "", variant="one")
    bench.store_result(tmp_path, "silence", "App", "1.0", "file", "thank you", variant="two")
    rows = {row["variant"]: row for row in bench.score(tmp_path)["rows"]}
    assert rows["one"]["wer"] is None
    assert rows["one"]["silence_insertions"] == 0
    assert rows["two"]["wer"] is None
    assert rows["two"]["silence_insertions"] == 2


def test_stereo_uses_its_own_hash_and_cannot_be_changed_after_import(tmp_path):
    (tmp_path / "mono.wav").write_bytes(b"mono")
    stereo = tmp_path / "stereo.wav"
    stereo.write_bytes(b"two channels")
    m = {
        "schema": 1,
        "cases": {
            "clean": {
                "audio": "mono.wav",
                "sha256": bench.digest(tmp_path / "mono.wav"),
                "stereo_audio": "stereo.wav",
                "stereo_sha256": bench.digest(stereo),
                "reference": "hello",
                "facts": [],
            }
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    bench.store_result(tmp_path, "clean", "App", "1", "file", "hello")
    bench.store_result(tmp_path, "clean", "App", "1", "file", "hello", audio_kind="stereo")
    rows = {r["audio_kind"]: r for r in bench.score(tmp_path)["rows"]}
    assert rows["mono"]["audio_sha256"] != rows["stereo"]["audio_sha256"]
    assert rows["stereo"]["audio_sha256"] == bench.digest(stereo)
    stereo.write_bytes(b"different")
    with pytest.raises(ValueError, match="audio changed"):
        bench.score(tmp_path)


@pytest.mark.parametrize("failure", ["exit", "timeout"])
def test_talkies_runner_keeps_failed_attempts_and_isolates_config(tmp_path, monkeypatch, failure):
    (tmp_path / "audio.wav").write_bytes(b"audio")
    m = {
        "schema": 1,
        "cases": {
            "clean": {
                "audio": "audio.wav",
                "sha256": bench.digest(tmp_path / "audio.wav"),
                "reference": "hello",
                "facts": [],
            }
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(m))
    monkeypatch.setenv("XDG_CONFIG_HOME", "original-config")
    monkeypatch.setattr(bench.subprocess, "check_output", lambda *a, **kw: "Talkies 1.0\n")

    def run(command, **kwargs):
        assert command[1:4] == ["-m", "talkies", "transcribe"]
        assert command[-1] == "--written"
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        assert kwargs["env"]["XDG_CONFIG_HOME"] != "original-config"
        assert Path(kwargs["env"]["XDG_CONFIG_HOME"]).is_dir()
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 1)
        return SimpleNamespace(returncode=1, stdout="partial output", stderr="no model")

    monkeypatch.setattr(bench.subprocess, "run", run)
    args = Namespace(folder=tmp_path, model="missing-model", timeout=1, written=True)
    assert bench.run_talkies(args) == 1
    result = bench.score(tmp_path)["rows"][0]
    assert result["status"] == "failed"
    assert result["wer"] is None
    assert result["actual_model"] is None
    assert result["variant"] == "missing-model"


def test_replay_compares_the_same_stereo_audio_and_refuses_incomplete_results(
    tmp_path, monkeypatch
):
    from talkies import live, parakeet

    audio = tmp_path / "call.wav"
    bench.write_wav(audio, [[1] * 34000, [2] * 34000])
    case = {
        "stereo_audio": audio.name,
        "stereo_sha256": bench.digest(audio),
        "reference": "hello world",
        "spoken_reference": "hello world",
        "facts": [],
    }
    (tmp_path / "manifest.json").write_text(
        json.dumps({"schema": 1, "cases": {"clean": case, "interrupt": case}})
    )
    modes = []

    class FakeLive:
        healthy = True
        adaptive_chunks = 0
        adaptive_echo = False
        chunks = 1
        steps = 0

        def __init__(self, path, transcribe, **kw):
            assert path == audio and kw["read_seconds"] == 2 and kw["meeting"]
            self.partial = kw["by_channel"]
            modes.append((self.partial, kw["adaptive_channels"]))

        def step(self):
            self.steps += 1

        def finish(self):
            assert self.steps == 2
            return [SimpleNamespace(text="hello world")]

        def unread(self):
            return self.partial

    monkeypatch.setattr(live, "LiveTranscript", FakeLive)
    monkeypatch.setattr(live, "speech_finder", lambda _: None)
    monkeypatch.setattr(parakeet.ParakeetTranscriber, "load", lambda self: None)
    monkeypatch.setattr(
        parakeet.ParakeetTranscriber, "runtime_identity", lambda self: {"revision": "example"}
    )
    assert bench.main(["replay-meetings", str(tmp_path)]) == 1
    assert modes == [(False, False), (True, False), (False, True)] * 2
    rows = bench.score(tmp_path)["rows"]
    assert len(rows) == 6
    for row in rows:
        assert row["workflow"] == "meeting-replay"
        assert row["audio_kind"] == "stereo" and row["audio_sha256"] == case["stereo_sha256"]
        assert row["actual_model"] == parakeet.DEFAULT
        assert row["runtime"] == {"revision": "example"}
        if row["variant"] == "separate":
            assert row["status"] == "failed" and row["wer"] is None
        else:
            assert row["status"] == "ok" and row["wer"] == 0
