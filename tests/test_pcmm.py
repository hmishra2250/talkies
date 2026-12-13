import hashlib
import sys
from types import SimpleNamespace

import pytest

from talkies import parakeet, pcmm
from talkies.config import TranscriptionConfig


@pytest.fixture
def package(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(pcmm.ENV, str(tmp_path))
    hashes = {}
    for name in pcmm.FILES:
        (tmp_path / name).write_bytes(name.encode())
        hashes[name] = hashlib.sha256(name.encode()).hexdigest()
    monkeypatch.setattr(pcmm, "FILES", hashes)
    return tmp_path


def test_scoped_opt_in(package, monkeypatch):
    assert pcmm.selected(parakeet.DEFAULT) == package
    assert pcmm.selected(parakeet.PREVIOUS) is None
    monkeypatch.delenv(pcmm.ENV)
    assert pcmm.selected(parakeet.DEFAULT) is None
    monkeypatch.setenv(pcmm.ENV, "./model")
    assert pcmm.selected(parakeet.DEFAULT) is None
    monkeypatch.setattr(sys, "platform", "darwin")
    assert pcmm.selected(parakeet.DEFAULT) is None


@pytest.mark.parametrize("problem", ["missing", "extra", "corrupt", "link"])
def test_verify_before_model_load(package, problem, monkeypatch):
    pcmm.verify(package)
    path = package / "vocab.txt"
    if problem == "missing":
        path.unlink()
    elif problem == "extra":
        (package / "unexpected.onnx").touch()
    elif problem == "link":
        path.unlink()
        path.symlink_to(package / "config.json")
    else:
        path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        pcmm.verify(package)


@pytest.mark.parametrize("problem", ["relative", "nonexistent", "checksum"])
def test_bad_setting_uses_shipped_model(package, monkeypatch, problem, caplog):
    if problem == "relative":
        monkeypatch.setenv(pcmm.ENV, "./invalid")
    elif problem == "nonexistent":
        monkeypatch.setenv(pcmm.ENV, str(package / "missing"))
    else:
        (package / "encoder-model.onnx").write_bytes(b"changed")
    calls = []

    def load_model(model, path, **kwargs):
        calls.append((path, kwargs["quantization"]))
        return object()

    monkeypatch.setitem(sys.modules, "onnx_asr", SimpleNamespace(load_model=load_model))
    monkeypatch.setattr(parakeet, "model_path", lambda *a, **kw: package / "shipped")
    monkeypatch.setattr(parakeet.ParakeetTranscriber, "_recognise", lambda *_: [])
    engine = parakeet.ParakeetTranscriber(TranscriptionConfig(model=parakeet.DEFAULT))
    try:
        engine.load()
        assert engine.loaded
        assert calls == [(str(package / "shipped"), "int8")]
        assert engine.backend == "onnx/cpu-int8"
        assert engine.runtime_identity()["repository"] == parakeet.repo(parakeet.DEFAULT)
        assert "PCMM" in caplog.text
    finally:
        engine.close()


def test_reuse_digest_only_for_unchanged_files(package, monkeypatch):
    reads = []
    digest = hashlib.file_digest

    def tracked(stream, *args):
        reads.append(stream.name)
        return digest(stream, *args)

    monkeypatch.setattr(hashlib, "file_digest", tracked)
    pcmm.verify(package)
    pcmm.verify(package)
    assert len(reads) == 4
    path = package / "encoder-model.onnx"
    replacement = package / "new"
    replacement.write_bytes(b"x" * path.stat().st_size)
    replacement.replace(path)
    with pytest.raises(ValueError, match="checksum"):
        pcmm.verify(package)
    assert len(reads) == 5


@pytest.mark.parametrize("enabled", [True, False])
def test_loader_and_identity(package, monkeypatch, enabled):
    if not enabled:
        monkeypatch.delenv(pcmm.ENV)
    calls = []

    def load_model(model, path, **kwargs):
        calls.append((path, kwargs["quantization"]))
        return object()

    monkeypatch.setattr(parakeet, "model_path", lambda *a, **kw: package / "shipped")
    monkeypatch.setitem(sys.modules, "onnx_asr", SimpleNamespace(load_model=load_model))
    monkeypatch.setattr(parakeet.ParakeetTranscriber, "_recognise", lambda *_: [])
    engine = parakeet.ParakeetTranscriber(TranscriptionConfig(model=parakeet.DEFAULT))
    engine.load()
    engine.close()
    if enabled:
        assert calls == [(str(package), None)]
        assert engine.backend == "onnx/cpu-pcmm"
        assert engine.runtime_identity()["revision"] == pcmm.FILES["encoder-model.onnx"]
    else:
        assert calls == [(str(package / "shipped"), "int8")]
        assert engine.backend == "onnx/cpu-int8"
        assert engine.runtime_identity()["repository"] == parakeet.repo(parakeet.DEFAULT)
