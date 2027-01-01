"""Settings' Language, Speech model and Microphone pickers: what they offer, the service taking
a choice without a restart (between recordings, never during one), and the microphone list on
both platforms. Every model and device here is a fake."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import FakeRecorder, FakeTranscriber, service

from talkies import audio, daemon, nano, parakeet, qwen, speech_model, transcriber
from talkies.audio import AudioError
from talkies.config import TranscriptionConfig, load_config
from talkies.transcriber import AUTO_LANGUAGE, candidates, whisper_language

V3 = parakeet.DEFAULT
V2 = parakeet.PREVIOUS


def _have(monkeypatch, *names: str, runtime: bool = True, gpu: bool = False) -> None:
    """These models are downloaded, no others; Parakeet's runtime installed or not."""

    monkeypatch.setattr(speech_model, "on_disk", lambda name: name in names)
    monkeypatch.setattr(speech_model, "whisper_installed", lambda name: name in names)
    monkeypatch.setattr(parakeet, "runtime_installed", lambda: runtime)
    monkeypatch.setattr(parakeet, "use_mlx", lambda: True)
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: gpu)
    monkeypatch.setattr(qwen, "hindi_detected", lambda: False)
    monkeypatch.setattr(qwen, "runtime_installed", lambda: False)


# --- what "Auto" means ----------------------------------------------------------------------------


def test_auto_language_is_parakeet_v3_hearing_which_then_whisper_for_any(monkeypatch) -> None:
    monkeypatch.setattr(transcriber, "nvidia_gpu", lambda _config: False)
    assert candidates(TranscriptionConfig(language=AUTO_LANGUAGE)) == [V3, "small"]
    # An empty language stays Whisper's any-language, as before the picker.
    assert candidates(TranscriptionConfig(language="")) == ["small"]
    # Whisper is told nothing: it hears the language itself.
    assert whisper_language(AUTO_LANGUAGE) is None
    assert whisper_language("") is None
    assert whisper_language("de") == "de"


def test_whisper_is_not_handed_auto_as_a_language(monkeypatch) -> None:
    seen: dict = {}

    class Model:
        def transcribe(self, _audio, **options):
            seen.update(options)
            return iter(()), SimpleNamespace(language="fr", language_probability=0.9)

    engine = transcriber.Transcriber(TranscriptionConfig(model="small", language=AUTO_LANGUAGE))
    engine._model = Model()
    engine._loaded_backend = "cpu/int8"
    engine.transcribe_samples(__import__("numpy").zeros(16000, dtype="float32"))
    assert seen["language"] is None


# --- the choices ----------------------------------------------------------------------------------


def test_languages_are_auto_english_hindi_then_parakeet_v3s(monkeypatch) -> None:
    _have(monkeypatch, V3)
    choices = speech_model.language_choices(TranscriptionConfig())
    values = [choice["value"] for choice in choices]
    assert values[:3] == [AUTO_LANGUAGE, "en", "hi"]
    assert set(values) == {AUTO_LANGUAGE, "hi", *parakeet.LANGUAGES[V3]}
    assert len(values) == 27  # Auto, Hindi and the 25 languages
    names = [choice["label"] for choice in choices[3:]]
    assert names == sorted(names) and "German" in names
    # v3 is here: every one of its languages works now. Hindi needs Qwen3-ASR.
    assert all(choice["ready"] for choice in choices if choice["value"] != "hi")
    assert choices[2] == {
        "value": "hi",
        "label": "Hindi",
        "ready": False,
        "model": qwen.MODEL,
        "needs": "Qwen3-ASR",
        "size": qwen.WEIGHTS_BYTES + qwen.runtime_bytes(),
    }


@pytest.mark.usefixtures("empty_model_cache")
def test_a_language_whose_model_is_missing_names_it_and_its_size(monkeypatch) -> None:
    _have(monkeypatch, V2)  # an install from before v3: English only
    choices = {
        choice["value"]: choice for choice in speech_model.language_choices(TranscriptionConfig())
    }
    assert choices["en"]["ready"] is True
    assert choices["de"]["ready"] is False
    assert choices["de"]["needs"] == "Parakeet v3"
    assert choices["de"]["size"] == speech_model.SIZES[speech_model.parakeet.HALF_SIZE]


def test_whispers_other_languages_only_with_a_whisper_for_them_downloaded(monkeypatch) -> None:
    _have(monkeypatch, V3, "small.en", "distil-large-v3")  # English Whispers only
    values = [choice["value"] for choice in speech_model.language_choices(TranscriptionConfig())]
    assert "ja" not in values
    _have(monkeypatch, V3, "large-v3-turbo")
    choices = {
        choice["value"]: choice for choice in speech_model.language_choices(TranscriptionConfig())
    }
    assert len(choices) == 101  # Auto and Whisper's 100
    # Japanese works now, with the Whisper that is here rather than a download of small.
    assert choices["ja"] == {
        "value": "ja",
        "label": "Japanese",
        "ready": True,
        "model": "whisper:large-v3-turbo",
        "uses": "Whisper large-v3-turbo",
    }
    assert "model" not in choices["de"]  # Parakeet v3 has German


def test_a_language_written_by_hand_stays_choosable(monkeypatch) -> None:
    _have(monkeypatch, V3)
    choices = speech_model.language_choices(TranscriptionConfig(language="en-GB"))
    assert {"value": "en-GB", "label": "English (en-GB)", "ready": True} in choices


@pytest.mark.usefixtures("empty_model_cache")
def test_models_offered_are_those_that_run_here_with_sizes_and_what_they_are(
    monkeypatch,
) -> None:
    _have(monkeypatch, V3, "small.en")
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano.runtime_for(nano.NATIVE), "unsupported", lambda: None)
    choices = speech_model.model_choices(TranscriptionConfig())
    assert [choice["value"] for choice in choices] == [
        "auto",
        V3,
        V2,
        nano.NANO_4BIT,
        nano.LARGE_4BIT,
        nano.NATIVE,
        "whisper:small.en",
        "whisper:small",
        "whisper:distil-large-v3",
        "whisper:large-v3-turbo",
    ]
    auto, v3, v2 = choices[:3]
    assert auto["description"] == "Chooses a model for your language, now Parakeet v3"
    assert auto["downloaded"] is True
    assert v3 == {
        "value": V3,
        "label": "Parakeet v3",
        "description": "Dictation and meetings in 25 European languages",
        "downloaded": True,
        "size": 1_254_428_468,
        "speaks": True,
    }
    assert v2["downloaded"] is False and v2["size"] == 2_471_596_080
    # Without Parakeet's runtime only Whisper runs: no Parakeet is offered.
    _have(monkeypatch, "small.en", runtime=False)
    values = [choice["value"] for choice in speech_model.model_choices(TranscriptionConfig())]
    assert V3 not in values and V2 not in values and "whisper:small.en" in values


def test_models_that_dont_know_the_language_say_so(monkeypatch) -> None:
    _have(monkeypatch, V3)
    monkeypatch.setattr(nano, "unsupported", lambda: None)
    monkeypatch.setattr(nano.runtime_for(nano.NATIVE), "unsupported", lambda: None)
    choices = {
        choice["value"]: choice["speaks"]
        for choice in speech_model.model_choices(TranscriptionConfig(language="de"))
    }
    assert choices == {
        "auto": True,
        V3: True,
        V2: False,
        nano.NANO_4BIT: False,
        nano.LARGE_4BIT: False,
        nano.NATIVE: False,
        "whisper:small.en": False,
        "whisper:small": True,
        "whisper:distil-large-v3": False,
        "whisper:large-v3-turbo": True,
    }
    assert speech_model.model_speaks(V3, AUTO_LANGUAGE)
    assert not speech_model.model_speaks(V2, AUTO_LANGUAGE)


# --- the microphones ------------------------------------------------------------------------------

AVFOUNDATION = """\
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] MacBook Air Microphone
[AVFoundation indev @ 0x1] [1] Shure MV7
[AVFoundation indev @ 0x1] [2] BlackHole 2ch
"""

PACTL_SHORT = (
    "48\talsa_output.pci-0000_00_1f.3.analog-stereo.monitor\tPipeWire\ts32le 2ch 48000Hz\tIDLE\n"
    "49\talsa_input.pci-0000_00_1f.3.analog-stereo\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED\n"
    "50\talsa_input.usb-Shure_MV7-00.mono-fallback\tPipeWire\ts16le 1ch 48000Hz\tRUNNING\n"
)
PACTL_JSON = [
    {
        "name": "alsa_input.pci-0000_00_1f.3.analog-stereo",
        "description": "Built-in Audio",
        "properties": {"device.bus": "pci", "device.class": "sound"},
    },
    {
        "name": "alsa_input.usb-Shure_MV7-00.mono-fallback",
        "description": "Shure MV7 Mono",
        "properties": {"device.bus": "usb", "device.class": "sound"},
    },
]


SYSTEM_PROFILER = {
    "SPAudioDataType": [
        {
            "_items": [
                {
                    "_name": "MacBook Air Microphone",
                    "coreaudio_device_input": 1,
                    "coreaudio_device_transport": "coreaudio_device_type_builtin",
                },
                {
                    "_name": "Shure MV7",
                    "coreaudio_device_input": 1,
                    "coreaudio_device_transport": "coreaudio_device_type_usb",
                },
                {
                    "_name": "BlackHole 2ch",
                    "coreaudio_device_input": 2,
                    "coreaudio_device_transport": "coreaudio_device_type_virtual",
                },
                {
                    "_name": "MacBook Air Speakers",
                    "coreaudio_device_output": 2,
                    "coreaudio_device_transport": "coreaudio_device_type_builtin",
                },
            ]
        }
    ]
}


def test_macos_lists_avfoundations_audio_inputs_best_first() -> None:
    def run(command, **_kwargs):
        if command[0] == "system_profiler":
            return SimpleNamespace(returncode=0, stdout=json.dumps(SYSTEM_PROFILER), stderr="")
        assert command[:2] == ["ffmpeg", "-hide_banner"]
        return SimpleNamespace(returncode=1, stdout="", stderr=AVFOUNDATION)

    # The USB microphone before the built-in one, the loopback device last.
    assert audio.input_devices(run, macos=True) == [
        {"value": "Shure MV7", "label": "Shure MV7", "kind": "external"},
        {"value": "MacBook Air Microphone", "label": "MacBook Air Microphone", "kind": "builtin"},
        {"value": "BlackHole 2ch", "label": "BlackHole 2ch", "kind": "virtual"},
    ]


def test_macos_without_ffmpeg_lists_them_through_pyav(monkeypatch) -> None:
    from talkies import capture

    monkeypatch.setattr(capture, "avfoundation_listing", lambda: AVFOUNDATION)

    def run(_command, **_kwargs):
        raise FileNotFoundError("ffmpeg")

    # No system_profiler answer either: the names alone still rank them.
    assert [device["value"] for device in audio.input_devices(run, macos=True)] == [
        "Shure MV7",
        "MacBook Air Microphone",
        "BlackHole 2ch",
    ]


def test_linux_lists_sources_without_monitors_by_their_description() -> None:
    def run(command, **_kwargs):
        if command == ["pactl", "list", "short", "sources"]:
            return SimpleNamespace(returncode=0, stdout=PACTL_SHORT, stderr="")
        if command == ["pactl", "-f", "json", "list", "sources"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(PACTL_JSON), stderr="")
        raise AssertionError(command)

    assert audio.input_devices(run, macos=False) == [
        {
            "value": "alsa_input.usb-Shure_MV7-00.mono-fallback",
            "label": "Shure MV7 Mono",
            "kind": "external",
        },
        {
            "value": "alsa_input.pci-0000_00_1f.3.analog-stereo",
            "label": "Built-in Audio",
            "kind": "builtin",
        },
    ]


def test_linux_without_json_shows_source_names_and_without_pactl_nothing() -> None:
    def old_pactl(command, **_kwargs):
        if "-f" in command:
            return SimpleNamespace(returncode=1, stdout="", stderr="Invalid option")
        return SimpleNamespace(returncode=0, stdout=PACTL_SHORT, stderr="")

    assert [device["label"] for device in audio.input_devices(old_pactl, macos=False)] == [
        "alsa_input.usb-Shure_MV7-00.mono-fallback",
        "alsa_input.pci-0000_00_1f.3.analog-stereo",
    ]

    def no_pactl(_command, **_kwargs):
        raise FileNotFoundError("pactl")

    assert audio.input_devices(no_pactl, macos=False) == []

    def hung(command, **_kwargs):
        raise subprocess.TimeoutExpired(command, 3)

    assert audio.input_devices(hung, macos=False) == []


# --- the service ----------------------------------------------------------------------------------


class Built(FakeTranscriber):
    """A transcriber made for a configuration: which model, which language."""

    def __init__(self, config) -> None:
        self.config = SimpleNamespace(model=_resolve(config), language=config.language)
        self.loaded = False
        self.closed = False

    def load(self) -> None:
        self.loaded = True

    def close(self) -> None:
        self.closed = True


def _resolve(config) -> str:
    """resolve_model's answer with v3 downloaded and Whisper small for what v3 doesn't know."""

    if config.model.startswith("whisper:"):
        return config.model.removeprefix("whisper:")
    if config.model != "auto":
        return config.model
    return V3 if speech_model.is_parakeet_language(config.language or "") else "small"


def _service(tmp_path: Path, monkeypatch, *have: str):
    _have(monkeypatch, *(have or (V3, V2)))
    monkeypatch.setattr(daemon, "resolve_model", _resolve)
    monkeypatch.setattr(daemon, "make_transcriber", lambda config, **_: Built(config))
    monkeypatch.setattr(daemon, "publish", lambda _event: None)
    monkeypatch.setattr(daemon, "input_devices", lambda: [{"value": "Shure MV7", "label": "Shure"}])
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Built(instance.config.transcription)
    instance.transcriber.loaded = True
    instance._built_for = instance._speech_key()
    warmed: list[str] = []
    monkeypatch.setattr(instance, "warm_model_in_background", lambda: warmed.append("warm"))
    return instance, warmed


def _set(instance, key: str, value) -> dict:
    return instance.handle({"command": "set_option", "key": key, "value": value})


def test_a_language_applies_at_once_between_recordings_and_is_saved(
    tmp_path: Path, monkeypatch
) -> None:
    instance, warmed = _service(tmp_path, monkeypatch)
    old = instance.transcriber
    assert _set(instance, "language", "de") == {
        "ok": True,
        "key": "language",
        "value": "de",
        "model": "auto",
        "meeting_model": "",
    }
    assert instance.transcriber is not old
    assert instance.transcriber.config.language == "de"
    assert warmed == ["warm"]  # the old one was loaded: the new one loads now, not at dictation
    instance.switch_to_downloaded_model(now=0.0)
    assert old.closed  # its memory let go once nothing uses it
    assert load_config().transcription.language == "de"  # and kept for the next start


def test_going_back_to_a_language_brings_back_the_models_it_was_used_with(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch, V3, V2, qwen.MODEL, "small.en")
    monkeypatch.setattr(qwen, "unsupported", lambda: None)
    config = instance.config.transcription

    def after(**changes: str) -> tuple[str, str]:
        for key, value in changes.items():
            assert _set(instance, key, value)["ok"]
        saved = load_config().transcription
        assert (saved.model, saved.meeting_model) == (config.model, config.meeting_model)
        return saved.model, saved.meeting_model

    _set(instance, "language", "en")
    # Automatic stays what was chosen, whichever model a language needs meanwhile.
    assert after(language="hi") == (qwen.MODEL, "")
    assert after(language="en") == ("auto", "")
    # A model chosen by hand comes back too, also after two languages that don't know it.
    assert after(model="whisper:small.en", meeting_model=V2) == ("whisper:small.en", V2)
    assert after(language="hi") == (qwen.MODEL, "")
    assert after(language="de") == ("auto", "")
    assert after(language="en") == ("whisper:small.en", V2)
    # One chosen by hand meanwhile is the user's: it stays.
    after(language="hi")
    assert after(model=qwen.MODEL, language="en") == (qwen.MODEL, V2)
    # Nor does one come back that would have to be downloaded, while the one at work will do.
    after(model="auto", language="hi")
    _have(monkeypatch, qwen.MODEL)
    assert after(language="en")[0] == qwen.MODEL


def test_a_choice_made_during_a_recording_waits_for_it_to_end(tmp_path: Path, monkeypatch) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    old = instance.transcriber
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"
    assert _set(instance, "language", "fr")["ok"] is True
    assert instance.transcriber is old  # never swapped mid-recording
    assert instance.handle({"command": "speech_settings"})["pending"] is True
    instance.transcriber = old  # the recording finishes with what it started with
    instance.handle({"command": "cancel"})
    instance.switch_to_downloaded_model(now=0.0)  # the service's loop, between recordings
    assert instance.transcriber is not old
    assert instance.transcriber.config.language == "fr"
    assert instance.handle({"command": "speech_settings"})["pending"] is False


def test_a_choice_still_waiting_applies_before_the_next_recording(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    old = instance.transcriber
    instance.handle({"command": "start", "mode": "dictation"})
    _set(instance, "model", V2)
    instance.handle({"command": "cancel"})
    assert instance.transcriber is old  # the loop hasn't come round yet
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.transcriber.config.model == V2


def test_the_same_model_in_the_same_language_is_not_loaded_again(
    tmp_path: Path, monkeypatch
) -> None:
    instance, warmed = _service(tmp_path, monkeypatch)
    old = instance.transcriber
    assert _set(instance, "model", V3)["ok"] is True  # Automatic was v3 already
    assert instance.transcriber is old and warmed == []
    assert load_config().transcription.model == V3


def test_a_language_the_chosen_model_doesnt_know_goes_back_to_automatic(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    _set(instance, "model", V2)
    assert _set(instance, "language", "de")["model"] == "auto"
    assert instance.transcriber.config.model == V3
    saved = load_config().transcription
    assert (saved.model, saved.language) == ("auto", "de")


def test_a_whisper_only_language_uses_the_whisper_already_here(tmp_path: Path, monkeypatch) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch, V3, "large-v3-turbo")
    assert _set(instance, "language", "ja")["model"] == "whisper:large-v3-turbo"
    assert instance.transcriber.config.model == "large-v3-turbo"


def test_choices_that_dont_exist_here_are_refused(tmp_path: Path, monkeypatch) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    old = instance.transcriber
    assert "Not a language" in _set(instance, "language", "tlh")["error"]
    assert "Not a language" in _set(instance, "language", "ja")["error"]  # no Whisper for it
    assert "Not a speech model" in _set(instance, "model", "whisper:huge")["error"]
    assert "name" in _set(instance, "model", True)["error"]
    _set(instance, "language", "de")
    refused = _set(instance, "model", "whisper:small.en")
    assert refused["error"] == (
        "Whisper small.en doesn’t know German: choose another language first"
    )
    assert instance.config.transcription.model == "auto"
    _set(instance, "language", AUTO_LANGUAGE)
    assert _set(instance, "model", V2)["error"] == (
        "Parakeet v2 can’t hear which language is spoken: choose a language first"
    )
    assert old is not instance.transcriber  # German was taken; the refusals changed nothing


def test_a_model_not_downloaded_is_saved_and_the_download_offered(
    tmp_path: Path, monkeypatch
) -> None:
    instance, warmed = _service(tmp_path, monkeypatch, V2)
    instance.transcriber = Built(instance.config.transcription)  # v2... resolved by the fake
    instance._built_for = ("whatever", "en")
    assert _set(instance, "model", V3)["ok"] is True
    status = instance.handle({"command": "status"})
    assert status["model_ready"] is False and status["model_needed"] == V3
    assert warmed == []  # nothing to load until it is downloaded


def test_speech_settings_lists_the_choices_and_the_microphones(tmp_path: Path, monkeypatch) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    settings = instance.handle({"command": "speech_settings"})
    assert settings["language"] == "en" and settings["model"] == "auto"
    assert settings["languages"][0]["value"] == AUTO_LANGUAGE
    assert settings["models"][0]["value"] == "auto"
    assert settings["microphone"] == "auto" and settings["microphone_missing"] is False
    assert settings["microphones"] == [
        {"value": "auto", "label": "Automatic"},
        {"value": "default", "label": "System default"},
        {"value": "Shure MV7", "label": "Shure"},
    ]
    assert settings["automatic"] == {
        "value": "Shure MV7",
        "label": "Shure",
        "reason": "an external microphone",
    }


def test_a_microphone_is_saved_and_used_from_the_next_recording(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    assert _set(instance, "microphone", "Shure MV7") == {
        "ok": True,
        "key": "microphone",
        "value": "Shure MV7",
    }
    assert instance.config.audio.microphone == "Shure MV7"
    assert load_config().audio.microphone == "Shure MV7"
    assert "isn’t connected" in _set(instance, "microphone", "Yeti")["error"]
    assert "Choose a microphone" in _set(instance, "microphone", "")["error"]
    assert _set(instance, "microphone", "default")["ok"] is True


def test_a_saved_microphone_that_is_gone_falls_back_to_the_default(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    _set(instance, "microphone", "Shure MV7")
    monkeypatch.setattr(daemon, "input_devices", lambda: [])  # unplugged
    settings = instance.handle({"command": "speech_settings"})
    assert settings["microphone"] == "Shure MV7" and settings["microphone_missing"] is True

    notes: list[tuple] = []
    monkeypatch.setattr(daemon, "notify", lambda *args, **_kwargs: notes.append(args))

    class Picky(FakeRecorder):
        """Opens only the system default, as ffmpeg does once the chosen one is unplugged."""

        def __init__(self, config) -> None:
            super().__init__()
            self.config = config
            self.opened: list[str] = []

        def start(self, path: Path, *, include_system_audio: bool = False) -> None:
            self.opened.append(self.config.microphone)
            if self.config.microphone != "default":
                raise AudioError(f"Could not open the microphone {self.config.microphone!r}")
            super().start(path, include_system_audio=include_system_audio)

    instance.recorder = Picky(instance.config.audio)
    assert instance.handle({"command": "start", "mode": "dictation"})["state"] == "recording"
    assert instance.recorder.opened == ["Shure MV7", "default"]
    assert instance.recorder.config is instance.config.audio  # the next one tries the Shure again
    assert instance.config.audio.microphone == "Shure MV7"
    assert ("Using the system default microphone", "Shure MV7 isn’t connected") in notes


def test_a_microphone_that_fails_while_connected_is_not_hidden(tmp_path: Path, monkeypatch) -> None:
    instance, _warmed = _service(tmp_path, monkeypatch)
    _set(instance, "microphone", "Shure MV7")

    class Broken(FakeRecorder):
        config = instance.config.audio

        def start(self, path: Path, *, include_system_audio: bool = False) -> None:
            raise AudioError("Device busy")

    instance.recorder = Broken()
    response = instance.handle({"command": "start", "mode": "dictation"})
    assert response["ok"] is False and "Device busy" in response["error"]


def test_a_refused_microphone_is_a_failed_start_that_names_the_setting(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies import mic

    instance, _warmed = _service(tmp_path, monkeypatch)
    _set(instance, "microphone", "Shure MV7")
    monkeypatch.setattr(daemon, "input_devices", lambda: [])  # and it is unplugged as well
    notes: list[tuple] = []
    monkeypatch.setattr(daemon, "notify", lambda *args, **_kwargs: notes.append(args))
    tried: list[str] = []

    class Refused(FakeRecorder):
        config = instance.config.audio

        def start(self, path: Path, *, include_system_audio: bool = False) -> None:
            tried.append(self.config.microphone)
            raise mic.MicrophoneRefused(mic.REFUSALS["denied"])

    instance.recorder = Refused()
    response = instance.handle({"command": "start", "mode": "dictation"})
    assert response["ok"] is False and instance.active is None
    assert notes == [("Talkies can’t use the microphone", mic.REFUSALS["denied"])]
    assert tried == ["Shure MV7"]  # no other microphone is tried


def test_the_window_reads_the_pickers_and_sends_a_choice(tmp_path: Path) -> None:
    from urllib.request import Request, urlopen

    from test_dashboard import KEY, TOKEN, FakeService, _send_json

    from talkies.dashboard import start_dashboard
    from talkies.store import TranscriptStore

    class Service(FakeService):
        def handle(self, request):
            if request["command"] == "speech_settings":
                self.requests.append(request)
                return {"ok": True, "language": "en", "languages": [], "microphones": []}
            if request["command"] == "set_option" and request["key"] == "language":
                self.requests.append(request)
                return {"ok": True}
            return super().handle(request)

    service_ = Service(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service_, port=0, token=TOKEN)
    try:
        with urlopen(Request(f"{handle.url}api/speech", headers=KEY), timeout=5) as response:
            assert json.loads(response.read())["language"] == "en"
        sent = _send_json(f"{handle.url}api/options", "POST", {"key": "language", "value": "de"})
        assert sent["ok"] is True
    finally:
        handle.shutdown()
    assert service_.requests == [
        {"command": "speech_settings"},
        {"command": "set_option", "key": "language", "value": "de"},
    ]


# --- Automatic: the microphones ranked -----------------------------------------------------------


def _ranked(devices: list[dict]) -> list[str]:
    return [device["value"] for device in audio.rank_microphones(devices)]


def test_a_mac_ranks_headset_then_external_then_built_in_bluetooth_and_virtual_last() -> None:
    devices = [
        {
            "value": "MacBook Pro Microphone",
            "label": "MacBook Pro Microphone",
            "transport": "builtin",
        },
        {"value": "BlackHole 2ch", "label": "BlackHole 2ch", "transport": "virtual"},
        {"value": "AirPods Pro", "label": "AirPods Pro", "transport": "bluetooth"},
        {
            "value": "Demo iPhone Microphone",
            "label": "Demo iPhone Microphone",
            "transport": "unknown",
        },
        {
            "value": "Studio Display Microphone",
            "label": "Studio Display Microphone",
            "transport": "usb",
        },
        {"value": "Yeti Stereo Microphone", "label": "Yeti Stereo Microphone", "transport": "usb"},
        {"value": "USB Headset", "label": "USB Headset", "transport": "usb"},
        {"value": "Aggregate Device", "label": "Aggregate Device", "transport": "aggregate"},
        {"value": "ZoomAudioDevice", "label": "ZoomAudioDevice", "transport": "virtual"},
    ]
    assert _ranked(devices) == [
        "USB Headset",
        "Yeti Stereo Microphone",
        "Studio Display Microphone",
        "MacBook Pro Microphone",
        "AirPods Pro",
        "BlackHole 2ch",
        "Aggregate Device",
        "ZoomAudioDevice",
        "Demo iPhone Microphone",
    ]
    chosen, reason = audio.automatic_microphone(devices)
    assert chosen["value"] == "USB Headset" and "headset" in reason


def test_a_mac_without_transports_ranks_by_name() -> None:
    names = [
        "MacBook Air Microphone",
        "AirPods",
        "Loopback Audio",
        "Demo iPhone Microphone",
        "Shure MV7",
    ]
    devices = [{"value": name, "label": name} for name in names]
    assert _ranked(devices) == [
        "Shure MV7",
        "MacBook Air Microphone",
        "AirPods",
        "Loopback Audio",
        "Demo iPhone Microphone",
    ]


HDA = "alsa_input.pci-0000_00_1f.3-platform-skl_hda_dsp_generic.HiFi__hw_sofhdadsp"
LINUX_SOURCES = [
    {
        "name": f"{HDA}__source",
        "description": "Headphones Stereo Microphone",
        "active_port": "[In] Mic2",
        "ports": [{"name": "[In] Mic2", "availability": "not available"}],
        "properties": {"device.bus": "pci", "device.class": "sound"},
    },
    {
        "name": f"{HDA}_6__source",
        "description": "Digital Microphone",
        "active_port": "[In] Mic1",
        "ports": [{"name": "[In] Mic1", "availability": "availability unknown"}],
        "properties": {"device.bus": "pci", "device.class": "sound"},
    },
    {
        "name": "bluez_input.00_11_22_33_44_55.0",
        "description": "Demo Buds",
        "properties": {"device.bus": "bluetooth", "device.form_factor": "headset"},
    },
    {
        "name": "alsa_input.usb-Demo_Webcam-02.analog-stereo",
        "description": "Demo Webcam Analog Stereo",
        "properties": {"device.bus": "usb", "device.form_factor": "webcam"},
    },
    {
        "name": "alsa_input.usb-Demo_Headset-00.mono-fallback",
        "description": "Demo Headset Mono",
        "properties": {"device.bus": "usb", "device.form_factor": "headset"},
    },
    {
        "name": "echo-cancel-source",
        "description": "Echo-Cancel Source",
        "properties": {"media.class": "Audio/Source/Virtual", "device.class": "filter"},
    },
]


def _linux_run(sources: list[dict]):
    short = "".join(
        f"{i}\t{s['name']}\tPipeWire\ts16le 1ch 48000Hz\tIDLE\n" for i, s in enumerate(sources)
    )
    short += "99\talsa_output.pci-0000_00_1f.3.analog-stereo.monitor\tPipeWire\ts32le\tIDLE\n"

    def run(command, **_kwargs):
        if command == ["pactl", "list", "short", "sources"]:
            return SimpleNamespace(returncode=0, stdout=short, stderr="")
        if command == ["pactl", "-f", "json", "list", "sources"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps(sources), stderr="")
        raise AssertionError(command)

    return run


def test_linux_ranks_usb_headset_first_and_skips_an_empty_jack() -> None:
    devices = audio.input_devices(_linux_run(LINUX_SOURCES), macos=False)
    assert [(device["label"], device["kind"]) for device in devices] == [
        ("Demo Headset Mono", "headset"),
        ("Demo Webcam Analog Stereo", "camera"),
        ("Digital Microphone", "builtin"),
        ("Demo Buds", "bluetooth"),
        ("Echo-Cancel Source", "virtual"),
        ("Headphones Stereo Microphone", "unplugged"),  # nothing in the headset jack
    ]
    assert audio.automatic_microphone(devices)[0]["label"] == "Demo Headset Mono"
    # Unplug the USB headset and the webcam: the laptop's own microphone, not the Bluetooth one.
    rest = [s for s in LINUX_SOURCES if "usb" not in s["name"]]
    chosen, reason = audio.automatic_microphone(audio.input_devices(_linux_run(rest), macos=False))
    assert chosen["label"] == "Digital Microphone" and "built-in" in reason


def test_a_plugged_in_jack_headset_ranks_first() -> None:
    plugged = [dict(source) for source in LINUX_SOURCES[:2]]
    plugged[0]["ports"] = [{"name": "[In] Mic2", "availability": "available"}]
    devices = audio.input_devices(_linux_run(plugged), macos=False)
    assert [device["kind"] for device in devices] == ["headset", "builtin"]


def test_automatic_never_picks_a_virtual_or_iphone_microphone() -> None:
    devices = [
        {"value": "BlackHole 2ch", "label": "BlackHole 2ch"},
        {"value": "Demo iPhone Microphone", "label": "Demo iPhone Microphone"},
    ]
    chosen, reason = audio.automatic_microphone(devices)
    assert chosen is None and "choose one" in reason
    assert audio.automatic_microphone([]) == (
        None,
        "no microphone was found, so the system default is used",
    )
    chosen, _ = audio.automatic_microphone([*devices, {"value": "AirPods", "label": "AirPods"}])
    assert chosen["value"] == "AirPods"  # Bluetooth beats no microphone at all


class DeviceRecorder(FakeRecorder):
    """Records which device each recording opened."""

    def __init__(self, config) -> None:
        super().__init__()
        self.config = config
        self.opened: list[str] = []
        self.missing: set[str] = set()

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        if self.config.microphone in self.missing:
            raise AudioError(f"{self.config.microphone} is gone")
        self.opened.append(self.config.microphone)
        super().start(path, include_system_audio=include_system_audio)


def _mic_service(tmp_path: Path, monkeypatch, devices: list[dict]):
    instance, _warmed = _service(tmp_path, monkeypatch)
    listing = [dict(device) for device in devices]
    monkeypatch.setattr(daemon, "input_devices", lambda: audio.rank_microphones(listing))
    instance.recorder = DeviceRecorder(instance.config.audio)
    return instance, listing


MAC_DEVICES = [
    {"value": "MacBook Air Microphone", "label": "MacBook Air Microphone", "transport": "builtin"},
    {"value": "USB Headset", "label": "USB Headset", "transport": "usb"},
]


def test_automatic_records_with_the_best_microphone_and_settings_say_why(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _listing = _mic_service(tmp_path, monkeypatch, MAC_DEVICES)
    assert instance.config.audio.microphone == "auto"
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.recorder.opened == ["USB Headset"]
    assert instance.config.audio.microphone == "auto"  # the setting itself stays Automatic
    automatic = instance.handle({"command": "speech_settings"})["automatic"]
    assert automatic["label"] == "USB Headset" and "nearest your mouth" in automatic["reason"]


def test_a_microphone_chosen_by_name_stays_chosen_over_a_better_one(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _listing = _mic_service(tmp_path, monkeypatch, MAC_DEVICES)
    assert _set(instance, "microphone", "MacBook Air Microphone")["ok"] is True
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.recorder.opened == ["MacBook Air Microphone"]
    assert load_config().audio.microphone == "MacBook Air Microphone"
    assert _set(instance, "microphone", "auto")["ok"] is True
    assert load_config().audio.microphone == "auto"


def test_automatics_pick_unplugged_falls_back_and_is_picked_again(
    tmp_path: Path, monkeypatch
) -> None:
    instance, listing = _mic_service(tmp_path, monkeypatch, MAC_DEVICES)
    instance.rank_microphones()  # the headset, looked up a moment ago
    listing.pop()  # and then unplugged
    instance.recorder.missing.add("USB Headset")
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.recorder.opened == ["default"]
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.recorder.opened == ["default", "MacBook Air Microphone"]


def test_automatic_never_falls_back_to_a_default_that_may_be_loopback(
    tmp_path: Path, monkeypatch
) -> None:
    # BlackHole alone is listed (and may well be the system default): no recording at all,
    # rather than one of the computer's own sound. No list at all still means the default.
    instance, listing = _mic_service(
        tmp_path, monkeypatch, [{"value": "BlackHole 2ch", "label": "BlackHole 2ch"}]
    )
    response = instance.handle({"command": "start", "mode": "dictation"})
    assert response["ok"] is False and "Choose one in Preferences" in response["error"]
    assert instance.recorder.opened == []
    listing.clear()
    instance.rank_microphones()
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.recorder.opened == ["default"]


def test_automatic_looks_again_only_when_due_and_never_during_a_recording(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _listing = _mic_service(tmp_path, monkeypatch, MAC_DEVICES)
    looked: list[int] = []
    monkeypatch.setattr(
        daemon, "input_devices", lambda: looked.append(1) or audio.rank_microphones(MAC_DEVICES)
    )
    snapshot = instance.rank_microphones()
    assert len(looked) == 1
    instance.rank_microphones_if_due(now=snapshot["at"] + 1)
    assert len(looked) == 1  # not due yet
    instance.active = object()
    instance.rank_microphones_if_due(now=snapshot["at"] + 999)
    assert len(looked) == 1  # recording: not now
    instance.active = None
    instance.config.audio.microphone = "default"
    instance.rank_microphones_if_due(now=snapshot["at"] + 999)
    assert len(looked) == 1  # not Automatic: never
