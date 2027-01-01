"""Automatic on a new install on a Mac: Cohere Nano for English dictation, and for everything it
can't do the models Automatic had. No model is here: what is on the disk is made up."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from test_service import eventually, service
from test_web_app import NODE, run_page
from test_web_setup import SETUP

from talkies import cli, config, nano, notes_here, parakeet, qwen, speech_model, transcriber
from talkies.config import TranscriptionConfig, load_config

NEW = TranscriptionConfig(auto_nano=True)
NANO, V3, V2 = nano.NANO_4BIT, parakeet.DEFAULT, parakeet.PREVIOUS


@pytest.fixture
def mac(monkeypatch):
    """A Mac with Apple silicon, 16 GB and uv; the set is the models on its disk."""

    here: set[str] = set()
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano, "runtime_installed", lambda: NANO in here)
    monkeypatch.setattr(nano, "weights_here", lambda model=nano.MODEL: model in here)
    monkeypatch.setattr(nano, "available", lambda model=nano.MODEL: model in here)
    monkeypatch.setattr(notes_here, "memory", lambda: 16 * 2**30)
    monkeypatch.setattr(qwen, "find_uv", lambda: "/opt/homebrew/bin/uv")
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: True)
    monkeypatch.setattr(parakeet, "available", lambda name: name in here)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    monkeypatch.setattr(transcriber, "whisper_installed", lambda name: name in here)
    monkeypatch.setattr(speech_model, "on_disk", lambda name: name in here)
    return here


def test_a_new_install_dictates_english_with_nano(mac) -> None:
    assert speech_model.wanted(NEW) == NANO
    assert transcriber.candidates(NEW) == [NANO, V3, "small.en"]
    # Meetings and voice notes never go to it.
    assert nano.dictates(NEW) and nano.meetings_model(NEW) == V3
    assert speech_model.meeting_model_choices(NEW)[0]["label"] == "Parakeet v3 (default)"
    automatic = speech_model.model_choices(NEW)[0]
    assert automatic["description"].endswith("now Cohere Nano 4-bit")
    mac |= {NANO, V3}  # Parakeet came after it, for meetings
    assert transcriber.resolve_model(NEW) == NANO
    mac -= {NANO}  # gone again: Parakeet stands in
    assert transcriber.resolve_model(NEW) == V3


@pytest.mark.parametrize("language", ["de", "hi", "auto", ""])
def test_other_languages_keep_what_they_had(mac, language: str) -> None:
    now = replace(NEW, language=language)
    assert transcriber.candidates(now) == transcriber.candidates(replace(now, auto_nano=False))
    assert not nano.dictates(now) and nano.meetings_model(now) == ""


def test_a_computer_that_cannot_run_it_keeps_parakeet(mac, monkeypatch) -> None:
    kept = [V3, V2, "small.en"]
    with monkeypatch.context() as patch:  # Linux, an Intel Mac, macOS 13
        patch.setattr(nano, "unsupported", lambda: "needs a Mac with Apple silicon")
        assert transcriber.candidates(NEW) == kept
    with monkeypatch.context() as patch:
        patch.setattr(notes_here, "memory", lambda: 8 * 2**30)
        assert transcriber.candidates(NEW) == kept
    with monkeypatch.context() as patch:  # the disk image on a Mac without uv
        patch.setattr(qwen, "find_uv", lambda: None)
        assert transcriber.candidates(NEW) == kept
    assert transcriber.candidates(NEW)[0] == NANO


@pytest.mark.parametrize("name", [V3, V2])
def test_a_parakeet_that_was_here_first_stays(mac, name: str) -> None:
    mac.add(name)
    assert speech_model.wanted(NEW) == V3 and not nano.dictates(NEW)
    assert speech_model.also_wanted(NEW) is None


def test_automatic_stays_parakeet_after_nano_was_tried_by_name(mac, tmp_path, monkeypatch) -> None:
    mac.add(V3)
    instance = service(tmp_path, monkeypatch)
    now = instance.config.transcription
    now.auto_nano = True
    assert instance.handle({"command": "set_option", "key": "model", "value": NANO})["ok"]
    mac.add(NANO)  # as the download that follows the choice leaves it
    assert speech_model.wanted(now) == NANO
    assert instance.handle({"command": "set_option", "key": "model", "value": "auto"})["ok"]
    assert speech_model.wanted(now) == V3
    saved = load_config().transcription  # and after a restart
    assert not saved.auto_nano and speech_model.wanted(saved) == V3


def test_a_service_started_with_parakeet_writes_down_that_it_stays(
    mac, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("test_service.Config", lambda: config.Config(transcription=replace(NEW)))
    mac |= {NANO, V3}
    assert service(tmp_path, monkeypatch).config.transcription.auto_nano  # Nano was Automatic's
    mac -= {NANO}
    assert not service(tmp_path, monkeypatch).config.transcription.auto_nano
    mac |= {NANO}  # fetched in the terminal, say
    assert speech_model.wanted(load_config().transcription) == V3


def test_nano_fetched_in_the_terminal_leaves_automatic_with_parakeet(
    mac, tmp_path, monkeypatch
) -> None:
    mac.add(V3)
    monkeypatch.setattr(speech_model, "local_path", lambda _name: None)
    monkeypatch.setattr(speech_model, "fetch", lambda name, **_: mac.add(name) or tmp_path)
    assert load_config().transcription.auto_nano
    assert cli._download_model(NANO) == 0 and NANO in mac
    assert speech_model.wanted(load_config().transcription) == V3


@pytest.mark.parametrize("speakers", [[], ["--speakers"]])
@pytest.mark.parametrize("model", [[], ["--model", "auto"]])
def test_files_in_the_terminal_keep_parakeet(
    mac, tmp_path, monkeypatch, speakers: list[str], model: list[str]
) -> None:
    from talkies import file_speakers, subtitles

    mac |= {NANO, V3}
    made: list[str] = []

    def make(settings, **_how):
        made.append(transcriber.resolve_model(settings))

    monkeypatch.setattr(transcriber, "make_transcriber", make)
    monkeypatch.setattr(subtitles, "transcribe_file", lambda *_: [(0.0, 1.0, "Hello.")])
    monkeypatch.setattr(file_speakers, "transcribe", lambda *_a, **_k: ([], {}))
    monkeypatch.setattr(file_speakers, "render", lambda *_: "")
    args = ["transcribe", "talk.wav", "-o", str(tmp_path / "talk.srt"), *speakers, *model]
    assert transcriber.resolve_model(load_config().transcription) == NANO  # dictation's
    assert cli._transcribe_files(cli.build_parser().parse_args(args)) == 0
    assert made == [V3]


def test_only_an_install_without_a_settings_file_has_it_on(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    assert load_config(path).transcription.auto_nano
    path.write_text('[transcription]\nmodel = "auto"\n', "utf-8")
    assert not load_config(path).transcription.auto_nano
    path.write_text("", "utf-8")
    assert not load_config(path).transcription.auto_nano
    path.unlink()
    config.save_setting("behavior", "paste", False, path)  # the first change writes the file
    assert load_config(path).transcription.auto_nano


def test_one_press_downloads_nano_then_parakeet_for_meetings(mac, tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.auto_nano = True
    fetched: list[str] = []

    def fetch(name, _progress):
        fetched.append(name)
        mac.add(name)

    monkeypatch.setattr(speech_model, "plan", lambda name: (10, "model.safetensors"))
    monkeypatch.setattr(speech_model, "fetch", fetch)
    monkeypatch.setattr(instance, "_model_downloaded", lambda _expected: None)
    sizes = [speech_model.approximate_size(name) for name in (NANO, V3)]
    status = instance.handle({"command": "status"})
    assert status["model_needed"] == NANO and status["model_size"] == sum(sizes)
    assert status["model_also"] == {"label": "Parakeet v3", "size": sizes[1]}
    assert instance.handle({"command": "download_model"})["started"]
    assert eventually(lambda: fetched == [NANO, V3] and not instance.download.running)
    status = instance.handle({"command": "status"})
    assert status["model_download_for"] == "meetings" and status["model_also"] is None


def test_meeting_audio_never_goes_to_nano_even_without_parakeet(mac, tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.auto_nano = True
    mac |= {NANO, "small.en"}
    engine, notice = instance._meeting_engine()
    assert engine.config.model == "small.en"
    assert "Parakeet v3 isn’t downloaded" in notice


def test_the_terminal_fetches_both_and_parakeet_alone_when_nano_fails(
    mac, tmp_path, monkeypatch
) -> None:
    from talkies import diarize

    monkeypatch.setattr(cli, "load_config", lambda: config.Config(transcription=NEW))
    monkeypatch.setattr(diarize, "runtime_installed", lambda: False)
    monkeypatch.setattr(speech_model, "local_path", lambda _name: None)
    asked: list[str] = []
    works = [True]

    def fetch(name, **_kwargs):
        asked.append(name)
        if name == NANO and not works[0]:
            raise RuntimeError("uv failed")
        return tmp_path / name

    monkeypatch.setattr(speech_model, "fetch", fetch)
    assert cli._download_model("auto") == 0 and asked == [NANO, V3, "small.en"]
    asked.clear()
    works[0] = False
    assert cli._download_model("auto") == 0 and asked == [NANO, V3, "small.en"]


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_setup_says_what_else_is_downloaded(tmp_path: Path) -> None:
    page = run_page(
        tmp_path,
        SETUP
        + """
Object.assign(service, { model_ready: false, model_needed: "cohere-transcribe-2.0-nano-4bit",
  model_size: 2161392147, model_also: { label: "Parakeet v3", size: 1254428468 } });
await open();
await click({ action: "setup-step", step: "model" });
await H.advance(0);
return region("step-main").innerHTML;
""",
    )
    assert "2.2 GB" in page
    assert "Then Parakeet v3, 1.3 GB, downloads for meetings and voice notes" in page
