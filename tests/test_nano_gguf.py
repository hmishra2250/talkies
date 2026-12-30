"""Exercise the complete local GGUF selection, verification and worker boundary."""

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from talkies import nano, nano_native
from talkies.config import TranscriptionConfig
from talkies.transcriber import TranscriptionError, make_transcriber

MODEL = nano.NATIVE
WEIGHTS = b"pinned GGUF test weights"


def config():
    return TranscriptionConfig(model=MODEL, language="en", offline=True)


@pytest.fixture
def cached(tmp_path, monkeypatch):
    import huggingface_hub

    folder = tmp_path / "snapshots" / nano.revision(MODEL)
    folder.mkdir(parents=True)
    (folder / nano.NATIVE_FILE).write_bytes(WEIGHTS)
    monkeypatch.setitem(
        nano._WEIGHT_FILES, MODEL, (len(WEIGHTS), hashlib.sha256(WEIGHTS).hexdigest())
    )
    monkeypatch.setenv("TALKIES_NANO_MODEL", str(tmp_path / "untrusted"))
    monkeypatch.setenv("TALKIES_NANO_PYTHON", str(tmp_path / "wrong"))
    monkeypatch.setattr(nano_native, "unsupported", lambda: None)
    monkeypatch.setattr(nano_native, "runtime_installed", lambda: True)
    monkeypatch.setattr(nano_native, "library_path", lambda: tmp_path / "verified")
    calls = []

    def snapshot(repo, **options):
        assert repo == "handy-computer/cohere-transcribe-2.0-nano-gguf"
        assert options["revision"] == "e964315c3683c5c767418452ccce0819f455ac11"
        assert options["allow_patterns"] == ["cohere-transcribe-2.0-nano-Q4_K_M.gguf"]
        calls.append(options)
        if options.get("force_download"):
            assert not options["local_files_only"]
            (folder / nano.NATIVE_FILE).write_bytes(WEIGHTS)
        return str(folder)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    return folder, calls


def test_download_and_repair_never_runs_corrupt_model(cached, monkeypatch):
    folder, calls = cached
    assert nano.weights_bytes(MODEL) == 334_728_224
    assert nano.model_path(offline=False, model=MODEL) == folder
    assert not calls[-1]["local_files_only"]
    calls.clear()
    (folder / nano.NATIVE_FILE).write_bytes(b"x" * len(WEIGHTS))
    monkeypatch.setattr(nano.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("spawned"))
    engine = make_transcriber(config(), strict=True)
    with pytest.raises(TranscriptionError, match="failed verification"):
        engine.load()
    assert not nano.available(MODEL)
    assert all(c["local_files_only"] for c in calls)
    nano.model_path(offline=False, model=MODEL)
    assert calls[-1]["force_download"] and nano.available(MODEL)


def test_native_worker_uses_own_files_and_never_inherits_mlx_options(cached, monkeypatch):
    folder, calls = cached
    engine = make_transcriber(config(), strict=True)
    process = SimpleNamespace(stderr=[], poll=lambda: None)
    commands = []

    def spawn(command, **options):
        assert options["env"]["HF_HUB_OFFLINE"] == "1"
        commands.append(command)
        return process

    device = "gpu" if sys.platform == "darwin" else "cpu"
    ready = {"ready": True, "runtime_version": "0.6.0", "device": device, "fast": False}
    monkeypatch.setattr(nano.subprocess, "Popen", spawn)
    monkeypatch.setattr(engine, "_reply", lambda *_a, **_kw: ready)
    engine.load()
    (command,) = commands
    assert command[:2] == [sys.executable, "-I"]
    assert Path(command[2]).name == "nano_native_worker.py"
    assert command[3:] == [
        "--model",
        str(folder / nano.NATIVE_FILE),
        "--library",
        str(nano_native.library_path()),
        "--language",
        "en",
    ]
    assert all(c["local_files_only"] for c in calls)
    assert engine.runtime_identity() == {
        "repository": nano.repo(MODEL),
        "revision": nano.revision(MODEL),
        "device": device,
        "precision": "Q4_K_M",
        "runtime": "transcribe.cpp 0.6.0",
        "policy": "native-4bit",
    }


@pytest.mark.parametrize("seconds", [0, 1, 12, 60])
def test_digital_silence_never_loads_native_worker(seconds):
    engine = nano.NanoTranscriber(config())
    assert engine.transcribe_samples(np.zeros(seconds * 16000, np.float32)) == []
    stats = engine.take_stats()
    assert not engine.loaded and stats["pieces"] == 0
    assert stats["audio_seconds"] == seconds and stats["candidate"] == "native-4bit"


def test_quiet_nonzero_audio_reaches_recognizer(monkeypatch):
    engine = nano.NanoTranscriber(config())
    monkeypatch.setattr(engine, "load", lambda: None)
    monkeypatch.setattr(engine, "_recognise", lambda _: "about twenty four hours")
    assert engine.transcribe_samples(np.full(16000, 1e-7, np.float32)) == [
        (0.0, 1.0, "about 24 hours")
    ]


def test_loop_without_local_fallback_never_returns_invented_words(monkeypatch):
    engine = nano.NanoTranscriber(config())
    monkeypatch.setattr(engine, "load", lambda: None)
    monkeypatch.setattr(engine, "_recognise", lambda _: "So the remote " + "b " * 100)

    def unavailable():
        raise RuntimeError("no local fallback")

    monkeypatch.setattr(engine, "_fallback_engine", unavailable)
    with pytest.raises(TranscriptionError, match="repeated"):
        engine.transcribe_samples(np.ones(6 * 16000, np.float32))
    assert engine.take_stats()["fallback_failures"] == 1


def test_cli_repairs_same_size_damage_even_in_a_fresh_process(cached, capsys, monkeypatch):
    from talkies import cli, parakeet

    folder, calls = cached
    monkeypatch.setattr(parakeet, "available", lambda _: False)
    path = folder / nano.NATIVE_FILE
    path.write_bytes(b"x" * len(WEIGHTS))
    assert cli._download_model(MODEL) == 0
    assert path.read_bytes() == WEIGHTS
    assert any(c.get("force_download") for c in calls)
    capsys.readouterr()
    calls.clear()
    assert cli._download_model(MODEL) == 0
    assert "Already available offline" in capsys.readouterr().out
    assert all(c["local_files_only"] for c in calls)


@pytest.mark.parametrize("language", ["de-DE", "fr", "es", "it", "pt_BR", "NL", "pl"])
def test_native_beta_passes_explicit_base_language_to_worker(cached, monkeypatch, language):
    selected = TranscriptionConfig(
        model=MODEL, language=language, offline=True, native_language_beta=True
    )
    engine = make_transcriber(selected, strict=True)
    commands, stopped = [], []
    process = SimpleNamespace(stderr=[], poll=lambda: None)
    monkeypatch.setattr(
        nano.subprocess, "Popen", lambda command, **_kwargs: commands.append(command) or process
    )
    monkeypatch.setattr(engine, "_reply", lambda *_args, **_kwargs: {"ready": True, "fast": False})
    monkeypatch.setattr(nano, "_stop", lambda process, **_kwargs: stopped.append(process))
    engine.load()
    assert commands[0][-2:] == ["--language", language.lower().replace("_", "-").split("-")[0]]
    engine.close()
    assert stopped == [process] and not engine.loaded
    assert all(call["local_files_only"] for call in cached[1])


def test_disabled_beta_rejected_by_direct_engine_before_spawning(cached, monkeypatch):
    engine = nano.NanoTranscriber(TranscriptionConfig(model=MODEL, language="de"))
    monkeypatch.setattr(nano.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("spawned"))
    with pytest.raises(TranscriptionError, match="language selection"):
        engine.load()


@pytest.mark.parametrize("language", ["de", "fr", "es", "it", "pt", "nl", "pl"])
def test_native_beta_preserves_foreign_output_without_english_formatting(monkeypatch, language):
    from talkies import nano_policy

    engine = nano.NanoTranscriber(
        TranscriptionConfig(model=MODEL, language=language, native_language_beta=True)
    )
    monkeypatch.setattr(engine, "load", lambda: None)
    monkeypatch.setattr(engine, "_recognise", lambda _: "Le projet est twenty four hours.")
    monkeypatch.setattr(nano_policy, "format_text", lambda _: pytest.fail("English formatting"))
    assert engine.transcribe_samples(np.full(16000, 0.2, np.float32)) == [
        (0.0, 1.0, "Le projet est twenty four hours.")
    ]
    assert engine.take_stats()["formatter"] == 0
