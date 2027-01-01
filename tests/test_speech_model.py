"""The first-run speech model: whether it is here, downloading it with progress, and using it
without a restart. Every download here is a fake: nothing reaches the network (conftest)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from mac_keyboard import eventually
from test_service import FakeRecorder, FakeTranscriber, service
from test_web_app import NODE, run_page
from test_web_setup import SETUP

from talkies import daemon, parakeet, speech_model, transcriber
from talkies.config import Config, TranscriptionConfig
from talkies.speech_model import on_disk as real_on_disk

PARAKEET = parakeet.DEFAULT
V2 = parakeet.PREVIOUS


def _have(monkeypatch, *names: str, runtime: bool = True) -> None:
    """These models are downloaded, no others; Parakeet's runtime installed or not."""

    from talkies import transcriber

    # The service and the transcriber must see the same cache, regardless of the host.
    monkeypatch.setattr(speech_model, "on_disk", lambda name: name in names)
    monkeypatch.setattr(parakeet, "available", lambda name: name in names)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: runtime)


# --- which model, and whether it is here -------------------------------------------------------


@pytest.fixture
def cpu_model_selection(monkeypatch) -> None:
    """These cases assert CPU model priority, independently of the host's NVIDIA hardware."""
    from talkies import transcriber

    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)


@pytest.mark.usefixtures("cpu_model_selection")
def test_the_wanted_model_follows_the_setting(monkeypatch) -> None:
    _have(monkeypatch)
    assert PARAKEET == "parakeet-tdt-0.6b-v3"  # the first run downloads v3
    assert speech_model.wanted(TranscriptionConfig()) == PARAKEET
    assert speech_model.wanted(TranscriptionConfig(model="whisper:small.en")) == "small.en"
    assert speech_model.wanted(TranscriptionConfig(model="large-v3-turbo")) == "large-v3-turbo"
    assert speech_model.wanted(TranscriptionConfig(model=V2)) == V2
    assert speech_model.wanted(TranscriptionConfig(language="de")) == PARAKEET
    assert speech_model.wanted(TranscriptionConfig(language="ja")) == "small"
    assert speech_model.wanted(TranscriptionConfig(language=None)) == "small"
    _have(monkeypatch, runtime=False)  # no Parakeet runtime: Whisper is what loads
    assert speech_model.wanted(TranscriptionConfig()) == "small.en"
    assert speech_model.wanted(TranscriptionConfig(model="parakeet-tdt-0.6b-v3")) == "small.en"


def test_ready_when_the_model_or_its_whisper_stand_in_is_here(monkeypatch) -> None:
    config = TranscriptionConfig()
    _have(monkeypatch)
    assert not speech_model.ready(config)
    _have(monkeypatch, PARAKEET)
    assert speech_model.ready(config)
    _have(monkeypatch, "small.en")  # resolve_model hands dictation to it meanwhile
    assert speech_model.ready(config)
    _have(monkeypatch, "small.en")
    assert not speech_model.ready(TranscriptionConfig(model="whisper:medium.en"))
    _have(monkeypatch, V2)  # an install from before v3: v2 keeps dictating in English
    assert speech_model.ready(config)
    assert not speech_model.ready(TranscriptionConfig(language="de"))  # v2 knows no German
    assert not speech_model.ready(TranscriptionConfig(model=PARAKEET))  # v3 by name: not v2


@pytest.mark.parametrize("gpu", [False, True])
def test_stand_ins_follow_resolve_model(monkeypatch, gpu: bool) -> None:
    from talkies import transcriber
    from talkies.transcriber import resolve_model, whisper_stand_in

    _have(monkeypatch)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: gpu)
    configs = [
        TranscriptionConfig(),
        TranscriptionConfig(language="de"),
        TranscriptionConfig(language="ja"),
        TranscriptionConfig(model=PARAKEET),
        TranscriptionConfig(model=V2),
    ]
    for here in [(), (V2,), (PARAKEET,), ("small.en",), (V2, "small.en"), ("small",)]:
        monkeypatch.setattr(parakeet, "available", lambda name, here=here: name in here)
        monkeypatch.setattr(transcriber, "whisper_installed", lambda name, here=here: name in here)
        for config in configs:
            # Dictation loads the wanted model or its first stand-in that is here, else Whisper.
            choices = [speech_model.wanted(config), *speech_model.stand_ins(config)]
            found = [name for name in choices if name in here]
            expected = found[0] if found else whisper_stand_in(config)
            assert resolve_model(config) == expected, (config, here)


@pytest.mark.usefixtures("cpu_model_selection")
def test_the_default_is_offered_while_another_model_stands_in(monkeypatch) -> None:
    config = TranscriptionConfig()
    _have(monkeypatch)
    assert speech_model.upgrade(config) is None  # nothing works yet: the first-run step instead
    _have(monkeypatch, V2)
    assert speech_model.upgrade(config) == PARAKEET
    _have(monkeypatch, "small.en")  # Linux, which ran Whisper while Parakeet was missing
    assert speech_model.upgrade(config) == PARAKEET
    _have(monkeypatch, V2, PARAKEET)
    assert speech_model.upgrade(config) is None
    _have(monkeypatch, "small.en")
    assert speech_model.upgrade(TranscriptionConfig(model="whisper:small.en")) is None
    # With a small NVIDIA GPU small.en is the English default: nothing to offer once it is here.
    from talkies import transcriber

    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: True)
    monkeypatch.setattr(transcriber, "_gpu_memory", lambda: 4096)
    assert speech_model.wanted(config) == "small.en"
    assert speech_model.stand_ins(config) == [PARAKEET, V2]
    assert speech_model.upgrade(config) is None
    _have(monkeypatch, V2)
    assert speech_model.ready(config) and speech_model.upgrade(config) == "small.en"


def test_on_disk_asks_the_cache_without_the_network(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "available", lambda name: name == PARAKEET)
    monkeypatch.setattr(speech_model, "whisper_installed", lambda name: name == "small.en")
    assert real_on_disk(PARAKEET)
    assert not real_on_disk(V2)
    assert real_on_disk("small.en")
    assert not real_on_disk("medium.en")


@pytest.mark.usefixtures("empty_model_cache")
def test_sizes_are_known_before_the_download(monkeypatch) -> None:
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    assert speech_model.approximate_size(PARAKEET) == 1_254_428_468
    assert speech_model.approximate_size(V2) == 2_471_596_080
    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    assert speech_model.approximate_size(PARAKEET) == 670_480_039
    assert speech_model.approximate_size(V2) == 661_191_781
    assert speech_model.approximate_size("small.en") == 486_098_798
    assert speech_model.approximate_size("tiny") is None


@pytest.mark.usefixtures("cpu_model_selection")
def test_the_missing_model_is_named_not_its_stand_in(monkeypatch) -> None:
    _have(monkeypatch)
    message = speech_model.missing_message(TranscriptionConfig())
    assert PARAKEET in message and "Parakeet" in message
    assert "small.en" not in message


# --- the download --------------------------------------------------------------------------------


def test_plan_asks_the_hub_for_what_is_still_to_fetch(monkeypatch) -> None:
    import huggingface_hub

    asked = {}

    def dry_run(repo, **kwargs):
        asked.update(repo=repo, **kwargs)
        return [
            SimpleNamespace(filename="config.json", file_size=100, will_download=True),
            SimpleNamespace(filename="model.safetensors", file_size=5000, will_download=True),
            SimpleNamespace(filename="old.json", file_size=7, will_download=False),
        ]

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", dry_run)
    assert speech_model.plan(PARAKEET) == (5100, "model.safetensors")
    assert asked["dry_run"] is True and asked["repo"] == parakeet.repo(PARAKEET)


def test_plan_falls_back_to_the_known_size(monkeypatch) -> None:
    import huggingface_hub

    def offline(*_args, **_kwargs):
        raise OSError("no network")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", offline)
    assert speech_model.plan("small.en") == (486_098_798, None)


def test_fetch_reports_the_bytes_written_into_the_cache(monkeypatch, tmp_path: Path) -> None:
    written = [1000]  # already in the cache before: not counted
    heard: list[int] = []

    def download(name, *, offline, larger):
        assert not offline
        for _ in range(3):
            written[0] += 400
            time.sleep(0.03)
        return tmp_path / name

    first = parakeet.repos(PARAKEET)[0]
    monkeypatch.setattr(speech_model, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(parakeet, "model_path", download)
    monkeypatch.setattr(speech_model, "cache_bytes", lambda repo: written[0] * (repo == first))
    assert speech_model.fetch(PARAKEET, heard.append) == tmp_path / PARAKEET
    assert heard and heard == sorted(heard) and 0 < heard[-1] <= 1200


def test_cache_bytes_counts_partial_files(monkeypatch, tmp_path: Path) -> None:
    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    blobs = tmp_path / "models--Systran--faster-whisper-small.en" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "abc").write_bytes(b"x" * 10)
    (blobs / "def.incomplete").write_bytes(b"x" * 5)
    assert speech_model.cache_bytes("Systran/faster-whisper-small.en") == 15


def _fake_download(monkeypatch, *, fail: Exception | None = None):
    """A download that waits at half way until ``go`` is set."""

    halfway, go = threading.Event(), threading.Event()
    monkeypatch.setattr(speech_model, "plan", lambda name: (2000, "model.safetensors"))

    def fetch(name, progress=None, **_kwargs):
        progress(1000)
        halfway.set()
        assert go.wait(5)
        if fail:
            raise fail
        return Path("/cache") / name

    monkeypatch.setattr(speech_model, "fetch", fetch)
    return halfway, go


def test_a_download_reports_progress_then_loads(monkeypatch) -> None:
    halfway, go = _fake_download(monkeypatch)
    loaded = threading.Event()
    download = speech_model.Download()
    assert download.snapshot() is None
    assert download.start(PARAKEET, loaded.set)
    assert halfway.wait(5)
    assert download.snapshot() == {
        "state": "downloading",
        "model": PARAKEET,
        "done": 1000,
        "total": 2000,
        "percent": 50,
        "file": "model.safetensors",
        "error": None,
    }
    assert download.running and not download.start(PARAKEET, loaded.set)  # one at a time
    assert not download.report_load_failure("small.en", RuntimeError("Old warm-up"))
    assert download.snapshot()["model"] == PARAKEET
    assert download.snapshot()["state"] == "downloading"
    go.set()
    download.wait(5)
    assert loaded.is_set()
    assert download.snapshot()["state"] == "done"
    assert download.snapshot()["percent"] == 100


def test_a_failed_download_says_why_and_can_be_tried_again(monkeypatch) -> None:
    halfway, go = _fake_download(monkeypatch, fail=OSError(28, "No space left on device"))
    download = speech_model.Download()
    download.start(PARAKEET, lambda: None)
    go.set()
    download.wait(5)
    snapshot = download.snapshot()
    assert snapshot["state"] == "failed"
    assert snapshot["error"] == "There isn’t enough disk space for the model"
    assert not snapshot.get("load_failed")
    assert not download.running
    halfway, go = _fake_download(monkeypatch)
    assert download.start(PARAKEET, lambda: None)  # Retry
    go.set()
    download.wait(5)
    assert download.snapshot()["state"] == "done"


# --- the service ----------------------------------------------------------------------------------


class MissingTranscriber(FakeTranscriber):
    """Built before the model was downloaded: nothing loaded, and loading fails."""

    loaded = False

    def __init__(self, model: str = "small.en") -> None:
        self.config = SimpleNamespace(model=model)
        self.closed = False

    def load(self) -> None:
        raise RuntimeError(f"Unable to open file 'model.bin' in model '{self.config.model}'")

    def transcribe(self, _path: Path):
        self.load()

    def close(self) -> None:
        self.closed = True


class NewTranscriber(FakeTranscriber):
    def __init__(self, config) -> None:
        self.config = SimpleNamespace(model=PARAKEET)
        self.loaded = False

    def load(self) -> None:
        self.loaded = True


def _first_run(tmp_path: Path, monkeypatch, *, published=None, windows=None):
    _have(monkeypatch)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(daemon, "publish", (published if published is not None else []).append)
    monkeypatch.setattr(
        daemon,
        "show_window",
        lambda page, url: (windows if windows is not None else []).append(page),
    )
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = MissingTranscriber()
    return instance


@pytest.mark.usefixtures("cpu_model_selection", "empty_model_cache")
def test_status_says_the_model_is_missing_and_its_size(tmp_path: Path, monkeypatch) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    status = instance.handle({"command": "status"})
    assert status["model_ready"] is False
    assert status["model_needed"] == PARAKEET
    assert status["model_size"] == 1_254_428_468
    assert status["model_download"] is None
    assert status["model_upgrade"] is None  # missing, not an upgrade: the first-run step


def test_dictating_before_the_model_asks_for_it_on_the_pill(tmp_path: Path, monkeypatch) -> None:
    published: list[dict] = []
    windows: list[str] = []
    notified: list[tuple] = []
    instance = _first_run(tmp_path, monkeypatch, published=published, windows=windows)
    monkeypatch.setattr(daemon, "notify", lambda *args, **kwargs: notified.append(args))
    response = instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    assert response == {"ok": False, "error": daemon.DOWNLOAD_FIRST, "model_ready": False}
    assert published[-1]["message"] == "Download the speech model first"
    assert published[-1]["kind"] == "info"
    assert windows == ["home"]  # the window opens to the Download step
    assert instance.active is None
    # Letting go of the key: nothing was recording, and that is no error either.
    released = instance.handle({"command": "stop", "source": "hotkey"})
    assert released["ok"] is False
    assert notified == []


def test_a_toggled_dictation_is_refused_the_same_way(tmp_path: Path, monkeypatch) -> None:
    windows: list[str] = []
    instance = _first_run(tmp_path, monkeypatch, windows=windows)
    response = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 1.0})
    assert response["error"] == daemon.DOWNLOAD_FIRST and windows == ["home"]


@pytest.mark.usefixtures("cpu_model_selection")
def test_a_voice_note_still_records_and_its_error_names_the_model(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    instance.recorder = FakeRecorder()
    assert instance.handle({"command": "record_note"})["state"] == "recording"
    failed = instance.handle({"command": "stop"})
    assert failed["ok"] is False
    assert PARAKEET in failed["error"] and "small.en" not in failed["error"]
    row = instance.store.recent(1)[0]
    assert row["status"] == "failed" and row["audio_path"]  # kept, to transcribe later


def test_no_load_error_at_start_without_a_model(tmp_path: Path, monkeypatch) -> None:
    notified: list[tuple] = []
    instance = _first_run(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "notify", lambda *args, **kwargs: notified.append(args))
    instance.warm_model()
    assert notified == []


def test_the_download_command_shows_progress_then_loads_without_a_restart(
    tmp_path: Path, monkeypatch
) -> None:
    published: list[dict] = []
    instance = _first_run(tmp_path, monkeypatch, published=published)
    old = instance.transcriber
    halfway, go = _fake_download(monkeypatch)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))

    started = instance.handle({"command": "download_model"})
    assert started["started"] is True
    assert halfway.wait(5)
    status = instance.handle({"command": "status"})
    assert status["model_ready"] is False
    assert status["model_download"]["state"] == "downloading"
    assert status["model_download"]["percent"] == 50
    assert instance.handle({"command": "download_model"})["started"] is False  # one at a time
    assert instance.handle({"command": "hold_for_update"})["held"] is False  # nor an update
    assert not instance.should_release_model(now=time.monotonic() + 10**6)

    _have(monkeypatch, PARAKEET)  # the files are in
    go.set()
    instance.download.wait(5)
    assert isinstance(instance.transcriber, NewTranscriber)
    assert instance.transcriber.loaded  # loaded now, not at the next start
    assert eventually(lambda: old.closed)
    status = instance.handle({"command": "status"})
    assert status["model_ready"] is True
    assert status["model_download"]["state"] == "done"
    assert published[-1]["message"] == "Speech model ready"
    # And dictation works.
    instance.transcriber = FakeTranscriber()
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"


@pytest.mark.usefixtures("cpu_model_selection")
def test_a_downloaded_model_that_cannot_load_is_not_ready_and_retries_locally(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    halfway, go = _fake_download(monkeypatch)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: MissingTranscriber())
    assert instance.download_model()["started"]
    assert halfway.wait(5)
    _have(monkeypatch, PARAKEET)
    go.set()
    instance.download.wait(5)
    assert instance.download.snapshot()["state"] == "failed"
    assert instance.download.snapshot()["load_failed"] is True
    assert instance.status()["model_ready"] is False
    assert instance.model_ready(now=time.monotonic() + daemon.MODEL_CHECK_SECONDS * 2) is False

    # The files are already here. Retry loads them even when downloads are prohibited.
    assert instance.handle({"command": "set_option", "key": "never_send", "value": True})["ok"]
    monkeypatch.setattr(speech_model, "plan", lambda name: pytest.fail("Retry planned a download"))
    monkeypatch.setattr(speech_model, "fetch", lambda *args: pytest.fail("Retry used the network"))
    assert instance.download_model()["started"]
    instance.download.wait(5)
    assert instance.download.snapshot()["load_failed"] is True
    assert instance.status()["model_ready"] is False

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    assert instance.download_model()["started"]
    instance.download.wait(5)
    assert instance.download.snapshot()["state"] == "done"
    assert not instance.download.snapshot().get("load_failed")
    assert instance.status()["model_ready"] is True
    assert instance.transcriber.loaded


@pytest.mark.usefixtures("cpu_model_selection")
def test_readiness_waits_for_the_downloaded_model_to_finish_loading(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    halfway, go = _fake_download(monkeypatch)
    loading, finish = threading.Event(), threading.Event()

    class LoadingTranscriber(NewTranscriber):
        def load(self) -> None:
            loading.set()
            assert finish.wait(5)
            super().load()

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: LoadingTranscriber(config))
    assert instance.download_model()["started"]
    assert halfway.wait(5)
    _have(monkeypatch, PARAKEET)
    go.set()
    try:
        assert loading.wait(5)
        assert instance.download.snapshot()["state"] == "loading"
        assert instance.model_ready(now=time.monotonic() + daemon.MODEL_CHECK_SECONDS * 2) is False
    finally:
        finish.set()
        instance.download.wait(5)
    assert instance.status()["model_ready"] is True


@pytest.mark.usefixtures("cpu_model_selection")
@pytest.mark.parametrize("fail", [False, True])
def test_a_model_loading_during_a_language_change_does_not_replace_the_new_choice(
    tmp_path: Path, monkeypatch, fail: bool
) -> None:
    published: list[dict] = []
    instance = _first_run(tmp_path, monkeypatch, published=published)
    halfway, go = _fake_download(monkeypatch)
    loading, finish = threading.Event(), threading.Event()
    made: list[NewTranscriber] = []

    class LoadingTranscriber(NewTranscriber):
        closed = False

        def load(self) -> None:
            loading.set()
            assert finish.wait(5)
            if fail:
                raise RuntimeError("Outdated model could not load")
            super().load()

        def close(self) -> None:
            self.closed = True

    def build(config, **_kwargs):
        candidate = LoadingTranscriber(config) if not made else NewTranscriber(config)
        made.append(candidate)
        return candidate

    monkeypatch.setattr(daemon, "make_transcriber", build)
    assert instance.download_model()["started"]
    assert halfway.wait(5)
    _have(monkeypatch, PARAKEET)
    go.set()
    try:
        assert loading.wait(5)
        instance.config.transcription.language = "fr"
        instance._speech_changed()
        current = instance.transcriber
        assert current is made[1]
    finally:
        finish.set()
        instance.download.wait(5)
    assert instance.transcriber is current
    assert instance._built_for == instance._speech_key()
    assert eventually(lambda: made[0].closed)
    assert not current.loaded
    assert instance._model_ready is None
    assert instance.download.snapshot()["state"] == "done"
    assert instance._model_load_failed_for is None
    assert not any(event.get("message") == "Speech model ready" for event in published)


@pytest.mark.usefixtures("cpu_model_selection")
def test_a_cached_model_warmup_failure_is_reported_and_can_be_retried(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    _have(monkeypatch, PARAKEET)
    monkeypatch.setattr(daemon, "notify", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        daemon, "make_transcriber", lambda config, **_: MissingTranscriber(PARAKEET)
    )
    instance._use_new_model()
    instance.warm_model()
    status = instance.status()
    assert status["model_ready"] is False
    assert status["model_download"]["load_failed"] is True
    assert status["model_download"]["model"] == PARAKEET
    failure = RuntimeError("The cached model could not load")
    assert instance._model_missing(failure) is failure
    monkeypatch.setattr(speech_model, "plan", lambda name: pytest.fail("Retry planned a download"))
    monkeypatch.setattr(speech_model, "fetch", lambda *args: pytest.fail("Retry used the network"))
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    assert instance.download_model()["started"]
    instance.download.wait(5)
    assert instance.status()["model_ready"] is True
    assert instance.download.snapshot()["state"] == "done"


@pytest.mark.usefixtures("cpu_model_selection")
@pytest.mark.parametrize("setting,value", [("language", "fr"), ("compute_type", "float32")])
def test_changing_settings_clears_the_previous_cached_load_failure_and_warms_again(
    tmp_path: Path, monkeypatch, setting: str, value: str
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    _have(monkeypatch, PARAKEET)
    monkeypatch.setattr(daemon, "notify", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        daemon, "make_transcriber", lambda config, **_: MissingTranscriber(PARAKEET)
    )
    instance._use_new_model()
    instance.warm_model()
    assert instance.status()["model_download"]["load_failed"] is True

    warmed: list[tuple] = []

    def warm() -> None:
        warmed.append(instance._built_for)
        instance.warm_model()

    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    monkeypatch.setattr(instance, "warm_model_in_background", warm)
    setattr(instance.config.transcription, setting, value)
    instance._speech_changed()
    assert instance.status()["model_download"] is None
    assert instance._model_load_failed_for is None
    assert warmed == [instance._speech_key()]
    assert instance.transcriber.loaded
    assert instance.status()["model_ready"] is True


@pytest.mark.usefixtures("cpu_model_selection")
@pytest.mark.parametrize("setting,value", [("language", "fr"), ("model", "whisper:small")])
def test_changing_settings_during_file_transfer_does_not_load_an_unrelated_selection(
    tmp_path: Path, monkeypatch, setting: str, value: str
) -> None:
    published: list[dict] = []
    instance = _first_run(tmp_path, monkeypatch, published=published)
    halfway, go = _fake_download(monkeypatch)
    made: list[NewTranscriber] = []

    def build(config, **_kwargs):
        candidate = NewTranscriber(config)
        made.append(candidate)
        return candidate

    monkeypatch.setattr(daemon, "make_transcriber", build)
    assert instance.download_model()["started"]
    assert halfway.wait(5)
    setattr(instance.config.transcription, setting, value)
    instance._speech_changed()
    current = instance.transcriber
    built = instance._built_for
    count = len(made)
    _have(monkeypatch, PARAKEET)
    go.set()
    instance.download.wait(5)
    assert instance.transcriber is current
    assert instance._built_for == built
    assert len(made) == count
    assert not current.loaded
    assert instance._model_load_failed_for is None
    assert instance.download.snapshot()["state"] == "done"
    assert not any(event.get("message") == "Speech model ready" for event in published)


def test_a_model_downloaded_in_a_terminal_is_used_without_a_restart(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    assert instance.model_ready(now=0.0) is False
    _have(monkeypatch, PARAKEET)  # `talkies download-model auto`
    assert instance.model_ready(now=1.0) is False  # looked at again a moment later
    assert instance.model_ready(now=1.0 + daemon.MODEL_CHECK_SECONDS) is True
    assert isinstance(instance.transcriber, NewTranscriber)


@pytest.mark.usefixtures("cpu_model_selection")
def test_the_download_command_when_the_model_is_here_starts_nothing(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _first_run(tmp_path, monkeypatch)
    _have(monkeypatch, PARAKEET)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    response = instance.handle({"command": "download_model"})
    assert response["started"] is False and response["model_ready"] is True
    assert instance.download.snapshot() is None


@pytest.mark.parametrize("ready", [True, False])
def test_the_service_built_fresh_reports_what_the_disk_says(
    tmp_path: Path, monkeypatch, ready: bool
) -> None:
    monkeypatch.setattr(speech_model, "ready", lambda config: ready)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: MissingTranscriber())
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    instance = daemon.TalkiesService(Config())
    assert instance.status()["model_ready"] is ready


# --- moving from v2 to v3 -------------------------------------------------------------------------


class LoadedV2(FakeTranscriber):
    """Parakeet v2, loaded: what an install from before v3 dictates with."""

    def __init__(self) -> None:
        self.config = SimpleNamespace(model=V2)
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _with_v2(tmp_path: Path, monkeypatch):
    _have(monkeypatch, V2)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(daemon, "publish", lambda _event: None)
    resolved = [V2]
    monkeypatch.setattr(daemon, "resolve_model", lambda config: resolved[0])
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: NewTranscriber(config))
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = LoadedV2()
    instance._resolved_model = V2
    return instance, resolved


@pytest.mark.usefixtures("cpu_model_selection", "empty_model_cache")
def test_v2_keeps_dictating_and_v3_is_offered(tmp_path: Path, monkeypatch) -> None:
    instance, _resolved = _with_v2(tmp_path, monkeypatch)
    status = instance.handle({"command": "status"})
    assert status["model_ready"] is True and status["model"] == V2
    assert status["model_upgrade"] == PARAKEET and status["model_needed"] == PARAKEET
    assert status["model_size"] == 1_254_428_468
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"


@pytest.mark.usefixtures("cpu_model_selection")
def test_downloading_v3_from_the_window_replaces_v2(tmp_path: Path, monkeypatch) -> None:
    instance, resolved = _with_v2(tmp_path, monkeypatch)
    old = instance.transcriber
    halfway, go = _fake_download(monkeypatch)
    assert instance.handle({"command": "download_model"})["started"] is True
    assert halfway.wait(5)
    assert instance.download.model == PARAKEET
    assert instance.handle({"command": "status"})["model_ready"] is True  # v2 dictates meanwhile
    _have(monkeypatch, V2, PARAKEET)
    resolved[0] = PARAKEET
    go.set()
    instance.download.wait(5)
    assert isinstance(instance.transcriber, NewTranscriber) and instance.transcriber.loaded
    assert eventually(lambda: old.closed)  # v2's memory is let go
    assert instance._resolved_model == PARAKEET
    assert instance.handle({"command": "status"})["model_upgrade"] is None


@pytest.mark.usefixtures("cpu_model_selection")
def test_a_failed_upgrade_keeps_the_working_model_and_does_not_block_other_settings(
    tmp_path: Path, monkeypatch
) -> None:
    instance, resolved = _with_v2(tmp_path, monkeypatch)
    old = instance.transcriber
    halfway, go = _fake_download(monkeypatch)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: MissingTranscriber())
    assert instance.download_model()["started"]
    assert halfway.wait(5)
    _have(monkeypatch, V2, PARAKEET)
    resolved[0] = PARAKEET
    go.set()
    instance.download.wait(5)
    assert instance.download.snapshot()["state"] == "failed"
    assert instance.transcriber is old
    assert not old.closed
    assert instance.status()["model_ready"] is True
    assert instance.status()["model_upgrade"] == PARAKEET
    instance.switch_to_downloaded_model(now=time.monotonic() + daemon.MODEL_CHECK_SECONDS * 2)
    assert instance.transcriber is old

    # A failure of the previous choice must not hide a different usable model.
    instance.transcriber = NewTranscriber(instance.config.transcription)
    instance.config.transcription.language = "fr"
    instance._model_ready = None
    assert instance.model_ready() is True


def test_v2_in_use_is_let_go_only_once_the_dictation_ends(tmp_path: Path, monkeypatch) -> None:
    instance, resolved = _with_v2(tmp_path, monkeypatch)
    old = instance.transcriber
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"
    halfway, go = _fake_download(monkeypatch)
    instance.handle({"command": "download_model"})
    resolved[0] = PARAKEET
    go.set()
    instance.download.wait(5)
    assert isinstance(instance.transcriber, NewTranscriber)
    assert not old.closed  # the recording's live transcription may still use it
    instance.active = None
    instance.switch_to_downloaded_model(now=0.0)
    assert eventually(lambda: old.closed)


def test_v3_downloaded_in_a_terminal_replaces_v2_between_dictations(
    tmp_path: Path, monkeypatch
) -> None:
    instance, resolved = _with_v2(tmp_path, monkeypatch)
    old = instance.transcriber
    warmed: list[str] = []
    monkeypatch.setattr(instance, "warm_model_in_background", lambda: warmed.append("warm"))
    instance.switch_to_downloaded_model(now=0.0)
    assert instance.transcriber is old  # v3 isn't here yet

    _have(monkeypatch, V2, PARAKEET)  # `talkies download-model`
    resolved[0] = PARAKEET
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"
    instance.switch_to_downloaded_model(now=10.0)
    assert instance.transcriber is old  # not in the middle of a dictation
    instance.handle({"command": "cancel"})
    assert instance.active is None
    warmed.clear()  # recording warms the model too
    instance.switch_to_downloaded_model(now=11.0)
    assert instance.transcriber is old  # looked at again only every few seconds
    instance.switch_to_downloaded_model(now=10.0 + daemon.MODEL_CHECK_SECONDS)
    assert isinstance(instance.transcriber, NewTranscriber)
    assert eventually(lambda: old.closed) and warmed == ["warm"]  # v3 loads now, as v2 was loaded
    instance.switch_to_downloaded_model(now=20.0 + daemon.MODEL_CHECK_SECONDS)
    assert warmed == ["warm"]  # once


def test_downloads_are_pinned_to_a_commit(monkeypatch, tmp_path: Path) -> None:
    import huggingface_hub

    asked: list[dict[str, object]] = []

    def snapshot(repo, **kwargs):
        asked.append({"repo": repo, **kwargs})
        if kwargs.get("local_files_only") and kwargs.get("revision"):
            raise OSError("only an older copy, from before the pin")
        return str(tmp_path)

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    pin = parakeet.REVISIONS[f"mlx-community/{V2}"]
    parakeet.model_path(V2, offline=False)
    assert asked[-1]["revision"] == pin and asked[-1]["local_files_only"] is False
    # Offline, the pinned copy first, then one downloaded before the pin.
    asked.clear()
    assert parakeet.model_path(V2, offline=True) == tmp_path
    assert [a["revision"] for a in asked] == [pin, None]
    assert speech_model.revision("Systran/faster-whisper-small.en") == (
        "d1d751a5f8271d482d14ca55d9e2deeebbae577f"
    )
    for sha in [*parakeet.REVISIONS.values(), *transcriber.WHISPER_REVISIONS.values()]:
        assert len(sha) == 40 and int(sha, 16) >= 0


ONNX = f"istupakov/{PARAKEET}-onnx"


def _hub(monkeypatch, tmp_path: Path, *, here: tuple[str, ...], published: tuple[str, ...]):
    """A hub that has the commits ``published`` and a cache with those ``here``; what was asked."""

    import httpx
    import huggingface_hub
    from huggingface_hub.errors import RevisionNotFoundError

    asked: list[tuple[str | None, bool]] = []

    def snapshot(repo, *, revision=None, local_files_only=False, allow_patterns=None):
        assert repo == ONNX and allow_patterns == parakeet.ONNX_FILES
        asked.append((revision, local_files_only))
        if revision in here or (not local_files_only and revision in published):
            return str(tmp_path / str(revision))
        if local_files_only:
            raise OSError("not in the cache")
        answer = httpx.Response(404, request=httpx.Request("GET", "https://huggingface.co"))
        raise RevisionNotFoundError("Invalid rev id", response=answer)

    monkeypatch.setattr(parakeet, "use_mlx", lambda: False)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    return asked


def test_a_pinned_version_that_was_taken_away_gives_way_to_the_one_before(
    monkeypatch, tmp_path: Path
) -> None:
    pinned, before, *_older = parakeet.versions(ONNX)
    asked = _hub(monkeypatch, tmp_path, here=(), published=(pinned, before))
    assert parakeet.model_path(PARAKEET, offline=False).name == pinned
    assert asked == [(pinned, False)]
    asked = _hub(monkeypatch, tmp_path, here=(), published=(before,))
    assert parakeet.model_path(PARAKEET, offline=False).name == before
    assert asked == [(pinned, False), (before, False)]
    # None is left: an error, never whatever the main branch holds now.
    asked = _hub(monkeypatch, tmp_path, here=(), published=())
    with pytest.raises(OSError, match="Invalid rev id"):
        parakeet.model_path(PARAKEET, offline=False)
    assert [revision for revision, _ in asked] == list(parakeet.versions(ONNX))


def test_an_earlier_version_on_the_disk_still_loads(monkeypatch, tmp_path: Path) -> None:
    pinned, *earlier = parakeet.versions(ONNX)
    for commit in earlier:
        asked = _hub(monkeypatch, tmp_path, here=(commit,), published=())
        path = parakeet.model_path(PARAKEET, offline=True)
        assert path.name == commit and parakeet.outdated(PARAKEET, path)
        assert all(local for _, local in asked)  # the network isn't asked
    _hub(monkeypatch, tmp_path, here=(pinned, *earlier), published=())
    path = parakeet.model_path(PARAKEET, offline=True)
    assert path.name == pinned and not parakeet.outdated(PARAKEET, path)


BIG = f"mlx-community/{PARAKEET}"
WEIGHTS = b"bfloat16 weights"


def _two_copies(monkeypatch, tmp_path: Path, *, here: tuple = (), published: tuple, sends=WEIGHTS):
    """A Mac, a cache with the repositories ``here``, and a hub with those ``published``, whose
    half-size copy is the bytes ``sends``; the repositories asked over the network."""

    import hashlib

    import httpx
    import huggingface_hub
    from huggingface_hub.errors import RepositoryNotFoundError

    asked: list[str] = []
    monkeypatch.setattr(parakeet, "HALF_SIZE_BYTES", len(WEIGHTS))
    monkeypatch.setattr(parakeet, "HALF_SIZE_SHA256", hashlib.sha256(WEIGHTS).hexdigest())

    def folder(repo: str) -> Path:
        return tmp_path / repo.replace("/", "--") / parakeet.REVISIONS[repo]

    def put(repo: str) -> None:
        folder(repo).mkdir(parents=True, exist_ok=True)
        data = sends if repo == parakeet.HALF_SIZE else b"float32 weights"
        (folder(repo) / "model.safetensors").write_bytes(data)

    def snapshot(repo, *, revision=None, local_files_only=False, allow_patterns=None, **kwargs):
        if not local_files_only:
            asked.append(repo)
            if repo not in published:
                request = httpx.Request("GET", "https://huggingface.co")
                answer = httpx.Response(404, request=request)
                raise RepositoryNotFoundError("gone", response=answer)
            if kwargs.get("dry_run"):
                size = speech_model.SIZES[repo]
                return [SimpleNamespace(filename="w", file_size=size, will_download=True)]
            put(repo)
        if revision == parakeet.REVISIONS[repo] and folder(repo).is_dir():
            return str(folder(repo))
        raise OSError("not in the cache")

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    for repo in here:
        put(repo)
    return asked


def test_a_new_mac_downloads_the_half_size_copy(monkeypatch, tmp_path: Path) -> None:
    asked = _two_copies(monkeypatch, tmp_path, published=(parakeet.HALF_SIZE, BIG))
    assert speech_model.plan(PARAKEET)[0] == 1_254_428_468
    path = parakeet.model_path(PARAKEET, offline=False)
    assert path.name == parakeet.REVISIONS[parakeet.HALF_SIZE]
    assert set(asked) == {parakeet.HALF_SIZE}
    asked.clear()
    assert parakeet.model_path(PARAKEET, offline=True) == path
    assert parakeet.repo(PARAKEET) == parakeet.HALF_SIZE and not parakeet.outdated(PARAKEET, path)
    assert asked == []


def test_the_big_copy_that_is_here_is_used_and_nothing_is_downloaded(
    monkeypatch, tmp_path: Path
) -> None:
    asked = _two_copies(monkeypatch, tmp_path, here=(BIG,), published=(parakeet.HALF_SIZE, BIG))
    for offline in (True, False):
        path = parakeet.model_path(PARAKEET, offline=offline)
        assert path.name == parakeet.REVISIONS[BIG]
    assert asked == []
    assert parakeet.repo(PARAKEET) == BIG
    assert speech_model.approximate_size(PARAKEET) == 2_508_532_829


def test_half_a_half_size_copy_does_not_hide_the_big_one(monkeypatch, tmp_path: Path) -> None:
    here = (parakeet.HALF_SIZE, BIG)
    asked = _two_copies(monkeypatch, tmp_path, here=here, published=(), sends=WEIGHTS[:3])
    assert parakeet.model_path(PARAKEET, offline=True).name == parakeet.REVISIONS[BIG]
    assert asked == []


@pytest.mark.parametrize("wrong", ["gone", "changed", "cut short"])
def test_without_the_half_size_copy_the_big_one_is_downloaded(
    monkeypatch, tmp_path: Path, wrong: str
) -> None:
    published = (BIG,) if wrong == "gone" else (parakeet.HALF_SIZE, BIG)
    sends = {"changed": WEIGHTS[::-1], "cut short": WEIGHTS[:-1]}.get(wrong, WEIGHTS)
    asked = _two_copies(monkeypatch, tmp_path, published=published, sends=sends)
    if wrong == "gone":
        assert speech_model.plan(PARAKEET)[0] == 2_508_532_829
        asked.clear()
    path = parakeet.model_path(PARAKEET, offline=False)
    assert path.name == parakeet.REVISIONS[BIG] and asked == [parakeet.HALF_SIZE, BIG]
    # Nothing that failed the check is left to be loaded later.
    assert not list((tmp_path / parakeet.HALF_SIZE.replace("/", "--")).rglob("*.safetensors"))
    assert parakeet.model_path(PARAKEET, offline=True) == path


def test_an_explicit_download_checks_the_copy_that_is_here(monkeypatch, tmp_path: Path) -> None:
    half = parakeet.HALF_SIZE
    # Right in size and wrong inside: Talkies was stopped before the check, say.
    asked = _two_copies(monkeypatch, tmp_path, here=(half,), published=(BIG,), sends=WEIGHTS[::-1])
    path = parakeet.model_path(PARAKEET, offline=False)
    assert path.name == parakeet.REVISIONS[BIG] and asked == [half, BIG]
    assert not list((tmp_path / half.replace("/", "--")).rglob("*.safetensors"))


def test_the_terminal_checks_the_copy_that_is_here(monkeypatch, tmp_path: Path, capsys) -> None:
    from talkies import cli

    half = parakeet.HALF_SIZE
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    asked = _two_copies(monkeypatch, tmp_path, here=(half,), published=())
    assert cli._download_model(PARAKEET) == 0 and asked == []
    assert "Already available offline" in capsys.readouterr().out
    asked = _two_copies(monkeypatch, tmp_path, here=(half,), published=(BIG,), sends=WEIGHTS[::-1])
    assert cli._download_model(PARAKEET) == 0 and asked == [half, BIG]
    assert "Fetching the larger copy instead, 2.5 GB" in capsys.readouterr().out


def test_the_larger_copy_starts_the_bar_again_with_its_own_size(
    monkeypatch, tmp_path: Path
) -> None:
    import huggingface_hub

    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    _two_copies(monkeypatch, tmp_path, published=(parakeet.HALF_SIZE, BIG), sends=WEIGHTS[::-1])
    download = speech_model.Download()
    seen: list[dict] = []
    fake = huggingface_hub.snapshot_download

    def snapshot(repo, **how):
        if not how.get("local_files_only") and not how.get("dry_run"):
            seen.append(download.snapshot())
            download._progress(1_254_428_468 if repo == parakeet.HALF_SIZE else 1_254_266_414)
            seen.append(download.snapshot())
        return fake(repo, **how)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    assert download.start(PARAKEET, lambda: None)
    download.wait(5)
    half, whole, big, going = seen
    assert half["total"] == 1_254_428_468 and "larger" not in half and whole["percent"] == 100
    assert (big["done"], big["total"], big["larger"]) == (0, 2_508_532_829, True)
    assert going["percent"] == 49  # the bar moves again
    assert download.snapshot()["state"] == "done" and "larger" not in download.snapshot()


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_the_window_says_why_the_download_grew(tmp_path: Path) -> None:
    page = run_page(
        tmp_path,
        SETUP
        + """
Object.assign(service, { model_ready: false, model_needed: "parakeet-tdt-0.6b-v3",
  model_download_for: "dictation", model_download: { state: "downloading", larger: true,
    model: "parakeet-tdt-0.6b-v3", done: 500e6, total: 2508532829, percent: 19 } });
await open();
await click({ action: "setup-step", step: "model" });
await H.advance(0);
return region("step-main").innerHTML;
""",
    )
    assert "2.5 GB" in page and "The smaller file couldn’t be used" in page


def test_without_a_network_the_download_says_so(monkeypatch, tmp_path: Path) -> None:
    import huggingface_hub

    asked = []

    def down(repo, *, local_files_only=False, **_kwargs):
        if not local_files_only:
            asked.append(repo)
        raise ConnectionError("no network")

    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", down)
    with pytest.raises(ConnectionError):
        parakeet.model_path(PARAKEET, offline=False)
    assert asked == [parakeet.HALF_SIZE]


def test_every_pinned_commit_is_in_the_weekly_check() -> None:
    import re
    import runpy

    root = Path(__file__).resolve().parent.parent
    pins = runpy.run_path(str(root / "scripts/check-models.py"))["pins"]()
    assert pins[ONNX] == list(parakeet.versions(ONNX))
    assert pins[parakeet.HALF_SIZE] == list(parakeet.versions(parakeet.HALF_SIZE))
    assert pins["Systran/faster-whisper-small.en"] == [
        transcriber.WHISPER_REVISIONS["Systran/faster-whisper-small.en"]
    ]
    code = "".join(path.read_text("utf-8") for path in (root / "src/talkies").glob("*.py"))
    commits = set(re.findall(r"\"([0-9a-f]{40})\"", code))
    assert commits == {commit for each in pins.values() for commit in each}


def test_whisper_is_found_at_its_pinned_commit(monkeypatch) -> None:
    import faster_whisper.utils

    asked: list[tuple[str, object, object]] = []

    def download_model(name, local_files_only=False, revision=None):
        asked.append((name, local_files_only, revision))
        if revision is None:
            return "/cache/main"
        raise OSError("not at that commit")

    monkeypatch.setattr(faster_whisper.utils, "download_model", download_model)
    pin = transcriber.WHISPER_REVISIONS["Systran/faster-whisper-small.en"]
    assert transcriber.whisper_path("small.en", offline=True) == "/cache/main"
    assert asked == [("small.en", True, pin), ("small.en", True, None)]
    asked.clear()
    with pytest.raises(OSError):  # online, never the unpinned main branch instead
        transcriber.whisper_path("small.en", offline=False)
    assert asked == [("small.en", False, pin)]
