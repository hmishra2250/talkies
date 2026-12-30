"""The native Nano experiment uses its own runtime and remains an explicit choice."""

from types import SimpleNamespace

import pytest

from talkies import cli, nano, qwen, speech_model, transcriber
from talkies.config import TranscriptionConfig


@pytest.fixture
def native(tmp_path, monkeypatch):
    installed = []
    runtime = SimpleNamespace(
        unsupported=lambda: None,
        runtime_installed=lambda: False,
        runtime_bytes=lambda: 20_000_000,
        runtime_dir=lambda: tmp_path / "native-runtime",
        install_runtime=lambda **kwargs: installed.append(kwargs),
        installs=installed,
    )
    original = nano.runtime_for
    monkeypatch.setattr(
        nano, "runtime_for", lambda model: runtime if model == nano.NATIVE else original(model)
    )
    monkeypatch.setattr(nano, "unsupported", lambda: "MLX unavailable")
    monkeypatch.setattr(speech_model, "on_disk", lambda _model: False)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    return runtime


def test_native_choice_has_separate_runtime_and_explicit_experimental_label(native, monkeypatch):
    monkeypatch.setattr(qwen, "find_uv", lambda: None)
    choices = {item["value"]: item for item in speech_model.model_choices(TranscriptionConfig())}
    choice = choices[nano.NATIVE]
    assert speech_model.runtime_of(nano.NATIVE) is native
    assert choice["label"] == nano.label(nano.NATIVE)
    assert choice["experimental"] and choice["speaks"] and not choice["downloaded"]
    assert choice["weights_size"] == 334_728_224
    assert choice["runtime_size"] == 20_000_000
    assert choice["size"] == 354_728_224
    assert "runtime_note" not in choice  # the native runtime does not require uv
    assert nano.NANO_4BIT not in choices
    assert nano.NATIVE not in transcriber.candidates(TranscriptionConfig())
    assert not any(
        nano.is_nano(item["value"])
        for item in speech_model.meeting_model_choices(TranscriptionConfig(model=nano.NATIVE))
    )
    assert not speech_model.model_speaks(nano.NATIVE, "de")
    assert nano.NATIVE not in transcriber.candidates(
        TranscriptionConfig(model=nano.NATIVE, language="de")
    )


def test_native_platform_support_is_independent_and_selected_unavailable_stays_visible(native):
    native.unsupported = lambda: "unsupported CPU"
    assert not speech_model.runs_here(nano.NATIVE)
    assert nano.NATIVE not in {
        item["value"] for item in speech_model.model_choices(TranscriptionConfig())
    }
    assert nano.NATIVE in {
        item["value"] for item in speech_model.model_choices(TranscriptionConfig(model=nano.NATIVE))
    }
    with pytest.raises(transcriber.ModelUnavailableError, match="unsupported CPU"):
        transcriber.resolve_model(TranscriptionConfig(model=nano.NATIVE), strict=True)


def test_native_strict_lookup_requires_its_own_runtime_then_weights(native, monkeypatch):
    config = TranscriptionConfig(model=nano.NATIVE)
    monkeypatch.setattr(nano, "runtime_installed", lambda: True)
    monkeypatch.setattr(nano, "weights_here", lambda _model: True)
    with pytest.raises(transcriber.ModelUnavailableError, match="runtime is not installed"):
        transcriber.resolve_model(config, strict=True)
    native.runtime_installed = lambda: True
    monkeypatch.setattr(nano, "weights_here", lambda _model: False)
    with pytest.raises(transcriber.ModelUnavailableError, match="not downloaded"):
        transcriber.resolve_model(config, strict=True)
    monkeypatch.setattr(nano, "weights_here", lambda _model: True)
    assert transcriber.resolve_model(config, strict=True) == nano.NATIVE
    assert speech_model.runs_here(nano.NATIVE)
    assert not speech_model.runs_here(nano.NANO_4BIT)


def test_fetch_native_installs_only_its_runtime_and_requested_weights(
    native, monkeypatch, tmp_path
):
    requests = []
    monkeypatch.setattr(nano, "model_path", lambda **kwargs: requests.append(kwargs) or tmp_path)
    monkeypatch.setattr(nano, "install_runtime", lambda **kwargs: pytest.fail("MLX install"))
    monkeypatch.setattr(qwen, "model_path", lambda **kwargs: pytest.fail("Qwen download"))
    assert speech_model.fetch(nano.NATIVE, terminal=True) == tmp_path
    assert native.installs == [{"terminal": True}]
    assert requests == [{"offline": False, "model": nano.NATIVE}]
    native.runtime_installed = lambda: True
    speech_model.fetch(nano.NATIVE)
    assert len(native.installs) == 1
    assert speech_model.approximate_size(nano.NATIVE) == 334_728_224


def test_native_plan_accounts_for_runtime_when_weights_already_cached(native, monkeypatch):
    import huggingface_hub

    requested = []
    monkeypatch.setattr(
        huggingface_hub,
        "snapshot_download",
        lambda *args, **kwargs: requested.append((args, kwargs)) or [],
    )
    assert speech_model.plan(nano.NATIVE) == (20_000_000, "Native runtime")
    assert requested[0][0] == (nano.repo(nano.NATIVE),)
    assert requested[0][1]["revision"] == nano.revision(nano.NATIVE)
    assert requested[0][1]["allow_patterns"] == nano.files_for(nano.NATIVE)
    assert all(name.endswith(".gguf") for name in nano.files_for(nano.NATIVE))


def test_native_download_progress_counts_its_staging_runtime(native, monkeypatch, tmp_path):
    waits = iter((False, True))
    stop = SimpleNamespace(wait=lambda _timeout: next(waits), set=lambda: None)
    monkeypatch.setattr(speech_model.threading, "Event", lambda: stop)
    monkeypatch.setattr(
        speech_model.threading,
        "Thread",
        lambda *, target, **_kwargs: SimpleNamespace(start=target, join=lambda **_kwargs: None),
    )
    cache_sizes = iter((100, 200))
    monkeypatch.setattr(speech_model, "cache_bytes", lambda _repo: next(cache_sizes))
    measured = []

    def folder_bytes(path):
        measured.append(path)
        return 123 if path.name.endswith(".partial") else 0

    monkeypatch.setattr(qwen, "folder_bytes", folder_bytes)
    monkeypatch.setattr(nano, "model_path", lambda **_kwargs: tmp_path)
    progress = []
    assert speech_model.fetch(nano.NATIVE, progress.append) == tmp_path
    assert progress == [223]
    assert measured == [native.runtime_dir(), tmp_path / "native-runtime.partial"]


def test_cli_native_download_uses_model_availability_without_runtime_available_method(
    native, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(nano, "verified_copy", lambda *_args: True)
    monkeypatch.setattr(speech_model, "local_path", lambda _model: tmp_path)
    monkeypatch.setattr(speech_model, "fetch", lambda *_args, **_kwargs: tmp_path)
    assert cli._download_model(nano.NATIVE) == 0
    output = capsys.readouterr().out
    assert "native runtime" in output and "MLX" not in output
    assert f'model = "{nano.NATIVE}"' in output
    native.runtime_installed = lambda: True
    monkeypatch.setattr(nano, "available", lambda model: model == nano.NATIVE)
    monkeypatch.setattr(speech_model, "fetch", lambda *_args, **_kwargs: pytest.fail("download"))
    assert cli._download_model(nano.NATIVE) == 0
    assert "Already available offline" in capsys.readouterr().out


def test_cli_native_reports_unsupported_runtime_without_mlx_install(native, monkeypatch, capsys):
    native.unsupported = lambda: "unsupported CPU"
    monkeypatch.setattr(speech_model, "local_path", lambda _model: None)

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("unsupported CPU")

    monkeypatch.setattr(speech_model, "fetch", unavailable)
    assert cli._download_model(nano.NATIVE) == 1
    output = capsys.readouterr()
    assert "unsupported CPU" in output.err
    assert "Installing" not in output.out
    assert not native.installs


@pytest.mark.parametrize("damage", [None, "empty", "missing", "escape", "wrong_revision"])
def test_native_cache_requires_pinned_trusted_gguf_without_json_config(
    native, monkeypatch, tmp_path, damage
):
    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    hub = tmp_path / "hub"
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(hub))
    repo = nano.repo(nano.NATIVE)
    revision = "unexpected" if damage == "wrong_revision" else nano.revision(nano.NATIVE)
    folder = hub / repo_folder_name(repo_id=repo, repo_type="model") / "snapshots" / revision
    folder.mkdir(parents=True)
    weights = folder / nano.files_for(nano.NATIVE)[0]
    weights.write_bytes(b"GGUF-test-weights")
    expected = weights.stat().st_size
    if damage == "empty":
        weights.write_bytes(b"")
    elif damage == "missing":
        weights.unlink()
    elif damage == "escape":
        external = tmp_path / "untrusted.gguf"
        external.write_bytes(b"GGUF-test-weights")
        weights.unlink()
        weights.symlink_to(external)
    monkeypatch.setattr(speech_model, "on_disk", lambda model: model == nano.NATIVE)
    monkeypatch.setattr(speech_model, "local_path", lambda _model: folder)
    assert not (folder / "config.json").exists()
    assert speech_model.cached_copy(nano.NATIVE) == (expected if damage is None else None)
