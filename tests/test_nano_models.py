"""Pinned Cohere variants load their own weights and keep accurate runtime identities."""

from __future__ import annotations

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from talkies import nano
from talkies.config import TranscriptionConfig
from talkies.transcriber import TranscriptionError


def _weights(tmp_path, monkeypatch, model):
    folder = tmp_path / model
    folder.mkdir()
    for name in nano.FILES:
        (folder / name).write_text("{}")
    layers = (24, 4) if model == nano.NANO_4BIT else (48, 8)
    config = {
        "model_type": "cohere_asr_v2",
        "quantization": {"bits": 4},
        "encoder_config": {"num_hidden_layers": layers[0]},
        "decoder_config": {"num_hidden_layers": layers[1]},
    }
    (folder / "config.json").write_text(json.dumps(config))
    data = model.encode()
    (folder / "model.safetensors").write_bytes(data)
    monkeypatch.setitem(nano._WEIGHT_FILES, model, (len(data), hashlib.sha256(data).hexdigest()))
    return folder


def test_conversions_are_distinct_pinned_choices():
    assert nano.MODELS == (nano.MODEL, nano.NANO_4BIT, nano.LARGE_4BIT, nano.NATIVE)
    assert all(nano.is_nano(model) for model in nano.MODELS)
    assert not nano.is_nano("cohere-other")
    assert not nano.is_nano(None)
    assert nano.repo(nano.NANO_4BIT) == "nativ-community/cohere-transcribe-2.0-nano-4bit"
    assert nano.revision(nano.NANO_4BIT) == "eca8f6ddd116824c1f1c1b98bbf8742d90f1c8df"
    assert nano.repo(nano.LARGE_4BIT) == "nativ-community/cohere-transcribe-2.0-4bit"
    assert nano.revision(nano.LARGE_4BIT) == "46ce3bb1af85663f7e4fdb051325b734f49a3a26"
    assert nano.weights_bytes(nano.NANO_4BIT) == 366_963_679
    assert nano.weights_bytes(nano.LARGE_4BIT) == 1_625_645_050
    assert nano.label(nano.LARGE_4BIT) == "Cohere Large 4-bit"
    assert nano.repo() == nano.REPO and nano.revision() == nano.REVISION


@pytest.mark.parametrize("model", [nano.NANO_4BIT, nano.LARGE_4BIT])
def test_variant_download_uses_its_pin_and_ignores_legacy_override(tmp_path, monkeypatch, model):
    import huggingface_hub

    folder = _weights(tmp_path, monkeypatch, model)
    monkeypatch.setenv("TALKIES_NANO_MODEL", str(tmp_path / "legacy"))
    calls = []

    def snapshot(repo, **kwargs):
        calls.append((repo, kwargs))
        return str(folder)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    assert nano.model_path(model=model, offline=False) == folder
    assert calls == [
        (
            nano.repo(model),
            {
                "revision": nano.revision(model),
                "allow_patterns": nano.FILES,
                "local_files_only": True,
            },
        ),
        (
            nano.repo(model),
            {
                "revision": nano.revision(model),
                "allow_patterns": nano.FILES,
                "local_files_only": False,
            },
        ),
    ]
    assert nano.model_path() == tmp_path / "legacy"
    (folder / "model.safetensors").write_bytes(b"corrupt")
    with pytest.raises(RuntimeError, match="failed verification"):
        nano.model_path(model=model, offline=False)


def test_installing_nano_does_not_make_large_available(tmp_path, monkeypatch):
    import huggingface_hub

    folder = _weights(tmp_path, monkeypatch, nano.NANO_4BIT)
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda *_args, **_kw: folder)
    assert nano.available(nano.NANO_4BIT)
    assert not nano.available(nano.LARGE_4BIT)
    assert not nano.local_fast(folder, nano.LARGE_4BIT)


def test_new_nano_uses_fast_reader_without_environment_override(tmp_path, monkeypatch):
    folder = _weights(tmp_path, monkeypatch, nano.NANO_4BIT)
    assert nano.local_fast(folder, nano.NANO_4BIT)
    assert not nano.local_fast(folder)
    assert not nano.local_fast(folder, nano.LARGE_4BIT)


@pytest.mark.parametrize("model", [nano.NANO_4BIT, nano.LARGE_4BIT])
def test_start_uses_requested_weights_and_decoder(tmp_path, monkeypatch, model):
    folder = _weights(tmp_path, monkeypatch, model)
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    paths = []

    def model_path(**kwargs):
        paths.append(kwargs)
        return folder

    monkeypatch.setattr(nano, "model_path", model_path)
    monkeypatch.setenv("TALKIES_NANO_PYTHON", sys.executable)
    commands = []
    process = SimpleNamespace(stderr=[], poll=lambda: None)

    def popen(command, **_kwargs):
        commands.append(command)
        return process

    monkeypatch.setattr(nano.subprocess, "Popen", popen)
    engine = nano.NanoTranscriber(TranscriptionConfig(model=model, language="en", offline=True))
    monkeypatch.setattr(
        engine, "_reply", lambda *_args, **_kw: {"ready": True, "fast": model == nano.NANO_4BIT}
    )
    engine.load()
    assert str(folder) in commands[0]
    assert ("--fast" in commands[0]) == (model == nano.NANO_4BIT)
    assert paths and all(call == {"offline": True, "model": model} for call in paths)
    identity = engine.runtime_identity()
    assert identity["precision"] == "4bit"
    assert identity["repository"] == nano.repo(model)
    assert identity["policy"] == ("fast-4bit" if model == nano.NANO_4BIT else "large-4bit")


def test_corrupt_cached_weights_never_start_worker(tmp_path, monkeypatch):
    model = nano.NANO_4BIT
    folder = _weights(tmp_path, monkeypatch, model)
    original = (folder / "model.safetensors").read_bytes()
    (folder / "model.safetensors").write_bytes(b"x" * len(original))
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    monkeypatch.setattr(nano, "model_path", lambda **_kwargs: folder)
    monkeypatch.setattr(nano.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("started worker"))
    assert nano.weights_here(model)  # Picker polling does not hash a 367 MB file.
    engine = nano.NanoTranscriber(TranscriptionConfig(model=model, language="en", offline=True))
    with pytest.raises(TranscriptionError, match="failed verification"):
        engine.load()
    assert not nano.weights_here(model)


@pytest.mark.parametrize("short", [False, True])
def test_explicit_download_can_replace_rejected_cached_weights(tmp_path, monkeypatch, short):
    import huggingface_hub

    model = nano.NANO_4BIT
    folder = _weights(tmp_path, monkeypatch, model)
    path = folder / "model.safetensors"
    valid = path.read_bytes()
    path.write_bytes(b"x" if short else b"x" * len(valid))
    with pytest.raises(RuntimeError, match="failed verification"):
        nano._verify_weights(folder, model)
    calls = []

    def snapshot(_repo, **kwargs):
        calls.append(kwargs)
        if kwargs.get("force_download"):
            path.write_bytes(valid)
        return str(folder)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    assert not nano.weights_here(model)
    assert calls[-1]["local_files_only"] is True
    assert nano.model_path(offline=False, model=model) == folder
    assert calls[-1].get("force_download") is True
    assert nano.weights_here(model)


def test_first_explicit_download_handles_an_empty_cache(tmp_path, monkeypatch):
    import huggingface_hub

    model = nano.NANO_4BIT
    folder = _weights(tmp_path, monkeypatch, model)
    calls = []

    def snapshot(_repo, **kwargs):
        calls.append(kwargs)
        if kwargs["local_files_only"]:
            raise FileNotFoundError("no local snapshot")
        return str(folder)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    assert nano.model_path(model=model, offline=False) == folder
    assert [call["local_files_only"] for call in calls] == [True, False]
    assert not calls[-1].get("force_download")


def test_integrity_cache_invalidates_after_same_length_mutation(tmp_path, monkeypatch):
    folder = _weights(tmp_path, monkeypatch, nano.NANO_4BIT)
    nano._verify_weights(folder, nano.NANO_4BIT)
    original = (folder / "model.safetensors").read_bytes()
    (folder / "model.safetensors").write_bytes(b"x" * len(original))
    with pytest.raises(RuntimeError, match="failed verification"):
        nano._verify_weights(folder, nano.NANO_4BIT)


def test_weight_verification_rechecks_recent_unchanged_metadata(tmp_path, monkeypatch):
    """A filesystem can give consecutive writes the same timestamps."""
    model = nano.NANO_4BIT
    folder = _weights(tmp_path, monkeypatch, model)
    path = folder / "model.safetensors"
    fingerprint = nano._fingerprint(path)
    monkeypatch.setattr(nano.time, "time_ns", lambda: max(fingerprint[-2:]) + 100_000_000)
    monkeypatch.setattr(nano, "_fingerprint", lambda _path: fingerprint)
    nano._verify_weights(folder, model)

    path.write_bytes(b"x" * fingerprint[1])
    assert path.stat().st_ino == fingerprint[0]
    assert path.stat().st_size == fingerprint[1]
    with pytest.raises(RuntimeError, match="failed verification"):
        nano._verify_weights(folder, model)


def test_weight_verification_caches_settled_metadata(tmp_path, monkeypatch):
    folder = _weights(tmp_path, monkeypatch, nano.NANO_4BIT)
    path = folder / "model.safetensors"
    fingerprint = nano._fingerprint(path)
    now = max(fingerprint[-2:]) + 3_000_000_000
    monkeypatch.setattr(nano.time, "time_ns", lambda: now)
    original = nano.hashlib.sha256
    calls = []

    def sha256(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(nano.hashlib, "sha256", sha256)
    nano._verify_weights(folder, nano.NANO_4BIT)
    nano._verify_weights(folder, nano.NANO_4BIT)
    assert len(calls) == 1


@pytest.mark.parametrize("timestamp", [0, 1_000_000_000, 4_000_000_000, 5_000_000_000])
def test_timestamp_cache_requires_settled_positive_past_times(monkeypatch, timestamp):
    monkeypatch.setattr(nano.time, "time_ns", lambda: 4_000_000_000)
    assert nano.timestamps_settled(timestamp, timestamp) is (timestamp == 1_000_000_000)
