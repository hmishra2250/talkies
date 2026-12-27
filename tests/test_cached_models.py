"""Existing speech files can be offered and selected without a download."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_service import service
from test_web_app import run_page

from talkies import parakeet, speech_model
from talkies.config import TranscriptionConfig, load_config


def snapshot(tmp_path, monkeypatch):
    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(speech_model, "on_disk", lambda name: name == parakeet.DEFAULT)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path / "cache"))
    repo, _ = speech_model.source(parakeet.DEFAULT)
    folder = Path(constants.HF_HUB_CACHE) / repo_folder_name(repo_id=repo, repo_type="model")
    folder = folder / "snapshots" / speech_model.revision(repo)
    folder.mkdir(parents=True)
    (folder / "config.json").write_text('{"model_type":"parakeet"}')
    (folder / "model.safetensors").write_bytes(b"test model bytes")
    monkeypatch.setattr(speech_model, "local_path", lambda name: folder)
    monkeypatch.setattr(speech_model, "fetch", lambda *a, **kw: pytest.fail("download"))
    return folder


def test_complete_known_snapshot_is_offered_without_exposing_paths(tmp_path, monkeypatch):
    folder = snapshot(tmp_path, monkeypatch)
    expected = sum(p.stat().st_size for p in folder.iterdir())
    assert speech_model.cached_copy(parakeet.DEFAULT) == expected
    choices = speech_model.cached_models(TranscriptionConfig(language="en"))
    assert choices == [{"value": parakeet.DEFAULT, "label": "Parakeet v3", "bytes": expected}]
    assert str(tmp_path) not in json.dumps(choices)
    assert speech_model.cached_models(TranscriptionConfig(language="hi")) == []


@pytest.mark.parametrize(
    "damage",
    ["missing", "empty", "invalid_config", "escaped_file", "wrong_revision", "escaped_repository"],
)
def test_an_incomplete_or_untrusted_copy_is_not_offered(tmp_path, monkeypatch, damage):
    folder = snapshot(tmp_path, monkeypatch)
    weights = folder / "model.safetensors"
    if damage == "missing":
        weights.unlink()
    elif damage == "empty":
        weights.write_bytes(b"")
    elif damage == "invalid_config":
        (folder / "config.json").write_text("[]")
    elif damage == "escaped_file":
        external = tmp_path / "outside"
        external.write_bytes(b"not a shared model")
        weights.unlink()
        weights.symlink_to(external)
    elif damage == "escaped_repository":
        root = folder.parent.parent
        moved = tmp_path / "external-repo"
        root.rename(moved)
        root.symlink_to(moved, target_is_directory=True)
    else:
        moved = folder.with_name("unexpected")
        folder.rename(moved)
        monkeypatch.setattr(speech_model, "local_path", lambda name: moved)
    assert speech_model.cached_models(TranscriptionConfig(language="en")) == []


def test_known_snapshot_is_rechecked_before_selecting(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    folder = snapshot(tmp_path, monkeypatch)
    instance.config.transcription.language = "en"
    instance.config.transcription.offline = False
    calls = []
    monkeypatch.setattr(instance, "_speech_changed", lambda: calls.append("changed"))
    assert instance.set_option("reuse_model", parakeet.DEFAULT)["ok"]
    assert instance.config.transcription.model == parakeet.DEFAULT
    assert load_config().transcription.model == parakeet.DEFAULT
    assert instance.config.transcription.offline is False
    assert load_config().transcription.local_model == parakeet.DEFAULT
    from talkies import transcriber

    assert transcriber.make_transcriber(instance.config.transcription).config.offline is True
    assert instance.config.transcription.offline is False
    (folder / "model.safetensors").unlink()
    with pytest.raises(ValueError, match="no longer available"):
        instance.set_option("reuse_model", parakeet.DEFAULT)
    assert calls == ["changed"]
    with pytest.raises(ValueError, match="no longer available"):
        instance.set_option("reuse_model", str(tmp_path))


def test_model_cards_escape_labels_and_choose_offline(tmp_path):
    result = run_page(
        tmp_path,
        """
S.speech = {model:"auto", cached_models:[
{value:"parakeet-tdt-0.6b-v3", label:"Parakeet <ready>", bytes:2500000000}]};
S.service = {state:"idle"};
S.step = "model";
H.routes["/api/options"] = ({body}) => ({ok:true,settings:{}});
H.routes["/api/speech"] = () => ({...S.speech,model:"parakeet-tdt-0.6b-v3"});
H.routes["/api/health"] = () => ({ok:true,service:S.service});
const card = cachedModelChoices(S.speech);
await reuseSpeechModel("parakeet-tdt-0.6b-v3");
return {card, sent:H.sent("/api/options").map(x=>x.body),
download:H.sent("/api/model/download").length, after:cachedModelChoices(S.speech)};
""",
    )
    assert "Parakeet &lt;ready&gt;" in result["card"]
    assert "no download" in result["card"] and "Use this model" in result["card"]
    assert result["sent"] == [{"key": "reuse_model", "value": parakeet.DEFAULT}]
    assert result["download"] == 0 and result["after"] == ""


def test_onnx_snapshot_uses_the_runtime_filenames(tmp_path, monkeypatch):
    folder = snapshot(tmp_path, monkeypatch)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    repo, _ = speech_model.source(parakeet.DEFAULT)
    folder = (
        Path(constants.HF_HUB_CACHE)
        / repo_folder_name(repo_id=repo, repo_type="model")
        / "snapshots"
        / speech_model.revision(repo)
    )
    folder.mkdir(parents=True)
    for name in [
        "config.json",
        "vocab.txt",
        "encoder-model.int8.onnx",
        "decoder_joint-model.int8.onnx",
    ]:
        (folder / name).write_text("{}")
    monkeypatch.setattr(speech_model, "local_path", lambda _: folder)
    assert speech_model.cached_copy(parakeet.DEFAULT) == 8
    (folder / "decoder_joint-model.int8.onnx").unlink()
    assert speech_model.cached_copy(parakeet.DEFAULT) is None


def test_shared_hub_blobs_are_reused(tmp_path, monkeypatch):
    folder = snapshot(tmp_path, monkeypatch)
    blob = folder.parent.parent.parent / "blobs" / "hash"
    blob.parent.mkdir()
    blob.write_bytes(b"shared weights")
    (folder / "model.safetensors").unlink()
    (folder / "model.safetensors").symlink_to(blob)
    assert speech_model.cached_copy(parakeet.DEFAULT)


def test_reuse_does_not_change_the_general_download_preference(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    snapshot(tmp_path, monkeypatch)
    instance.config.transcription.language = "en"
    instance.config.transcription.offline = False
    monkeypatch.setattr(instance, "_speech_changed", lambda: None)
    instance.set_option("reuse_model", parakeet.DEFAULT)
    assert instance.config.transcription.local_model == parakeet.DEFAULT
    instance.set_option("model", parakeet.DEFAULT)
    assert instance.config.transcription.local_model == ""
    assert instance.config.transcription.offline is False


def test_disappearing_local_model_keeps_its_fallback_offline(monkeypatch):
    from talkies import transcriber

    config = TranscriptionConfig(
        model=parakeet.DEFAULT, local_model=parakeet.DEFAULT, offline=False
    )
    monkeypatch.setattr(transcriber, "resolve_model", lambda *a, **kw: "small.en")
    engine = transcriber.make_transcriber(config)
    assert engine.config.offline is True
    assert config.offline is False
