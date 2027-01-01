import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from mac_keyboard import eventually

from talkies.audio import AudioError
from talkies.config import Config, config_dir, load_config
from talkies.daemon import TalkiesService
from talkies.injector import UndoByHand


class FakeRecorder:
    def __init__(self) -> None:
        self.path: Path | None = None
        self.system_audio = False

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF" + b"0" * 32 + b"data" + b"0" * 64)  # some sound, at once
        self.path = path
        self.system_audio = include_system_audio

    def stop(self) -> Path:
        assert self.path is not None
        return self.path


class FakeTranscriber:
    loaded = True
    backend = "cpu/int8"

    def transcribe(self, _path: Path):
        return "hello new line world", {"model": "fake"}


class FailingTranscriber(FakeTranscriber):
    def transcribe(self, _path: Path):
        raise RuntimeError("model failed")


class SilentTranscriber(FakeTranscriber):
    def transcribe(self, _path: Path):
        return "", {"model": "fake"}


class ColdTranscriber(FakeTranscriber):
    def __init__(self) -> None:
        self.loaded = False
        self.did_load = Event()

    def load(self) -> None:
        self.loaded = True
        self.did_load.set()


class EmptyRecorder(FakeRecorder):
    process = None

    def stop(self) -> Path:
        assert self.path is not None
        self.path.write_bytes(b"")
        raise AudioError("The recording was empty")


class FakeInjector:
    def __init__(self) -> None:
        self.value = ""
        self.target = None

    def capture_target(self) -> str:
        return "42"

    def copy_selection(self) -> str | None:
        return None  # nothing is selected

    submitted = 0
    returns = 0
    focus_moved = False

    def inject(
        self,
        text: str,
        *,
        paste: bool = True,
        target_window_id: str | None = None,
        submit: bool = False,
        same_target: bool = False,
        not_into=None,
    ) -> bool:
        self.value = text
        self.target = target_window_id
        if submit and self.focus_moved:
            return False
        self.submitted += submit
        self.same_target = same_target
        return submit

    def press_return(self, target: str | None = None) -> bool:
        self.return_target = target
        if self.focus_moved:
            return False
        self.returns += 1
        return True

    undos = 0

    def undo(self, into=None) -> None:
        self.undos += 1


class FakeHotkeys:
    running = True
    talk_button_reaches_apps = False

    def __init__(self) -> None:
        self.hold_key = "Control_R"

    def recommendation(self) -> str:
        return "Hyper_L"

    def begin_capture(self) -> dict[str, str]:
        return {"state": "waiting"}

    def capture_status(self) -> dict[str, str]:
        return {"state": "captured", "binding": "Hyper_L"}

    def set_hold_key(self, binding: str) -> None:
        self.hold_key = binding


def service(tmp_path: Path, monkeypatch) -> TalkiesService:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr("talkies.daemon.notify", lambda *_args, **_kwargs: None)
    # Voices are told apart only where a test asks for it (the models may be on this machine).
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: False)
    instance = TalkiesService(Config())
    instance.config.behavior.sound_cues = False  # Processing tests choose desktop audio explicitly.
    instance.recorder = FakeRecorder()
    instance.transcriber = FakeTranscriber()
    instance.injector = FakeInjector()
    return instance


def test_dictation_toggle_records_transcribes_and_injects(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    started = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 1.0})
    assert started["state"] == "recording"
    finished = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 2.0})
    assert finished["text"] == "hello\nworld"
    assert instance.injector.value == "hello\nworld"
    assert instance.injector.target == "42"
    assert finished["audio_path"] is not None
    assert Path(finished["audio_path"]).exists()


def test_cancel_saves_without_paste_and_undo_restores(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    cancelled = instance.handle({"command": "cancel"})
    assert cancelled["ok"] is True
    assert cancelled["status"] == "cancelled"
    assert instance.injector.value == ""
    assert instance.store.get(cancelled["transcript_id"])["status"] == "cancelled"
    restored = instance.handle({"command": "undo"})
    assert restored["ok"] is True
    assert instance.injector.value == "hello\nworld"
    assert instance.store.get(cancelled["transcript_id"])["status"] == "pasted"


def test_dashboard_copy_does_not_claim_paste(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    transcript_id = instance.store.save(
        mode="dictation",
        text="remember this",
        audio_path=None,
        note_path=None,
        metadata={},
        status="cancelled",
    )
    result = instance.handle({"command": "paste_transcript", "transcript_id": transcript_id})
    assert result["delivery"] == "clipboard"
    assert instance.injector.value == "remember this"
    assert instance.store.get(transcript_id)["status"] == "cancelled"


def test_a_meetings_notes_alone_are_copied(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    notes = "**Summary** Launch moved.\n\n- [ ] Tom: send the build"
    meeting = instance.store.save(
        mode="meeting",
        text="the whole transcript",
        audio_path=None,
        note_path=None,
        metadata={"summary": notes, "notes": "my private jottings"},
        status="saved",
    )
    result = instance.handle(
        {"command": "paste_transcript", "transcript_id": meeting, "what": "notes"}
    )
    assert result["delivery"] == "clipboard" and instance.injector.value == notes
    bare = instance.store.save(
        mode="meeting", text="words", audio_path=None, note_path=None, metadata={}, status="saved"
    )
    refused = instance.handle(
        {"command": "paste_transcript", "transcript_id": bare, "what": "notes"}
    )
    assert refused["ok"] is False and "no notes" in refused["error"]
    assert instance.injector.value == notes  # nothing else was copied


def test_a_private_dictation_is_copied_on_this_mac_alone(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from talkies import daemon

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    local: list[str] = []
    monkeypatch.setattr(
        daemon.macos_pasteboard, "copy_this_mac_only", lambda text: local.append(text) or True
    )
    # In front is something that takes no text, so an earlier dictation is copied instead.
    shown = SimpleNamespace(field="page", writable=False, terminal=False, target="Reader")
    instance.injector.capture_target = lambda: "Reader"
    instance.injector.capture_place = lambda _target: shown
    said = {"mode": "dictation", "audio_path": None, "note_path": None}
    for private in (False, True):
        number = instance.store.save(**said, text="the words", metadata={"private": private})
        for ways in (
            lambda number=number: instance.paste_said(number, or_copy=True),
            lambda: instance.paste_last(paste=False),
        ):
            instance.injector.value = ""
            local.clear()
            assert ways()["delivery"] == "clipboard"
            assert (instance.injector.value, local) == (
                ("", ["the words"]) if private else ("the words", [])
            )


def test_the_users_own_notes_of_a_meeting_can_be_copied(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    saved = {"text": "words", "audio_path": None, "note_path": None, "mode": "meeting"}
    noted = instance.store.save(**saved, metadata={"notes": "- call Ana\n", "summary": "It went"})
    request = {"command": "paste_transcript", "transcript_id": noted, "what": "mine"}
    assert instance.handle(request)["ok"] is True and instance.injector.value == "- call Ana"
    without = instance.store.save(**saved, metadata={"summary": "It went"})
    refused = instance.handle({**request, "transcript_id": without})
    assert refused["ok"] is False and "You took no notes" in refused["error"]


def test_a_private_meetings_copy_stays_on_this_mac(tmp_path: Path, monkeypatch) -> None:
    # Universal Clipboard would hand the general pasteboard to the user's other devices: a
    # private meeting's notes or transcript go on it as this Mac's alone.
    from talkies import daemon

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    local: list[str] = []
    monkeypatch.setattr(
        daemon.macos_pasteboard, "copy_this_mac_only", lambda text: local.append(text) or True
    )
    meta = {"private": True, "summary": "the private notes"}
    private = instance.store.save(
        mode="meeting", text="the private words", audio_path=None, note_path=None, metadata=meta
    )
    for what, text in (("text", "the private words"), ("notes", "the private notes")):
        request = {"command": "paste_transcript", "transcript_id": private, "what": what}
        assert instance.handle(request)["delivery"] == "clipboard"
        assert local[-1] == text
    assert instance.injector.value == ""  # never the shared pasteboard
    # It fails closed: not copied rather than copied where it can sync.
    monkeypatch.setattr(daemon.macos_pasteboard, "copy_this_mac_only", lambda text: False)
    refused = instance.handle({"command": "paste_transcript", "transcript_id": private})
    assert refused["ok"] is False and instance.injector.value == ""
    # Others are copied as before.
    shared = instance.store.save(
        mode="meeting", text="open words", audio_path=None, note_path=None, metadata={}
    )
    instance.handle({"command": "paste_transcript", "transcript_id": shared})
    assert instance.injector.value == "open words" and local == [
        "the private words",
        "the private notes",
    ]


def test_dictionary_updates_persist_and_apply_to_dictation(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    result = instance.handle(
        {"command": "set_replacement", "phrase": "hello", "replacement": "Howdy"}
    )
    assert result["ok"] is True
    assert instance.config.replacements["hello"] == "Howdy"
    assert "Howdy" in (tmp_path / "config/talkies/config.toml").read_text()
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "Howdy\nworld"


def test_hotkey_capture_and_save_apply_live_and_persist(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    listener = FakeHotkeys()
    instance.hotkeys = listener
    assert instance.hotkey_info()["recommendation"] == "Hyper_L"
    assert instance.start_hotkey_capture() == {"state": "waiting"}
    assert instance.hotkey_capture_status()["binding"] == "Hyper_L"
    instance.set_hotkey("Super_L + Shift_L + F23")
    assert listener.hold_key == "Super_L+Shift_L+F23"
    assert instance.config.behavior.hold_key == listener.hold_key
    assert (tmp_path / "config/talkies/config.toml").exists()
    assert (
        'hold_key = "Super_L+Shift_L+F23"' in (tmp_path / "config/talkies/config.toml").read_text()
    )


def test_key_repeat_does_not_toggle_recording(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    started = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 10.0})
    repeated = instance.handle({"command": "toggle", "mode": "dictation", "request_time": 10.1})
    assert started["state"] == "recording"
    assert repeated["state"] == "recording"
    assert repeated["ignored"] is True


def test_recording_start_warms_cold_model_in_background(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    cold = ColdTranscriber()
    instance.transcriber = cold
    instance.handle({"command": "start", "mode": "dictation"})
    assert cold.did_load.wait(timeout=1)
    assert cold.loaded is True


def test_loaded_model_is_released_only_after_idle_timeout(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = 60
    instance._last_model_activity = 100
    assert instance.should_release_model(now=159.9) is False
    assert instance.should_release_model(now=160) is True
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.should_release_model(now=1000) is False


def test_meeting_uses_system_audio_and_writes_note(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.recorder.system_audio is True
    finished = instance.handle({"command": "stop"})
    assert finished["note_path"]
    assert Path(finished["note_path"]).exists()
    assert finished["audio_path"]


def test_failed_transcription_reports_and_keeps_raw_audio(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = FailingTranscriber()
    instance.handle({"command": "start", "mode": "note"})
    path = instance.active.path
    finished = instance.handle({"command": "stop"})
    assert finished["ok"] is False
    assert "Its sound is kept" in finished["error"]
    assert path.exists()


def test_empty_recording_recovers_to_idle(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.recorder = EmptyRecorder()
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance.handle({"command": "start", "mode": "dictation"})
    path = instance.active.path
    failed = instance.handle({"command": "stop"})
    assert failed["ok"] is False
    assert instance.status()["state"] == "idle"
    assert not path.exists()
    assert states[-1] == {
        "kind": "quiet",
        "message": "Didn’t catch that",
        "detail": "No audio captured",
    }


def test_no_speech_recording_closes_listening_overlay(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SilentTranscriber()
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance.config.behavior.keep_dictation_audio = True
    instance.handle({"command": "start", "mode": "dictation"})
    path = instance.active.path
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and finished["status"] == "failed"
    assert finished["text"] == ""
    assert instance.status()["state"] == "idle"
    assert states[-1]["detail"] == "Sound kept"
    assert instance.store.get(finished["transcript_id"])["audio_path"] == str(path)
    assert path.exists()


def test_silent_note_with_kept_audio_is_saved_to_retry(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SilentTranscriber()
    instance.config.behavior.keep_note_audio = True
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance.handle({"command": "start", "mode": "note"})
    finished = instance.handle({"command": "stop"})
    item = instance.store.get(finished["transcript_id"])
    assert item["status"] == "failed" and item["audio_path"]


def _write_wav(path: Path, seconds: float = 1.0) -> None:
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * int(16000 * seconds))


def test_model_is_not_released_while_a_long_recording_transcribes(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = 60
    release_checks: list[bool] = []

    class WatchedTranscriber(FakeTranscriber):
        def transcribe(self, path: Path):
            # The recording outlasted the idle timeout before transcription began.
            release_checks.append(instance.should_release_model(now=10**9))
            return super().transcribe(path)

    instance.transcriber = WatchedTranscriber()
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert release_checks == [False]
    assert finished["text"] == "hello\nworld"


def test_startup_recovers_interrupted_audio_and_retry_transcribes_it(
    tmp_path: Path, monkeypatch
) -> None:
    service(tmp_path, monkeypatch)
    recording = tmp_path / "data" / "talkies" / "recordings"
    lost = recording / "2026-09-30_20-49-29-000082-dictation.wav"
    _write_wav(lost, seconds=2)
    (recording / "2026-09-30_20-50-00-000000-dictation.wav").write_bytes(b"")

    instance = TalkiesService(Config())
    instance.transcriber = FakeTranscriber()
    failed = instance.store.search(status="failed")
    assert [item["audio_path"] for item in failed] == [str(lost)]
    assert failed[0]["created_at"].startswith("2026-09-30T20:49:29")
    assert failed[0]["duration_seconds"] == 2

    retried = instance.handle({"command": "retry_transcript", "transcript_id": failed[0]["id"]})
    assert retried["ok"] is True
    item = instance.store.get(int(failed[0]["id"]))
    assert item["status"] == "saved"
    assert item["text"] == "hello\nworld"
    assert lost.exists()

    again = TalkiesService(Config())
    assert again.store.search(status="failed") == []


def test_retry_reports_missing_audio(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    transcript_id = instance.store.save(
        mode="dictation",
        text="",
        audio_path=tmp_path / "gone.wav",
        note_path=None,
        metadata={},
        status="failed",
    )
    response = instance.handle({"command": "retry_transcript", "transcript_id": transcript_id})
    assert response["ok"] is False
    assert "no longer available" in response["error"]


def test_daemon_shutdown_finishes_an_active_recording(tmp_path, monkeypatch) -> None:
    from talkies.daemon import Daemon

    stopped = []

    class Recorder:
        def stop(self):
            stopped.append(True)
            return tmp_path / "x.wav"

    service = SimpleNamespace(active=object(), recorder=Recorder(), _capture_lock=threading.RLock())
    daemon = Daemon.__new__(Daemon)
    daemon.service = service
    daemon._finish_active_recording()
    assert stopped == [True]
    assert service.active is None


@pytest.mark.parametrize("command", ["start", "status"])  # answered by the loop, by a thread
def test_daemon_survives_a_client_that_hangs_up_before_the_reply(command, monkeypatch) -> None:
    import socket

    from talkies.daemon import Daemon

    replied = threading.Event()
    reply = Daemon._reply

    def noted(connection, response) -> None:
        reply(connection, response)
        replied.set()

    monkeypatch.setattr(Daemon, "_reply", staticmethod(noted))
    answer = {"ok": True, "state": "idle"}

    def begin(_request) -> dict:
        client.close()
        return answer

    daemon = Daemon(SimpleNamespace(begin=begin))
    client, server = socket.socketpair()
    with server:
        client.sendall(json.dumps({"command": command}).encode() + b"\n")
        assert daemon._serve_connection(server) == (answer if command == "start" else {})
        assert replied.wait(60)  # and raised nothing


class OneWordTranscriber(FakeTranscriber):
    def transcribe(self, _path: Path):
        return "hello", {"model": "fake"}


@pytest.mark.parametrize(
    ("mode", "cancelled", "read"),
    [("dictation", False, True), ("dictation", True, False), ("note", False, False)],
)
def test_the_keyboard_layout_is_read_as_the_key_goes_up(
    tmp_path: Path, monkeypatch, mode, cancelled, read
) -> None:
    """Long after its start, a dictation's paste would wait for a new reading: the
    transcription hides it instead."""

    from talkies import daemon, keylayout

    instance = service(tmp_path, monkeypatch)
    instance.start(mode)
    heard = instance.transcriber.transcribe
    seen = []
    layout = SimpleNamespace(prepare=lambda: seen.append("read"))
    monkeypatch.setattr(keylayout, "current", layout)
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    instance.transcriber.transcribe = lambda *a, **k: seen.append("transcribe") or heard(*a, **k)
    instance.stop(cancelled=cancelled)
    assert seen[:1] == (["read"] if read else ["transcribe"])


class RefusingInjector(FakeInjector):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def inject(self, text: str, *, paste: bool = True, **_kwargs) -> None:
        raise self.error


def overlay_states(monkeypatch) -> list[dict[str, object]]:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Mail")
    return states


def test_hold_recording_is_live_and_cancelable(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    status = instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    assert status["hands_free"] is False
    assert states[-1]["kind"] == "live"
    assert states[-1]["message"] == "Listening"
    assert states[-1]["started_at"] == instance.active.started_at.timestamp()
    assert "action" not in states[-1]  # live defaults to cancel


def test_hands_free_start_toggle_and_mid_recording_lock(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    assert states[-1]["kind"] == "handsfree" and states[-1]["message"] == "Hands-free"
    instance.handle({"command": "cancel"})

    instance.handle({"command": "toggle", "mode": "dictation", "request_time": 1.0})
    assert states[-1]["kind"] == "handsfree"
    assert instance.status()["hands_free"] is True
    instance.handle({"command": "cancel"})

    instance.handle({"command": "start", "mode": "dictation"})
    started_at = states[-1]["started_at"]
    locked = instance.handle({"command": "hands_free", "source": "hotkey"})
    assert locked["hands_free"] is True
    assert states[-1]["kind"] == "handsfree"
    # The clock keeps counting from the original start.
    assert states[-1]["started_at"] == started_at


def test_hands_free_without_a_recording_is_harmless(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.handle({"command": "hands_free"}) == {
        "ok": False,
        "error": "Nothing is being recorded",
    }


def test_paste_ends_on_word_count_target_app_and_undo(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert {"kind": "work", "message": "Transcribing"} in states
    assert states[-1] == {
        "kind": "done",
        "message": "2 words",
        "detail": "→ Mail",
        "action": "undo_paste",
    }

    instance.transcriber = OneWordTranscriber()
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1]["message"] == "1 word"


def test_x11_class_names_are_capitalised_for_the_overlay(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "firefox")
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1]["detail"] == "→ Firefox"


def test_clipboard_only_dictation_offers_no_undo(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.paste = False
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1] == {"kind": "done", "message": "2 words", "detail": "Copied"}
    assert instance.handle({"command": "undo_paste"})["ok"] is False


def test_undo_paste_only_soon_after_and_in_the_same_app(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    assert instance.handle({"command": "undo_paste"}) == {"ok": False, "error": "Nothing to undo"}

    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    undone = instance.handle({"command": "undo_paste"})
    assert undone == {"ok": True, "transcript_id": finished["transcript_id"]}
    assert instance.injector.undos == 1
    assert states[-1] == {"kind": "quiet", "message": "Paste undone"}
    # One paste, one undo.
    assert instance.handle({"command": "undo_paste"})["ok"] is False
    assert instance.injector.undos == 1

    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    instance._last_paste.at -= 11
    assert instance.handle({"command": "undo_paste"})["ok"] is False

    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    monkeypatch.setattr(instance.injector, "capture_target", lambda: "99")
    moved = instance.handle({"command": "undo_paste"})
    assert moved["ok"] is False and "not in front" in moved["error"]
    assert instance.injector.undos == 1


def test_undo_paste_leaves_a_named_app_alone_when_the_paste_went_to_an_unnamed_one(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance.injector, "capture_target", lambda: None)
    for now_in_front, undos in [("wayland:7:gedit", 0), (None, 1)]:
        instance.handle({"command": "start", "mode": "dictation"})
        instance.handle({"command": "stop"})
        monkeypatch.setattr(instance.injector, "capture_target", lambda app=now_in_front: app)
        assert instance.handle({"command": "undo_paste"})["ok"] is bool(undos)
        assert instance.injector.undos == undos
        monkeypatch.setattr(instance.injector, "capture_target", lambda: None)


def test_an_undo_that_pressed_nothing_says_so_on_the_pill(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})

    def undo(_into) -> None:
        raise UndoByHand("⌘Z")

    monkeypatch.setattr(instance.injector, "undo", undo)
    refused = instance.handle({"command": "undo_paste"})
    assert refused["ok"] is False and "Press ⌘Z yourself" in refused["error"]
    assert states[-1] == {"kind": "error", "message": "Couldn’t undo", "detail": "Press ⌘Z"}


def test_failed_transcription_shows_an_error_with_audio_kept(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = FailingTranscriber()
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1] == {
        "kind": "error",
        "message": "Not written",
        "detail": "Sound kept",
    }


def test_cancel_is_quiet(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    undo = {"action": "bring_back", "auto_hide_ms": 4000}  # the way back for a slip of the finger
    assert states[-1] == {"kind": "quiet", "message": "Cancelled", **undo}


def test_voice_note_records_hands_free_and_ends_saved(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "note"})
    assert states[-1]["kind"] == "handsfree" and states[-1]["message"] == "Voice note"
    instance.handle({"command": "stop"})
    assert states[-1] == {"kind": "done", "message": "Note saved", "detail": "2 words"}


def test_missing_accessibility_asks_for_it(tmp_path: Path, monkeypatch) -> None:
    from talkies.injector import AccessibilityRequired, InjectionError

    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.injector = RefusingInjector(AccessibilityRequired("Pasting needs Accessibility"))
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1] == {
        "kind": "error",
        "message": "Allow Accessibility",
        "detail": "Text is on the clipboard",
        "action": "open_permissions",
    }

    instance.injector = RefusingInjector(InjectionError("xdotool failed"))
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert states[-1] == {
        "kind": "error",
        "message": "Couldn’t paste",
        "detail": "Saved in history",
    }


def test_open_permissions_is_a_no_op_on_linux(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    assert instance.handle({"command": "open_permissions"}) == {"ok": True, "opened": None}


def test_open_permissions_opens_accessibility_on_macos(tmp_path: Path, monkeypatch) -> None:
    from talkies import macos

    instance = service(tmp_path, monkeypatch)
    opened: list[bool] = []
    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    monkeypatch.setattr(macos, "open_accessibility_settings", lambda: opened.append(True))
    told: list[str] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *words, **_how: told.extend(words))
    # It works even while a transcription holds the operation lock.
    with instance._operation_lock:
        response = instance.handle({"command": "open_permissions"})
    assert response == {"ok": True, "opened": macos.ACCESSIBILITY_SETTINGS_URL}
    assert opened == [True]
    # Said as the list opens: after an update the switch can be on there and no longer count.
    assert told[-1] == "If it is on already, turn it off and on again"


class ResettableHotkeys(FakeHotkeys):
    resets = 0

    def reset_recording(self) -> None:
        self.resets += 1


def test_overlay_stop_and_cancel_resync_the_hold_key(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.hotkeys = ResettableHotkeys()
    instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    instance.handle({"command": "stop", "source": "hotkey"})
    assert instance.hotkeys.resets == 0
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    instance.handle({"command": "stop"})
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.hotkeys.resets == 2


def test_hotkey_start_reports_whether_the_key_is_locked(monkeypatch) -> None:
    from talkies.daemon import Daemon

    requests: list[dict[str, object]] = []

    class Listener:
        def __init__(self, callback, *, hold_key: str, talk_button: str) -> None:
            self.callback = callback
            self.machine = SimpleNamespace(locked=True)

    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    monkeypatch.setattr("talkies.daemon.XInputHotkeyListener", Listener)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    fake_service = SimpleNamespace(config=Config(), begin=requests.append)
    listener = Daemon(service=fake_service)._create_hotkey_listener()
    listener.callback("start")
    listener.machine.locked = False
    listener.callback("start")
    listener.callback("stop")
    assert requests == [
        {"command": "start", "mode": "dictation", "source": "hotkey", "hands_free": True},
        {"command": "start", "mode": "dictation", "source": "hotkey", "hands_free": False},
        {"command": "stop", "mode": "dictation", "source": "hotkey"},
    ]


class StereoMeetingRecorder(FakeRecorder):
    """Writes a real stereo WAV: the microphone speaks, then the speakers answer."""

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        import numpy as np
        from test_live import tone, wav_header

        path.parent.mkdir(parents=True, exist_ok=True)
        quiet = tone(3, level=0.02)
        frames = np.concatenate(
            (
                np.stack((tone(3), quiet), axis=1),
                np.zeros((16000, 2), np.float32),
                np.stack((quiet, tone(3)), axis=1),
            )
        )
        path.write_bytes(wav_header(2) + (frames * 32767).astype("<i2").tobytes())
        self.path = path


class LiveTranscriber(FakeTranscriber):
    def __init__(self) -> None:
        self.whole_file_calls = 0

    def transcribe(self, _path: Path):
        self.whole_file_calls += 1
        return "whole file", {"model": "fake"}

    def transcribe_samples(self, mono):
        import numpy as np

        loud = np.flatnonzero(np.abs(mono) > 0.1)
        return [(loud[0] / 16000, loud[-1] / 16000, "hello")] if len(loud) else []


def _all_speech(mono, rate):  # the fake recordings are tones: the voice detector hears none
    return [(0.0, len(mono) / rate)]


@pytest.mark.parametrize("channels", ["mixed", "separate"])
def test_meeting_is_transcribed_live_and_labelled(tmp_path: Path, monkeypatch, channels) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.separate_channels = channels == "separate"
    instance.recorder = StereoMeetingRecorder()
    instance.transcriber = LiveTranscriber()
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.live.find_speech", _all_speech)
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance.handle({"command": "start", "mode": "meeting"})
    live = instance.active.live
    assert live.by_channel is (channels == "separate")  # each side by itself, or mixed
    live.cancel()  # drive it by hand instead of on its timer
    live.chunk_seconds = 4
    live.step()
    during = instance.handle({"command": "live_transcript"})
    assert during["active"] is True and during["mode"] == "meeting"
    assert [segment["speaker"] for segment in during["segments"]] == ["you"]
    assert during["text"].startswith("[00:00] You: hello")
    finished = instance.handle({"command": "stop"})
    assert instance.transcriber.whole_file_calls == 0  # stopping only finished the tail
    assert finished["text"] == "hello hello"
    note = Path(finished["note_path"]).read_text()
    assert "You: hello" in note and "Them: hello" in note
    assert instance.handle({"command": "live_transcript"})["active"] is False


def test_live_transcript_answers_while_idle(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    response = instance.handle({"command": "live_transcript", "since_seconds": 60})
    assert response == {
        "ok": True,
        "active": False,
        "detected": None,
        "mode": None,
        "started_at": None,
        "elapsed": 0.0,
        "segments": [],
        "pending_seconds": 0.0,
    }


def _live_meeting(
    tmp_path: Path, monkeypatch, *, apart: bool = False, live_speakers: bool = False
) -> TalkiesService:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.separate_channels = apart
    instance.config.behavior.live_speakers = live_speakers
    monkeypatch.setattr("talkies.live.find_speech", _all_speech)
    instance.recorder = StereoMeetingRecorder()
    instance.transcriber = LiveTranscriber()
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance.handle({"command": "start", "mode": "meeting"})
    live = instance.active.live
    live.cancel()
    live.chunk_seconds = 4
    live.step()
    return instance


def test_meeting_context_and_paste_while_recording(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    context = instance.handle({"command": "meeting_context"})
    assert context["ok"] and context["live"] and context["segments"] == 1
    assert "[00:00] You: hello" in context["text"]
    pasted = instance.handle({"command": "paste_context", "preset": "catch_up"})
    assert pasted["delivery"] == "paste"
    assert "Catch me up" in instance.injector.value
    assert states[-1]["message"] == "Meeting pasted"


def test_the_live_panel_copies_the_meeting_being_recorded(tmp_path: Path, monkeypatch) -> None:
    from talkies import daemon

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr(daemon, "IS_MACOS", False)
    instance = _live_meeting(tmp_path, monkeypatch)
    started = instance.active.started_at.isoformat()
    copied = instance.handle({"command": "copy_live", "started_at": started})
    assert copied["ok"] and copied["delivery"] == "clipboard"
    assert instance.injector.value.startswith("[00:00] You: hello")
    assert "Here is the transcript" not in instance.injector.value  # plain text, no prompt
    instance.injector.value = ""
    assert instance.handle({"command": "copy_live", "minutes": 5})["ok"]
    assert "You: hello" in instance.injector.value
    line = instance.live_transcript()["segments"][0]
    request = {"command": "copy_live", "start": line["start"], "end": line["end"]}
    assert instance.handle(request)["ok"]
    assert instance.injector.value == "You: hello"
    # A panel still showing another meeting copies nothing.
    instance.injector.value = ""
    refused = instance.handle({"command": "copy_live", "started_at": "2020-01-01T00:00:00+00:00"})
    assert refused["ok"] is False and instance.injector.value == ""


def test_a_private_meeting_is_copied_on_this_mac_alone(tmp_path: Path, monkeypatch) -> None:
    from talkies import daemon

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.active.private = True
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    local: list[str] = []
    monkeypatch.setattr(
        daemon.macos_pasteboard, "copy_this_mac_only", lambda text: local.append(text) or True
    )
    assert instance.handle({"command": "copy_live"})["ok"]
    assert local and "You: hello" in local[-1] and instance.injector.value == ""


def test_nothing_recording_nothing_copied(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    refused = instance.handle({"command": "copy_live"})
    assert refused == {"ok": False, "error": "Nothing is being recorded now"}


def test_context_after_the_meeting_comes_from_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.handle({"command": "stop"})
    context = instance.handle({"command": "meeting_context", "minutes": 10})
    assert context["ok"] and not context["live"]
    assert "a meeting I just had" in context["text"]
    assert "You: hello" in context["text"] and "Them: hello" in context["text"]


def test_no_meeting_means_no_context(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    response = instance.handle({"command": "paste_context"})
    assert response["ok"] is False and "No meeting" in response["error"]


def test_a_call_is_found_behind_the_dictations_since_and_an_old_one_is_said_to_be_old(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)

    def save(mode: str, text: str, ago: timedelta) -> None:
        instance.store.save(
            mode=mode,
            text=text,
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=datetime.now().astimezone() - ago,
        )

    save("meeting", "held in the morning", timedelta(hours=5))
    refused = instance.handle({"command": "meeting_context"})
    assert refused["error"].startswith("No meeting or voice note from the last 3 hours")
    save("meeting", "the call just now", timedelta(hours=1))
    for number in range(60):
        save("dictation", f"dictation {number}", timedelta(minutes=1))
    assert "the call just now" in instance.handle({"command": "meeting_context"})["text"]
    save("note", "a note since", timedelta(minutes=30))
    assert "a note since" in instance.handle({"command": "meeting_context"})["text"]


def test_ask_opens_the_assistant_with_the_context(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    monkeypatch.setattr(
        "talkies.daemon.assistant_target", lambda name, text: (f"{name}://open", False)
    )
    instance = _live_meeting(tmp_path, monkeypatch)
    response = instance.handle({"command": "ask", "assistant": "chatgpt"})
    assert response["ok"] and response["preset"] == "catch_up"
    assert opened == ["chatgpt://open"]
    assert "Catch me up" in instance.injector.value  # on the clipboard to paste
    assert states[-1]["message"] == "Copied for ChatGPT"


class Sense:
    def __init__(self) -> None:
        from talkies.meetings import MeetingSignal

        self.signal = MeetingSignal("Zoom", "us.zoom.xos", 10)
        self.on = True

    def __call__(self):
        return self.signal if self.on else None


def _detecting(tmp_path: Path, monkeypatch, mode: str):
    from talkies.meetings import MeetingWatcher

    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.meeting_detection = mode
    instance.config.behavior.live_transcription = False
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    sense = Sense()
    instance.meeting_watcher = MeetingWatcher(
        sense=sense, holds=lambda _call: False, clock=lambda: 0.0, start_after=0, end_after=0
    )
    return instance, sense


def test_a_detected_call_is_offered_for_recording(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance, _sense = _detecting(tmp_path, monkeypatch, "notify")
    event = instance.check_meetings()
    assert event and event.kind == "started"
    assert instance.active is None  # notify only offers
    assert states[-1]["action"] == "record_meeting" and states[-1]["message"] == "Zoom call"
    assert instance.status()["meeting_detected"] == "Zoom"
    instance.handle({"command": "record_meeting"})  # the pill's Record button
    assert instance.active and instance.active.mode == "meeting"
    assert instance.active.app_name == "Zoom"


def test_auto_mode_records_the_call_and_saves_when_it_ends(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    instance.check_meetings()
    assert instance.active and instance.active.mode == "meeting"
    sense.on = False
    instance.check_meetings()  # gone: noticed
    event = instance.check_meetings()
    assert event is None or event.kind == "ended"
    assert instance.active is None  # stopped, and then saved
    assert eventually(lambda: instance.store.search(mode="meeting"))


def test_detection_off_does_nothing(tmp_path: Path, monkeypatch) -> None:
    instance, _sense = _detecting(tmp_path, monkeypatch, "off")
    assert instance.check_meetings() is None and instance.active is None


def test_notes_typed_during_a_meeting_are_kept_and_shared(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    assert instance.handle({"command": "meeting_notes", "text": "- ask about pricing"})["ok"]
    assert instance.handle({"command": "live_transcript"})["notes"] == "- ask about pricing"
    context = instance.handle({"command": "meeting_context"})["text"]
    assert "<my_notes>\n- ask about pricing\n</my_notes>" in context
    finished = instance.handle({"command": "stop"})
    note = Path(finished["note_path"]).read_text()
    assert "## My notes\n\n- ask about pricing" in note
    assert finished["metadata"]["notes"] == "- ask about pricing"
    assert instance.handle({"command": "meeting_notes", "text": "late"})["ok"] is False


def test_a_window_left_on_an_earlier_meeting_cannot_change_this_one(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    started = instance.handle({"command": "live_transcript"})["started_at"]
    instance.handle({"command": "meeting_notes", "text": "this meeting's notes"})
    earlier = "2020-01-01T09:00:00+00:00"
    # A page still on the meeting before (private, say) types, and un-privates "its" meeting.
    stale = {"command": "meeting_notes", "text": "the earlier meeting's notes"}
    assert instance.handle({**stale, "started_at": earlier})["ok"] is False
    instance.handle({"command": "set_private", "private": True})
    flip = {"command": "set_private", "private": False, "started_at": earlier}
    assert instance.handle(flip)["ok"] is False
    live = instance.handle({"command": "live_transcript"})
    assert live["notes"] == "this meeting's notes" and live["private"] is True
    # The page that shows this meeting still can.
    typed = {"command": "meeting_notes", "text": "more", "started_at": started}
    assert instance.handle(typed)["ok"]
    assert instance.handle({"command": "live_transcript"})["notes"] == "more"


def test_write_up_hands_the_whole_meeting_to_an_assistant(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    monkeypatch.setattr(
        "talkies.daemon.assistant_target", lambda name, text: (f"{name}://open", False)
    )
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    response = instance.handle(
        {
            "command": "write_up",
            "assistant": "claude",
            "template": "standup",
            "transcript_id": finished["transcript_id"],
        }
    )
    assert response["ok"] and opened == ["claude://open"]
    assert "Write up this standup" in instance.injector.value
    assert "[00:00] You: hello" in instance.injector.value


def test_write_up_on_this_computer_saves_it_with_the_meeting(tmp_path: Path, monkeypatch) -> None:
    from talkies.writeup import LocalModel

    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert instance.handle({"command": "write_up"})["ok"] is False  # no local model running

    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)
    prompts: list[str] = []
    monkeypatch.setattr(
        "talkies.llm.local.chat",
        lambda model, system, text, **_k: prompts.append(text) or "- [ ] say hello",
    )
    response = instance.handle({"command": "write_up", "template": "general"})
    assert response["ok"] and response["transcript_id"] == finished["transcript_id"]
    for _ in range(100):
        if not instance.status()["writing_up"]:
            break
        time.sleep(0.02)
    item = instance.store.get(finished["transcript_id"])
    metadata = json.loads(item["metadata_json"])
    assert metadata["summary"] == "- [ ] say hello"
    assert metadata["summary_model"] == "Ollama · llama3.2"
    assert "## Summary\n\n- [ ] say hello" in Path(finished["note_path"]).read_text()
    assert "Write up notes for this meeting" in prompts[0]
    assert states[-1]["message"] == "Notes written"
    models = instance.handle({"command": "notes_model"})
    assert models["model"]["model"] == "llama3.2"
    assert {"id": "standup", "label": "Standup", "builtin": True}.items() <= next(
        t for t in models["templates"] if t["id"] == "standup"
    ).items()


def test_write_up_with_a_template_of_your_own(tmp_path: Path, monkeypatch) -> None:
    from talkies import templates
    from talkies.writeup import LocalModel

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    templates.save(name="Retro", instructions="Keep it short.", sections=["Went well"])
    assert any(t["id"] == "retro" for t in instance.handle({"command": "notes_model"})["templates"])
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)
    prompts: list[str] = []
    monkeypatch.setattr(
        "talkies.llm.local.chat", lambda model, system, text, **_k: prompts.append(text) or "ok"
    )
    unknown = instance.handle({"command": "write_up", "template": "nope"})
    assert unknown["ok"] is False and "Unknown template: nope" in unknown["error"]
    assert instance.handle({"command": "write_up", "template": "Retro"})["ok"]
    for _ in range(100):
        if not instance.status()["writing_up"]:
            break
        time.sleep(0.02)
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["summary_template"] == "retro"  # the id, which survives a rename
    assert "Keep it short." in prompts[0] and "**Went well**" in prompts[0]


def test_transcribing_again_keeps_the_notes_and_write_up(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.handle({"command": "meeting_notes", "text": "- pricing"})
    finished = instance.handle({"command": "stop"})
    instance.store.update_metadata(
        finished["transcript_id"], {"summary": "**Decisions**\n- ship", "summary_model": "m"}
    )
    retried = instance.handle(
        {"command": "retry_transcript", "transcript_id": finished["transcript_id"]}
    )
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["notes"] == "- pricing" and metadata["summary"].endswith("- ship")
    note = Path(retried["item"]["note_path"]).read_text()
    assert "## Summary" in note and "## My notes\n\n- pricing" in note


def test_failed_transcription_keeps_the_notes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "note"})
    instance.handle({"command": "meeting_notes", "text": "remember the dentist"})
    instance.transcriber = FailingTranscriber()
    assert instance.handle({"command": "stop"})["ok"] is False
    row = instance.store.search(limit=1)[0]
    assert json.loads(row["metadata_json"])["notes"] == "remember the dentist"


def test_notes_reach_a_meeting_that_is_being_saved(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "note"})
    typed = {}

    class SlowTranscriber(FakeTranscriber):
        def transcribe(self, path):
            # The window's last keystrokes arrive while the note is being transcribed.
            typed["response"] = instance.handle({"command": "meeting_notes", "text": "late"})
            return super().transcribe(path)

    instance.transcriber = SlowTranscriber()
    finished = instance.handle({"command": "stop"})
    assert typed["response"]["ok"] is True
    assert finished["metadata"]["notes"] == "late"
    assert instance.handle({"command": "meeting_notes", "text": "later"})["ok"] is False


def test_no_release_while_a_write_up_runs(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = 1
    instance._last_model_activity = 0.0
    assert instance.should_release_model(now=1000.0)
    instance._writing_up.add(7)
    assert not instance.should_release_model(now=1000.0)


def test_an_edited_meeting_is_handed_over_as_edited(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    instance.store.update_text(finished["transcript_id"], "redacted version")
    context = instance.handle({"command": "meeting_context", "minutes": None})["text"]
    assert "redacted version" in context and "hello" not in context


def test_a_recording_the_user_started_stops_when_its_call_ends(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    notes: list[tuple] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *a, **k: notes.append(a))
    instance, sense = _detecting(tmp_path, monkeypatch, "notify")
    instance.check_meetings()  # "Zoom call": offered
    instance.handle({"command": "record_meeting"})  # recorded from the menu, by the user
    sense.on = False
    instance.check_meetings()
    instance.check_meetings()
    assert instance.active is None  # stopped with the call, and then saved
    assert eventually(lambda: instance.idle) and instance.store.search(mode="meeting")
    assert not any("Something went wrong" in str(note) for note in notes)


def test_a_second_start_while_a_meeting_records_is_not_an_error(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    notes: list[tuple] = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *a, **k: notes.append(a))
    instance, _sense = _detecting(tmp_path, monkeypatch, "notify")
    instance.handle({"command": "record_meeting"})
    response = instance.handle({"command": "start", "mode": "dictation"})
    assert response == {"ok": False, "error": "Already recording a meeting"}
    assert not any("Something went wrong" in str(note) for note in notes)


def test_without_stop_with_call_a_recording_the_user_started_keeps_on(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    instance.config.behavior.stop_with_call = False
    instance.check_meetings()  # recorded by detection
    instance.handle({"command": "stop"})
    instance.handle({"command": "start", "mode": "meeting"})  # then by the user, same call
    sense.on = False
    instance.check_meetings()
    instance.check_meetings()
    assert instance.active and instance.active.mode == "meeting"


def test_auto_mode_records_once_talkies_is_free(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    instance.handle({"command": "start", "mode": "dictation"})
    instance.check_meetings()  # the call starts mid-dictation
    assert instance.active.mode == "dictation"
    instance.handle({"command": "stop"})
    instance.check_meetings()
    assert instance.active and instance.active.mode == "meeting"
    # Busy when the call ends: the recording ends with it, and is saved when it is its turn.
    with instance._operation_lock:
        sense.on = False
        instance.check_meetings()
        instance.check_meetings()
        assert instance.active is None and not instance.idle
    assert eventually(lambda: instance.idle)
    assert instance.store.recent(1)[0]["mode"] == "meeting"


def test_leaving_auto_drops_a_call_waiting_to_be_recorded(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, _sense = _detecting(tmp_path, monkeypatch, "auto")
    instance.handle({"command": "start", "mode": "dictation"})
    instance.check_meetings()  # the call starts mid-dictation: waiting to be recorded
    assert instance._auto_start_pending
    set_ = instance.handle({"command": "set_option", "key": "meeting_detection", "value": "notify"})
    assert set_["ok"] and not instance._auto_start_pending
    instance.handle({"command": "stop"})
    instance.check_meetings()
    assert instance.active is None  # notify asks first: no recording without the user


@pytest.mark.parametrize("mode", ["notify", "off"])
def test_a_recording_detection_started_still_stops_when_the_setting_changes(
    tmp_path: Path, monkeypatch, mode: str
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    instance.check_meetings()
    assert instance.active and instance.active.mode == "meeting"
    assert instance.handle({"command": "set_option", "key": "meeting_detection", "value": mode})[
        "ok"
    ]
    sense.on = False
    instance.check_meetings()
    instance.check_meetings()
    assert instance.active is None  # started without the user, so stopped without them too
    assert eventually(lambda: instance.store.search(mode="meeting"))


def test_a_private_meeting_is_never_handed_to_an_assistant(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    assert instance.handle({"command": "set_private", "private": True})["ok"]
    assert instance.handle({"command": "live_transcript"})["private"] is True
    for request in (
        {"command": "meeting_context"},
        {"command": "paste_context"},
        {"command": "ask", "assistant": "claude"},
    ):
        response = instance.handle(request)
        assert response["ok"] is False and "private" in response["error"], request
    finished = instance.handle({"command": "stop"})
    assert finished["metadata"]["private"] is True
    refused = instance.handle({"command": "write_up", "assistant": "chatgpt"})
    assert refused["ok"] is False and opened == []
    # Shared again, by the user's choice.
    instance.handle(
        {"command": "set_private", "private": False, "transcript_id": finished["transcript_id"]}
    )
    assert instance.handle({"command": "meeting_context"})["ok"] is True


def test_dictation_drops_fillers_but_keeps_what_whisper_heard(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: ("Um, so, uh, ship it.", {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "So ship it."
    row = instance.store.get(finished["transcript_id"])
    assert row["raw_text"] == "Um, so, uh, ship it."
    instance.config.behavior.remove_fillers = False
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Um, so, uh, ship it."


def test_dictation_takes_back_what_was_retracted(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = {"text": "Lunch at noon. Scratch that. Lunch at one."}
    instance.transcriber.transcribe = lambda _path: (said["text"], {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Lunch at one."
    said["text"] = "Lunch at noon. Never mind."
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert finished["status"] == "empty" and instance.injector.value == "Lunch at one."


def test_press_enter_at_the_end_pastes_then_presses_return(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = {"text": "Sounds good, see you at 3. Press enter."}
    instance.transcriber.transcribe = lambda _path: (said["text"], {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "Sounds good, see you at 3."
    assert instance.injector.value == "Sounds good, see you at 3."
    assert instance.injector.submitted == 1
    # Alone, it only presses Return.
    said["text"] = "Press enter."
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["status"] == "empty"
    assert instance.injector.returns == 1
    # Not in notes, and not when turned off.
    instance.config.behavior.press_enter_command = False
    said["text"] = "Done, press enter"
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Done, press enter"
    assert instance.injector.submitted == 1


def test_return_is_not_pressed_once_focus_moves(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.injector.focus_moved = True
    said = {"text": "See you at 3. Press enter."}
    instance.transcriber.transcribe = lambda _path: (said["text"], {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert instance.injector.value == "See you at 3." and instance.injector.submitted == 0
    item = instance.store.get(finished["transcript_id"])
    assert json.loads(item["metadata_json"])["submitted"] is False
    # Alone, Return goes only to the window dictated into.
    said["text"] = "Press enter."
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert instance.injector.return_target == "42" and instance.injector.returns == 0


def test_a_snippet_saying_press_enter_never_submits(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.snippets = {"login tip": "To finish, press enter"}
    instance.transcriber.transcribe = lambda _path: ("Login tip.", {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "To finish, press enter"
    assert instance.injector.value == "To finish, press enter"
    assert instance.injector.submitted == 0
    # Said after the trigger, the command still works, and the snippet still expands.
    instance.transcriber.transcribe = lambda _path: ("Login tip. Press enter.", {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "To finish, press enter"
    assert instance.injector.submitted == 1


def test_kept_dictation_audio_survives_cleanup_taking_every_word(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: ("Lunch at noon. Never mind.", {"model": "x"})
    instance.config.behavior.keep_dictation_audio = True
    instance.handle({"command": "start", "mode": "dictation"})
    path = instance.active.path
    finished = instance.handle({"command": "stop"})
    assert finished["status"] == "empty" and finished["text"] == ""
    item = instance.store.get(finished["transcript_id"])
    assert item["status"] == "cancelled" and item["audio_path"] and path.exists()
    assert item["raw_text"] == "Lunch at noon. Never mind."
    # Without retention it goes, as before.
    instance.config.behavior.keep_dictation_audio = False
    instance.handle({"command": "start", "mode": "dictation"})
    path = instance.active.path
    finished = instance.handle({"command": "stop"})
    assert finished["transcript_id"] is None and not path.exists()


def test_dictation_timing_is_kept_with_the_item(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    timing = instance.store.get(finished["transcript_id"])
    timing = json.loads(timing["metadata_json"])["timing"]
    assert set(timing) == {"audio", "transcribe", "paste", "total"}
    assert timing["total"] >= timing["transcribe"] >= 0


def test_snippets_expand_in_dictation_but_not_meetings(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    added = instance.handle(
        {
            "command": "set_snippet",
            "trigger": " My   Calendar link ",
            "expansion": "https://cal.example/me",
        }
    )
    assert added["ok"] is True and instance.config.snippets == {
        "My Calendar link": "https://cal.example/me"
    }
    said = {"text": "Grab a time: my calendar link."}
    instance.transcriber.transcribe = lambda _path: (said["text"], {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Grab a time: https://cal.example/me"
    assert instance.injector.value == "Grab a time: https://cal.example/me"
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.handle({"command": "stop"})["text"] == "Grab a time: my calendar link."
    # The same trigger in another case replaces it; removing takes it out of the saved file.
    instance.handle({"command": "set_snippet", "trigger": "my calendar link", "expansion": "X"})
    assert instance.config.snippets == {"my calendar link": "X"}
    instance.handle({"command": "remove_snippet", "trigger": "MY CALENDAR LINK"})
    assert instance.config.snippets == {}
    assert load_config(config_dir() / "config.toml").snippets == {}
    assert (
        instance.handle({"command": "set_snippet", "trigger": "x", "expansion": "y"})["ok"] is False
    )


def test_speakers_are_muted_for_dictation_but_not_meetings(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.config.behavior.other_sound == "leave"  # nothing unless chosen
    instance.config.behavior.other_sound = "mute"
    calls: list[str] = []
    instance.speakers.hush = calls.append
    instance.speakers.restore = lambda: calls.append("restore")
    instance.handle({"command": "start", "mode": "dictation"})
    assert calls == ["mute"]
    instance.handle({"command": "stop"})
    assert calls == ["mute", "restore"]
    instance.handle({"command": "start", "mode": "meeting"})
    instance.handle({"command": "stop"})
    assert calls == ["mute", "restore", "restore"]
    instance.config.behavior.other_sound = "leave"
    instance.handle({"command": "start", "mode": "note"})
    assert calls.count("mute") == 1


def test_cues_frame_the_mute_and_skip_meetings(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.other_sound = "mute"
    calls: list[str] = []
    instance.speakers.play = lambda cue: calls.append(cue)
    instance.speakers.hush = calls.append
    instance.speakers.restore = lambda: calls.append("restore")
    instance.config.behavior.sound_cues = True
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert calls == ["start", "mute", "restore", "stop"]
    calls.clear()
    instance.handle({"command": "start", "mode": "meeting"})
    instance.handle({"command": "stop"})
    assert calls == ["restore"]


def test_switches_apply_now_and_are_saved(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.media.player", lambda: ["pw-play"])
    instance = service(tmp_path, monkeypatch)
    instance.speakers.restore = lambda: None
    prepared: list[bool] = []
    instance.speakers.prepare = lambda: prepared.append(True)
    assert instance.handle({"command": "set_option", "key": "sound_cues", "value": True})["ok"]
    assert prepared == [True]
    assert instance.config.behavior.sound_cues is True
    assert load_config(config_dir() / "config.toml").behavior.sound_cues is True
    instance.handle({"command": "set_option", "key": "remove_fillers", "value": False})
    saved = load_config(config_dir() / "config.toml").behavior
    assert saved.remove_fillers is False and saved.sound_cues is True
    assert not instance.handle({"command": "set_option", "key": "hold_key", "value": True})["ok"]
    assert not instance.handle({"command": "set_option", "key": "paste", "value": "yes"})["ok"]


def test_other_sound_is_chosen_in_settings_and_put_back_when_it_changes(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    calls: list[str] = []
    instance.speakers.hush = calls.append
    instance.speakers.restore = lambda: calls.append("restore")
    for value in ("pause", "lower"):
        assert instance.handle({"command": "set_option", "key": "other_sound", "value": value})[
            "ok"
        ]
        assert load_config(config_dir() / "config.toml").behavior.other_sound == value
        instance.handle({"command": "start", "mode": "dictation"})
        instance.handle({"command": "cancel"})
    assert calls[:2] == ["restore", "pause"] and "lower" in calls and calls[-1] == "restore"
    wrong = instance.handle({"command": "set_option", "key": "other_sound", "value": "louder"})
    assert not wrong["ok"] and "leave, lower, mute, pause" in wrong["error"]


def _write_mono(path: Path, seconds: float, amplitude: int) -> None:
    import struct
    import wave

    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(struct.pack("<h", amplitude) * int(16000 * seconds))


def test_a_silent_microphone_is_flagged_and_clears(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    published: list[dict] = []
    notes: list[str] = []
    monkeypatch.setattr("talkies.daemon.publish", published.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: notes.append(title))
    instance.handle({"command": "start", "mode": "dictation"})
    active = instance.active
    begun = active.started_at.timestamp()
    _write_mono(active.path, 3.0, 0)
    instance.check_recording(now=begun + 1.0)  # too early to judge
    assert active.warning is None
    instance.check_recording(now=begun + 3.0)
    assert active.warning == "Microphone is silent"
    assert published[-1]["message"] == "Microphone is silent" and published[-1]["kind"] == "live"
    instance.check_recording(now=begun + 3.2)
    assert notes.count("The microphone is silent") == 1  # notified once
    _write_mono(active.path, 3.4, 900)  # someone speaks (a quiet room is still above zero)
    instance.check_recording(now=begun + 3.4)
    assert active.warning is None and published[-1]["message"] == "Listening"


def test_too_little_audio_written_counts_as_silent(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "note"})
    active = instance.active
    _write_mono(active.path, 0.5, 4000)  # loud, but only half a second after 10 s
    instance.check_recording(now=active.started_at.timestamp() + 10)
    assert active.warning == "Microphone is silent"


def test_a_dictation_stops_at_its_limit_after_a_countdown(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.max_dictation_minutes = 2
    instance.handle({"command": "start", "mode": "dictation"})
    active = instance.active
    begun = active.started_at.timestamp()
    _write_mono(active.path, 100, 900)
    instance.check_recording(now=begun + 60)
    assert active.warning is None
    instance.check_recording(now=begun + 100)
    assert active.warning == "Stopping in 20 s"
    instance.check_recording(now=begun + 120)
    assert instance.active is None
    assert eventually(lambda: instance.idle)
    assert instance.injector.value == "hello\nworld"  # transcribed and pasted, not lost
    # Notes have no limit, and 0 turns it off.
    instance.handle({"command": "start", "mode": "note"})
    _write_mono(instance.active.path, 2, 900)
    instance.check_recording(now=instance.active.started_at.timestamp() + 7200)
    assert instance.active is not None


def test_spoken_lists_are_pasted_as_lists_but_not_in_meetings(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = "Shopping. First, milk. Second, eggs."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "stop"})
    assert instance.injector.value == "Shopping:\n1. Milk\n2. Eggs"
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.handle({"command": "stop"})["text"] == said
    instance.handle({"command": "set_option", "key": "spoken_lists", "value": False})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said


def test_dictation_style_follows_the_app(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = "Sounds good. See you at 3."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    app = {"name": "Slack"}
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _window: app["name"])
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Sounds good. See you at 3"
    app["name"] = "Terminal"
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said
    assert instance.handle({"command": "set_style", "category": "code", "style": "lowercase"})["ok"]
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "sounds good. see you at 3"
    assert load_config(config_dir() / "config.toml").styles["code"] == "lowercase"
    assert not instance.handle({"command": "set_style", "category": "code", "style": "shouty"})[
        "ok"
    ]
    # Notes aren't typed into an app, so they keep what was said.
    instance.handle({"command": "start", "mode": "note"})
    assert instance.handle({"command": "stop"})["text"] == said


def test_an_app_can_have_a_style_of_its_own(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = "Sounds good. See you at 3."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    app = {"name": "Slack"}
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _window: app["name"])

    def dictated() -> str:
        instance.handle({"command": "start", "mode": "dictation"})
        return instance.handle({"command": "stop"})["text"]

    def give(name: str, style: str | None) -> dict:
        return instance.handle({"command": "set_app_style", "app": name, "style": style})

    kinds = dict(instance.config.styles)
    assert give("slack", "formal")["ok"]
    assert dictated() == said
    assert give("Slack", "lowercase")["styles"] == {**kinds, "Slack": "lowercase"}  # one, not two
    assert dictated() == "sounds good. see you at 3"
    # VS Code's window on Linux has the name of a kind: the kind keeps its style.
    assert give("code", "lowercase")["styles"] == {
        **kinds,
        "Slack": "lowercase",
        "Code": "lowercase",
    }
    app["name"] = "code"
    assert dictated() == "sounds good. see you at 3"
    app["name"] = "Terminal"
    assert dictated() == said
    assert load_config(config_dir() / "config.toml").styles == instance.config.styles
    assert give("code", None)["ok"] and give("SLACK", None)["ok"]
    app["name"] = "Slack"
    assert dictated() == "Sounds good. See you at 3"  # like other messages again
    assert load_config(config_dir() / "config.toml").styles == kinds
    for name, style in (("", "formal"), ("x" * 101, "formal"), ("Slack", "shouty")):
        assert not give(name, style)["ok"]


def test_vocabulary_spells_words_in_every_mode(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.initial_prompt = "Glossary: PostgreSQL, Priya."
    said = "Hi Kriya, the PostgresQL migration failed."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    for mode in ("dictation", "note", "meeting"):
        instance.handle({"command": "start", "mode": mode})
        assert instance.handle({"command": "stop"})["text"] == (
            "Hi Priya, the PostgreSQL migration failed."
        ), mode
    instance.handle({"command": "set_option", "key": "spell_vocabulary", "value": False})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said


def test_verbal_tics_go_from_dictations_not_meetings(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    said = "It was, you know, fine."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    expected = {"dictation": "It was fine.", "note": "It was fine.", "meeting": said}
    for mode, text in expected.items():
        instance.handle({"command": "start", "mode": mode})
        assert instance.handle({"command": "stop"})["text"] == text, mode
    instance.handle({"command": "set_option", "key": "remove_verbal_tics", "value": False})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said


def test_compare_with_another_model_then_use_it(tmp_path: Path, monkeypatch) -> None:
    from talkies import transcriber as transcriber_module

    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    transcript_id = finished["transcript_id"]

    made: list[str] = []

    class Other:
        closed = False

        def __init__(self, config, *, strict=False) -> None:
            assert strict  # a comparison is that model or an error
            made.append(config.model)
            self.calls = 0

        def transcribe(self, _path):
            self.calls += 1
            return "um, hello there world", {"model": "ignored"}

        def close(self) -> None:
            Other.closed = True

    monkeypatch.setattr("talkies.daemon.make_transcriber", Other)
    monkeypatch.setattr(transcriber_module, "installed_models", lambda: ["whisper:small.en"])
    assert instance.handle({"command": "models"})["installed"] == ["whisper:small.en"]

    compared = instance.handle(
        {
            "command": "compare_transcript",
            "transcript_id": transcript_id,
            "model": "whisper:small.en",
        }
    )
    assert compared["ok"] and compared["text"] == "Hello there world"  # cleaned as a dictation
    assert compared["loaded"] is True and made == ["whisper:small.en"]
    assert instance.store.get(transcript_id)["text"] == finished["text"]  # nothing saved yet

    # Using it saves what the comparison heard, without transcribing a second time.
    used = instance.handle(
        {"command": "retry_transcript", "transcript_id": transcript_id, "model": "whisper:small.en"}
    )
    assert used["text"] == "Hello there world"
    row = instance.store.get(transcript_id)
    assert row["text"] == "Hello there world"
    assert json.loads(row["metadata_json"])["model"] == "whisper:small.en"
    assert "_loaded_now" not in row["metadata_json"]
    assert instance._alternate[1].calls == 1

    # Idle for long enough, the second model is let go.
    instance.release_alternate_if_idle(now=time.monotonic() + 10)
    assert instance._alternate is not None
    instance.release_alternate_if_idle(now=time.monotonic() + 1000)
    assert instance._alternate is None and Other.closed

    refused = instance.handle(
        {"command": "compare_transcript", "transcript_id": transcript_id, "model": "large-v9"}
    )
    assert refused["ok"] is False and "not installed" in refused["error"]


def test_command_mode_rewrites_the_selection_with_a_local_model(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.writeup import LocalModel, command_prompt

    instance = service(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: "hey can u send the doc"
    instance.transcriber.transcribe = lambda _path: ("Um, make this more formal.", {})
    asked = []

    def fake_chat(local, system, prompt, **_kwargs):
        asked.append((local.model, system, prompt))
        return "```\nCould you please send the document?\n```"

    monkeypatch.setattr(
        "talkies.daemon.find_model",
        lambda *_a: LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3"),
    )
    monkeypatch.setattr("talkies.daemon.chat", fake_chat)
    instance.handle({"command": "start", "mode": "command"})
    recording = instance.active.path
    done = instance.handle({"command": "stop"})
    assert done["ok"] and done["instruction"] == "Make this more formal."
    assert done["text"] == "Could you please send the document?"  # the fence is dropped
    assert instance.injector.value == "Could you please send the document?"  # pasted over it
    assert asked[0][2] == command_prompt("Make this more formal.", "hey can u send the doc")
    assert not recording.exists()  # the spoken instruction is not kept
    row = instance.store.get(done["transcript_id"])
    assert row["mode"] == "command" and row["status"] == "pasted"
    metadata = json.loads(row["metadata_json"])
    assert metadata["instruction"] == "Make this more formal." and metadata["selection_chars"] == 22


def _command_model(monkeypatch, answer: str) -> list[str]:
    from talkies.writeup import LocalModel

    asked: list[str] = []
    monkeypatch.setattr(
        "talkies.daemon.find_model",
        lambda *_a: LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3"),
    )
    monkeypatch.setattr(
        "talkies.daemon.chat", lambda _local, _system, prompt, **_k: asked.append(prompt) or answer
    )
    return asked


def test_command_mode_refuses_a_selection_longer_than_the_model_is_given(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.daemon import COMMAND_SELECTION_CHARS

    instance = service(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: "a" * COMMAND_SELECTION_CHARS + "the tail"
    instance.transcriber.transcribe = lambda _path: ("Make this uppercase.", {})
    asked = _command_model(monkeypatch, "A" * COMMAND_SELECTION_CHARS)
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    # Cutting the selection would let the reply replace the tail the model never saw.
    assert done["ok"] is False and "Select less" in done["error"]
    assert asked == [] and instance.injector.value == ""
    assert instance.active is None

    # At the limit exactly, the whole selection goes to the model.
    instance.injector.copy_selection = lambda: "a" * COMMAND_SELECTION_CHARS
    instance.handle({"command": "start", "mode": "command"})
    assert instance.handle({"command": "stop"})["ok"]
    assert "a" * COMMAND_SELECTION_CHARS in asked[0]


def test_command_mode_does_not_paste_into_an_app_that_came_to_the_front(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.injector import FOCUS_CHANGED, FocusChanged

    instance = service(tmp_path, monkeypatch)
    instance.injector = RefusingInjector(FocusChanged(FOCUS_CHANGED))
    instance.injector.copy_selection = lambda: "hey can u send the doc"
    instance.transcriber.transcribe = lambda _path: ("Make this more formal.", {})
    _command_model(monkeypatch, "Could you send the document?")
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] is False and "clipboard" in done["error"]
    assert done["status"] == "saved" and done["text"] == "Could you send the document?"
    row = instance.store.get(done["transcript_id"])  # the result is kept in History
    assert row["text"] == "Could you send the document?" and row["status"] == "saved"

    # The real paste asks the injector to keep to the app the command started in.
    instance = service(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: "hey can u send the doc"
    instance.transcriber.transcribe = lambda _path: ("Make this more formal.", {})
    instance.handle({"command": "start", "mode": "command"})
    instance.handle({"command": "stop"})
    assert instance.injector.same_target is True and instance.injector.target == "42"


def test_command_mode_without_a_local_model_says_so(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.injector.copy_selection = lambda: None
    instance.transcriber.transcribe = lambda _path: ("Write a haiku about rain.", {})
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a: None)
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] is False and "local model" in done["error"]
    assert instance.injector.value == ""  # nothing typed
    assert instance.active is None


def _wait_for_voices(instance: TalkiesService, transcript_id: int) -> dict:
    for _ in range(200):
        metadata = json.loads(instance.store.get(transcript_id)["metadata_json"])
        if metadata.get("voices_status") in {"done", "failed"}:
            return metadata
        time.sleep(0.01)
    raise AssertionError("voices were not told apart")


def _per_channel(separate):
    """``diarize.run_channels`` from a fake of one channel's pass: each channel in turn."""

    def run_channels(path, channels=(1, 0), *, progress=None):
        found = {}
        for channel in channels:
            try:
                found[channel] = separate(path, channel=channel)
            except Exception as exc:  # noqa: BLE001 - as the real one hands them back
                found[channel] = exc
        return found

    return run_channels


def test_voices_on_the_call_are_told_apart_after_the_meeting(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.config.behavior.keep_meeting_audio = False
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    calls = []
    completed = []
    update_metadata = instance.store.update_metadata

    def observe_update(transcript_id, changes, **kwargs):
        # Readers can see "done" immediately, before any subsequent write.
        if changes.get("voices_status") == "done":
            completed.append(changes)
        return update_metadata(transcript_id, changes, **kwargs)

    monkeypatch.setattr(instance.store, "update_metadata", observe_update)

    def separate(path, *, channel):
        calls.append((Path(path).exists(), channel))
        return {"turns": [[4.0, 7.0, 3]], "voices": {"3": {"seconds": 3.0, "embedding": [1.0]}}}

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", _per_channel(separate))
    finished = instance.handle({"command": "stop"})
    metadata = _wait_for_voices(instance, finished["transcript_id"])
    assert calls == [(True, 1)]  # the call's channel, while the audio was still there
    assert metadata["voices"] == {"them-1": {"name": None, "seconds": 3.0}}
    assert [s.get("voice") for s in metadata["segments"]] == [None, "them-1"]
    assert metadata["timing"]["voices"] >= 0
    assert completed[0]["timing"] == metadata["timing"]
    for _ in range(100):  # the audio goes once the voices are done, as the user asked
        if not Path(instance.store.get(finished["transcript_id"])["audio_path"] or "").exists():
            break
        time.sleep(0.01)
    assert not list((tmp_path / "data" / "talkies" / "recordings").glob("*.wav"))
    assert "Them: hello" in Path(finished["note_path"]).read_text()


def test_telling_voices_apart_can_fail_without_losing_the_meeting(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)

    def broken(_path, *, channel):
        raise RuntimeError("Telling voices apart failed: exit 255")

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", _per_channel(broken))
    finished = instance.handle({"command": "stop"})
    metadata = _wait_for_voices(instance, finished["transcript_id"])
    assert metadata["voices_status"] == "failed" and "exit 255" in metadata["voices_error"]
    assert "Them: hello" in Path(finished["note_path"]).read_text()
    assert Path(finished["audio_path"]).exists()  # kept, as configured, to try again
    again = instance.handle({"command": "separate_voices"})  # the latest meeting, again
    assert again == {"ok": True, "transcript_id": finished["transcript_id"], "working": True}
    assert _wait_for_voices(instance, finished["transcript_id"])["voices_status"] == "failed"


def _meeting_with_voices(instance: TalkiesService) -> int:
    from datetime import datetime

    from talkies.store import write_note

    segments = [
        {"start": 0, "end": 2, "text": "Hello all.", "speaker": "you"},
        {"start": 2, "end": 4, "text": "Hi.", "speaker": "them", "voice": "them-1"},
        {"start": 4, "end": 6, "text": "Morning.", "speaker": "them", "voice": "them-2"},
        {"start": 6, "end": 8, "text": "Agenda?", "speaker": "them", "voice": "them-3"},
    ]
    voices = {
        "them-1": {"name": None, "seconds": 40.0, "embedding": [1.0, 0.0]},
        "them-2": {"name": None, "seconds": 20.0, "embedding": [0.0, 1.0]},
        "them-3": {"name": None, "seconds": 10.0, "embedding": [1.0, 0.0]},
    }
    note = write_note("meeting", "old", None, datetime.now())
    return instance.store.save(
        mode="meeting",
        text="Hello all. Hi. Morning. Agenda?",
        audio_path=None,
        note_path=note,
        metadata={"segments": segments, "voices": voices, "voices_status": "done"},
    )


def test_naming_voices_relabels_the_meeting_and_alike_names_merge(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _meeting_with_voices(instance)
    listed = instance.handle({"command": "voices"})  # the latest meeting
    assert [(v["voice"], v["label"], v["lines"]) for v in listed["voices"]] == [
        ("them-1", "Speaker 1", 1),
        ("them-2", "Speaker 2", 1),
        ("them-3", "Speaker 3", 1),
    ]
    named = instance.handle({"command": "name_voice", "voice": "them-1", "name": "  Priya  "})
    assert named["voices"][0]["label"] == "Priya" and named["merged_into"] is None
    merged = instance.handle(
        {"command": "name_voice", "transcript_id": meeting, "voice": "them-3", "name": "priya"}
    )
    assert merged["merged_into"] == "them-1"
    assert [(v["voice"], v["label"], v["lines"]) for v in merged["voices"]] == [
        ("them-1", "Priya", 2),
        ("them-2", "Speaker 2", 1),
    ]
    row = instance.store.get(meeting)
    metadata = json.loads(row["metadata_json"])
    assert metadata["voices"]["them-1"]["seconds"] == 50.0
    assert [s.get("voice") for s in metadata["segments"]] == [None, "them-1", "them-2", "them-1"]
    note = Path(row["note_path"]).read_text()
    assert "Priya: Hi." in note and "Speaker 2: Morning." in note and "Priya: Agenda?" in note
    cleared = instance.handle({"command": "name_voice", "voice": "them-1", "name": ""})
    assert cleared["voices"][0]["label"] == "Speaker 1"
    missing = instance.handle({"command": "name_voice", "voice": "them-9", "name": "X"})
    assert missing["ok"] is False and "them-9" in missing["error"]


def test_the_other_side_can_be_named_without_telling_voices_apart(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    none_yet = instance.handle({"command": "voices"})
    assert none_yet["ok"] is False and none_yet["error"].startswith("No meeting yet")
    instance.store.save(
        mode="note", text="a voice note", audio_path=None, note_path=None, metadata={}
    )
    meeting = instance.store.save(
        mode="meeting",
        text="Hi. Hello.",
        audio_path=None,
        note_path=None,
        metadata={
            "segments": [
                {"start": 0, "end": 2, "text": "Hi.", "speaker": "them"},
                {"start": 2, "end": 4, "text": "Hello.", "speaker": "you"},
            ]
        },
    )
    assert instance.handle({"command": "voices"})["voices"] == [
        {"voice": "them", "label": "Them", "name": None, "seconds": None, "lines": 1}
    ]
    named = instance.handle({"command": "name_voice", "voice": "them", "name": "Sam"})
    assert named["voices"][0]["label"] == "Sam"
    context = instance.handle({"command": "meeting_context", "transcript_id": meeting})
    assert "Sam: Hi." in context["text"] and "You: Hello." in context["text"]


def test_names_survive_telling_the_voices_apart_again(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    found = {"turns": [[4.0, 7.0, 1]], "voices": {"1": {"seconds": 3.0, "embedding": [0.6, 0.8]}}}
    monkeypatch.setattr(
        "talkies.daemon.diarize.run_channels", _per_channel(lambda _path, *, channel: found)
    )
    finished = instance.handle({"command": "stop"})
    _wait_for_voices(instance, finished["transcript_id"])
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    found["voices"]["1"]["embedding"] = [0.61, 0.79]  # a little different the second time
    instance.handle({"command": "separate_voices"})
    metadata = _wait_for_voices(instance, finished["transcript_id"])
    assert metadata["voices"]["them-1"]["name"] == "Priya"
    assert "Priya: hello" in Path(finished["note_path"]).read_text()


def test_people_named_once_are_recognised_by_voice_in_later_meetings(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True  # explicit opt-in
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    priya, raj = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]
    heard = {"turns": [[4.0, 7.0, 1]], "voices": {"1": {"seconds": 90.0, "embedding": priya}}}
    monkeypatch.setattr(
        "talkies.daemon.diarize.run_channels", _per_channel(lambda _path, *, channel: heard)
    )
    first = instance.handle({"command": "stop"})["transcript_id"]
    _wait_for_voices(instance, first)
    assert instance.handle({"command": "people"})["people"] == []  # nobody named yet
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    assert instance.handle({"command": "people"})["people"] == [
        {"name": "Priya", "meetings": 1, "seconds": 90.0}
    ]

    def later_meeting(voices: dict) -> dict:
        segments = [
            {"start": 0.0, "end": 2.0, "text": "hi", "speaker": "you"},
            {"start": 4.0, "end": 7.0, "text": "morning", "speaker": "them"},
            {"start": 10.0, "end": 12.0, "text": "agreed", "speaker": "them"},
        ]
        tid = instance.store.save(
            mode="meeting",
            text="hi morning agreed",
            audio_path=None,
            note_path=None,
            metadata={"segments": segments},
        )
        heard.update(turns=[[4.0, 7.0, 1], [10.0, 12.0, 2]], voices=voices)
        instance._separate_voices(tid, tmp_path / "unused.wav")
        return json.loads(instance.store.get(tid)["metadata_json"])

    # Clearly Priya, and someone new: Priya is named by voice; the stranger stays a number.
    second = later_meeting(
        {
            "1": {"seconds": 120.0, "embedding": [0.96, 0.28, 0.0]},
            "2": {"seconds": 80.0, "embedding": raj},
        }
    )
    assert second["voices"]["them-1"]["name"] == "Priya"
    assert second["voices"]["them-1"]["named_by"] == "voice"
    assert second["voices"]["them-2"]["name"] is None
    assert instance.handle({"command": "people"})["people"][0]["meetings"] == 2  # learned more

    # Only somewhat like Priya (about 0.6): offered, not given. Too short to tell: left alone.
    third = later_meeting(
        {
            "1": {"seconds": 70.0, "embedding": [0.6, 0.0, 0.8]},
            "2": {"seconds": 20.0, "embedding": priya},
        }
    )
    assert third["voices"]["them-1"]["name"] is None
    suggestion = third["voices"]["them-1"]["suggestion"]
    assert suggestion["name"] == "Priya" and 0.55 <= suggestion["match"] < 0.7
    assert (
        "suggestion" not in third["voices"]["them-2"] and third["voices"]["them-2"]["name"] is None
    )
    listing = instance.handle({"command": "voices"})["voices"]
    assert listing[0]["suggestion"]["name"] == "Priya"

    # A wrong name corrected by the user leaves Priya's voice; forgetting her stops it all.
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Ana"})
    names = {p["name"] for p in instance.handle({"command": "people"})["people"]}
    assert names == {"Priya", "Ana"}
    forgot = instance.handle({"command": "forget_person", "name": "priya"})
    assert forgot["ok"] and forgot["forgotten"] == 2
    assert [p["name"] for p in forgot["people"]] == ["Ana"]
    assert instance.handle({"command": "forget_person", "name": "Priya"})["ok"] is False
    fourth = later_meeting({"1": {"seconds": 120.0, "embedding": priya}})
    assert fourth["voices"]["them-1"]["name"] is None

    # Switched off: nothing is recognised and nothing learned.
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    instance.config.behavior.remember_voices = False
    fifth = later_meeting({"1": {"seconds": 120.0, "embedding": priya}})
    assert fifth["voices"]["them-1"]["name"] is None


def test_someone_in_the_room_is_told_apart_once_the_users_voice_is_known(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True  # explicit opt-in
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    channels = []
    call = {
        "turns": [[4.0, 7.0, 1]],
        "voices": {"1": {"seconds": 3.0, "embedding": [0.0, 0.0, 1.0]}},
    }
    mic = {
        "turns": [[0.0, 2.0, 1], [10.0, 40.0, 2]],
        "voices": {
            "1": {"seconds": 2.0, "embedding": [1.0, 0.0, 0.0]},  # the user
            "2": {"seconds": 30.0, "embedding": [0.0, 1.0, 0.0]},  # someone else at the desk
        },
    }

    def separate(_path, *, channel):
        channels.append(channel)
        return mic if channel == 0 else call

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", _per_channel(separate))
    finished = instance.handle({"command": "stop"})
    _wait_for_voices(instance, finished["transcript_id"])
    assert channels == [1]  # no dictation yet: the user's voice is unknown, the mic left alone

    # A kept dictation: the user's voice is learned from it, once.
    audio = tmp_path / "dictation.wav"
    audio.write_bytes(b"RIFF")
    instance.store.save(
        mode="dictation", text="a note", audio_path=audio, note_path=None, metadata={}
    )
    learned = []

    def enroll(paths):
        learned.append(paths)
        return {"seconds": 12.0, "embedding": [0.98, 0.2, 0.0]}

    monkeypatch.setattr("talkies.daemon.diarize.run_enroll", enroll)
    tid = finished["transcript_id"]
    metadata = json.loads(instance.store.get(tid)["metadata_json"])
    segments = metadata["segments"] + [
        {"start": 12.0, "end": 38.0, "text": "from across the desk", "speaker": "you"}
    ]
    instance.store.update_metadata(tid, {"segments": segments})
    channels.clear()
    instance._separate_voices(tid, tmp_path / "unused.wav")
    instance._separate_voices(tid, tmp_path / "unused.wav")
    # Both channels each time, the call first.
    assert channels == [1, 0, 1, 0] and learned == [[audio]]  # learned once only
    metadata = json.loads(instance.store.get(tid)["metadata_json"])
    assert [s.get("voice") for s in metadata["segments"] if s["speaker"] == "you"] == [
        None,
        "room-1",
    ]
    assert set(metadata["voices"]) == {"them-1", "room-1"}
    listing = {v["voice"]: v["label"] for v in instance.handle({"command": "voices"})["voices"]}
    assert listing == {"them-1": "Them", "room-1": "In the room"}
    instance.handle({"command": "name_voice", "voice": "room-1", "name": "Sam"})
    assert "Sam: from across the desk" in Path(finished["note_path"]).read_text()
    # Sam is remembered; the user's own voice isn't listed among the people.
    assert instance.handle({"command": "people"})["people"] == [
        {"name": "Sam", "meetings": 1, "seconds": 30.0}
    ]


def test_no_idle_release_while_voices_are_told_apart_and_stale_runs_recover(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = 1
    instance._last_model_activity = 0.0
    release = threading.Event()
    monkeypatch.setattr(instance, "_separate_voices", lambda _tid, _path: release.wait(5))
    assert instance.should_release_model(now=10_000.0)
    instance._separate_voices_later(1, tmp_path / "a.wav", delete_audio=False)
    assert not instance.should_release_model(now=10_000.0)  # "Tell Apart Again" is running
    assert instance.status()["separating"] == [1]  # so an update doesn't quit Talkies now
    release.set()
    for _ in range(100):
        if instance.should_release_model(now=10_000.0):
            break
        time.sleep(0.01)
    assert instance.should_release_model(now=10_000.0)

    # A run cut short by a quit: failed, so it can be told apart again. Audio the meeting kept
    # stays, even with meeting audio no longer kept; audio kept only for the voices goes.
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"RIFF")
    stale = instance.store.save(
        mode="meeting",
        text="hi",
        audio_path=audio,
        note_path=None,
        metadata={"voices_status": "working"},
    )
    temporary = tmp_path / "temporary.wav"
    temporary.write_bytes(b"RIFF")
    unkept = instance.store.save(
        mode="meeting",
        text="hi",
        audio_path=None,
        note_path=None,
        metadata={"voices_status": "working", "voices_audio": str(temporary)},
    )
    instance.config.behavior.keep_meeting_audio = False
    assert instance.recover_interrupted_voices() == 2
    for meeting in (stale, unkept):
        metadata = json.loads(instance.store.get(meeting)["metadata_json"])
        assert metadata["voices_status"] == "failed" and "quit" in metadata["voices_error"]
        assert "voices_audio" not in metadata
    assert audio.exists() and not temporary.exists()
    assert instance.recover_interrupted_voices() == 0


def test_the_call_and_the_room_are_told_apart_in_one_process(tmp_path, monkeypatch) -> None:
    """With the user's voice known, both channels go to one process, the call first, and its
    progress is kept with the meeting as it goes."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    monkeypatch.setattr(instance, "_your_voice", lambda: [1.0, 0.0, 0.0])
    found = {"turns": [[0.0, 2.0, 1]], "voices": {"1": {"seconds": 2.0, "embedding": None}}}
    tid = instance.store.save(
        mode="meeting", text="hello", audio_path=None, note_path=None, metadata={}
    )
    calls, seen, shown = [], [], []

    def run_channels(_path, channels, *, progress=None):
        calls.append(channels)
        for channel in channels:
            for done in (0.5, 1.0):
                progress(channel, done)
                seen.append(
                    json.loads(instance.store.get(tid)["metadata_json"]).get("voices_progress")
                )
        working = instance.handle({"command": "voices", "transcript_id": tid})
        shown.append((working["status"], working.get("progress")))
        return {channel: found for channel in channels}

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", run_channels)
    assert instance._separate_voices(tid, tmp_path / "unused.wav")["ok"]
    assert calls == [(1, 0)]
    assert seen == [0.25, 0.5, 0.75, 0.99]
    assert shown == [("working", 0.99)]  # what `talkies speakers` and the window read
    assert "progress" not in instance.handle({"command": "voices", "transcript_id": tid})
    assert "voices_progress" not in json.loads(instance.store.get(tid)["metadata_json"])


def test_dictation_spells_names_shown_in_the_window(tmp_path: Path, monkeypatch) -> None:
    from concurrent.futures import Future

    instance = service(tmp_path, monkeypatch)
    shown: Future[list[str]] = Future()
    shown.set_result(["Thanks Priya, see GitHub."])
    seen = []
    monkeypatch.setattr(
        "talkies.daemon.context.capture", lambda pid, ocr=False: seen.append(pid) or shown
    )
    said = "Ask Kriya about it."
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == "Ask Priya about it."
    instance.handle({"command": "start", "mode": "note"})  # notes aren't typed into a window
    assert instance.handle({"command": "stop"})["text"] == said and len(seen) == 1
    instance.handle({"command": "set_option", "key": "context_awareness", "value": False})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said and len(seen) == 1
    slow: Future[list[str]] = Future()  # not read in time: no context, no waiting
    monkeypatch.setattr("talkies.daemon.context.capture", lambda pid, ocr=False: slow)
    instance.handle({"command": "set_option", "key": "context_awareness", "value": True})
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["text"] == said


def test_context_on_linux_comes_from_at_spi_and_none_without_it(monkeypatch) -> None:
    from talkies import context, linux_context

    monkeypatch.setattr(context, "IS_MACOS", False)
    monkeypatch.setattr(linux_context, "helper_python", lambda env=None: None)
    assert context.read("123") == [] and context.capture(None).result(timeout=5) == []
    monkeypatch.setattr(linux_context, "read", lambda window: ["Thanks Priya"])
    # No window id is needed (Wayland has none for Talkies): the active window is read.
    assert context.capture(None).result(timeout=5) == ["Thanks Priya"]


def test_a_mac_app_with_no_accessibility_text_is_read_from_the_screen_when_allowed(
    monkeypatch,
) -> None:
    from talkies import context
    from talkies import ocr as screen

    monkeypatch.setattr(context, "IS_MACOS", True)
    asked: list[tuple] = []
    monkeypatch.setattr(
        screen, "read", lambda pid, window: asked.append((pid, window)) or ["Priya Raman", "OK"]
    )
    monkeypatch.setattr(context, "front_window", lambda pid: 77)
    sparse = (["Team chat"], "Team chat", True)
    monkeypatch.setattr(context, "_read_ax", lambda pid, deadline: sparse)
    assert context.read("7") == ["Team chat"] and asked == []  # off: Accessibility alone
    assert context.read("7", ocr=True) == ["Team chat", "Priya Raman", "OK"]
    assert asked == [("7", 77)]  # the window in front when the dictation began, no other
    full = ["Thanks Priya, the Zephyrine build is green and ready to ship today.", "Team chat"]
    monkeypatch.setattr(context, "_read_ax", lambda pid, deadline: (full, "Team chat", True))
    assert context.read("7", ocr=True) == full and len(asked) == 1  # enough text: no OCR
    # A password field focused: its window's pixels are never read, however little text.
    monkeypatch.setattr(context, "_read_ax", lambda pid, deadline: ([], "Sign in", False))
    assert context.read("7", ocr=True) == [] and len(asked) == 1
    # Another app's window in front (or none of this app's): nothing is read either.
    monkeypatch.setattr(context, "_read_ax", lambda pid, deadline: sparse)
    monkeypatch.setattr(context, "front_window", lambda pid: None)
    assert context.read("7", ocr=True) == ["Team chat"] and len(asked) == 1


def test_an_accessibility_offset_counts_an_emoji_as_two() -> None:
    from talkies import context, field_watch

    value = "🎉" * 10 + " github and github"
    after_first = len(("🎉" * 10 + " github").encode("utf-16-le")) // 2
    cursor = context.python_offset(value, after_first)
    assert value[:cursor].endswith(" github") and cursor == 17
    assert field_watch.locate(value, "github", cursor).start == 11  # the first, where the cursor is


def test_a_meeting_warns_once_when_the_call_side_is_lost(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    published: list[dict] = []
    notes: list[str] = []
    monkeypatch.setattr("talkies.daemon.publish", published.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: notes.append(title))
    problem: list[str | None] = [None]
    instance.recorder.speaker_problem = lambda: problem[0]
    instance.handle({"command": "start", "mode": "meeting"})
    active = instance.active
    begun = active.started_at.timestamp()
    instance.check_recording(now=begun + 1.0)
    assert active.warning is None
    problem[0] = "The capture of the other side of the call stopped."
    instance.check_recording(now=begun + 2.0)
    instance.check_recording(now=begun + 3.0)
    assert active.warning == "Not hearing the call"
    assert published[-1]["message"] == "Not hearing the call"
    assert notes.count("Talkies isn’t hearing the call") == 1


def test_a_forgotten_voice_is_not_learned_back_when_another_is_renamed(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True  # explicit opt-in
    meeting = _meeting_with_voices(instance)
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    instance.handle({"command": "name_voice", "voice": "them-2", "name": "Sam"})
    people = instance.handle({"command": "people"})["people"]
    assert [p["name"] for p in people] == ["Priya"]  # Sam: 20 s is too little to learn from
    assert instance.handle({"command": "forget_person", "name": "Priya"})["ok"]
    instance.handle(
        {"command": "name_voice", "transcript_id": meeting, "voice": "them-2", "name": "Sam K"}
    )
    assert instance.handle({"command": "people"})["people"] == []  # Priya stays forgotten
    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["voices"]["them-1"]["name"] == "Priya"  # the meeting keeps her name
    # Named again by the user: learned again.
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    assert [p["name"] for p in instance.handle({"command": "people"})["people"]] == ["Priya"]


def _meeting_with_a_named_room_voice(instance: TalkiesService, audio: Path) -> int:
    from datetime import datetime

    from talkies.live import format_segments
    from talkies.store import write_note

    segments = [
        {"start": 0, "end": 2, "text": "Hello all.", "speaker": "you"},
        {"start": 2, "end": 40, "text": "From the desk.", "speaker": "you", "voice": "room-1"},
        {"start": 40, "end": 42, "text": "Hi.", "speaker": "them", "voice": "them-1"},
    ]
    voices = {
        "them-1": {"name": None, "seconds": 2.0, "embedding": [0.0, 0.0, 1.0]},
        "room-1": {"name": "Sam", "seconds": 38.0, "embedding": [0.0, 1.0, 0.0]},
    }
    audio.write_bytes(b"RIFF")
    note = write_note("meeting", format_segments(segments, voices), audio, datetime.now())
    return instance.store.save(
        mode="meeting",
        text="Hello all. From the desk. Hi.",
        audio_path=audio,
        note_path=note,
        metadata={"segments": segments, "voices": voices, "voices_status": "done"},
    )


def test_a_failed_microphone_pass_keeps_the_room_names(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    monkeypatch.setattr(instance, "_your_voice", lambda: [1.0, 0.0, 0.0])
    call = {"turns": [[40.0, 42.0, 1]], "voices": {"1": {"seconds": 2.0, "embedding": None}}}

    def separate(_path, *, channel):
        if channel == 0:
            raise RuntimeError("out of memory")
        return call

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", _per_channel(separate))
    tid = _meeting_with_a_named_room_voice(instance, tmp_path / "meeting.wav")
    assert instance._separate_voices(tid, tmp_path / "meeting.wav")["ok"]
    row = instance.store.get(tid)
    metadata = json.loads(row["metadata_json"])
    assert metadata["voices"]["room-1"]["name"] == "Sam"
    assert [s.get("voice") for s in metadata["segments"]] == [None, "room-1", "them-1"]
    assert "Sam: From the desk." in Path(row["note_path"]).read_text()


def test_telling_apart_again_needs_timed_lines(tmp_path, monkeypatch) -> None:
    from datetime import datetime

    from talkies.store import write_note

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"RIFF")
    note = write_note("meeting", "hello there", audio, datetime.now())
    instance.store.save(
        mode="meeting",
        text="hello there",
        audio_path=audio,
        note_path=note,
        metadata={},  # transcribed as a whole: live transcription was off
    )
    again = instance.handle({"command": "separate_voices"})
    assert again["ok"] is False and "timed lines" in again["error"]
    assert note.read_text().endswith("## Transcript\n\nhello there\n")


def test_a_meeting_with_nobody_on_the_call_is_told_apart_in_the_room(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True  # explicit opt-in
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    room_only = [
        {"start": 0, "end": 2, "text": "Hi.", "speaker": "you"},
        {"start": 2, "end": 40, "text": "Hello.", "speaker": "you"},
    ]
    assert not instance._can_separate_voices(room_only)  # the user's voice is unknown
    audio = tmp_path / "dictation.wav"
    audio.write_bytes(b"RIFF")
    instance.store.save(
        mode="dictation", text="a note", audio_path=audio, note_path=None, metadata={}
    )
    assert instance._can_separate_voices(room_only)
    instance.config.behavior.separate_speakers = False
    assert not instance._can_separate_voices(room_only)


def test_command_mode_speech_is_never_shared_as_a_meeting(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.recorder = StereoMeetingRecorder()
    instance.transcriber = LiveTranscriber()
    instance.injector.copy_selection = lambda: "draft text"
    instance.handle({"command": "start", "mode": "command"})
    live = instance.active.live
    assert not live.by_channel  # only a meeting has its sides transcribed apart
    live.cancel()
    live.chunk_seconds = 4
    live.step()
    assert live.segments()  # the instruction was heard, live
    during = instance.handle({"command": "live_transcript"})
    assert during["active"] is False and during["segments"] == []
    context = instance.handle({"command": "meeting_context"})
    assert context["ok"] is False and "No meeting" in context["error"]
    instance.handle({"command": "cancel"})


def _saved(instance: TalkiesService, mode: str, text: str, **metadata) -> int:
    return instance.store.save(
        mode=mode,
        text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        raw_text=text,
    )


def test_context_without_live_transcription_is_the_meeting_being_recorded(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.live_transcription = False
    _saved(instance, "meeting", "the previous client's numbers")
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.active.live is None
    instance.handle({"command": "meeting_notes", "text": "- agenda"})
    context = instance.handle({"command": "meeting_context"})
    assert context["ok"] and context["live"] and context["segments"] == 0
    assert "previous client" not in context["text"] and "- agenda" in context["text"]
    instance.handle({"command": "set_private", "private": True})
    for request in ({"command": "meeting_context"}, {"command": "copy_context"}):
        refused = instance.handle(request)
        assert refused["ok"] is False and "private" in refused["error"], request
    assert "previous client" not in instance.injector.value


def test_ask_and_copy_hand_over_the_meeting_the_window_shows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    opened: list[str] = []
    monkeypatch.setattr("talkies.daemon.open_target", opened.append)
    monkeypatch.setattr(
        "talkies.daemon.assistant_target", lambda name, text: (f"{name}://open", False)
    )
    instance = service(tmp_path, monkeypatch)
    meeting = _saved(instance, "meeting", "the meeting about pricing")
    _saved(instance, "note", "a newer voice note about the dentist")
    copied = instance.handle({"command": "copy_context", "transcript_id": meeting})
    assert copied["ok"] and "pricing" in instance.injector.value
    assert "dentist" not in instance.injector.value
    instance.injector.value = ""
    asked = instance.handle({"command": "ask", "assistant": "claude", "transcript_id": meeting})
    assert asked["ok"] and opened == ["claude://open"]
    assert "pricing" in instance.injector.value and "dentist" not in instance.injector.value


def test_the_last_minutes_of_an_untimed_transcript_are_refused(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    instance.store.update_text(finished["transcript_id"], "opening chat, then the decision")
    refused = instance.handle({"command": "meeting_context", "minutes": 5})
    assert refused["ok"] is False and "last 5 minutes" in refused["error"]
    whole = instance.handle({"command": "meeting_context"})
    assert whole["ok"] and "opening chat" in whole["text"] and "last" not in whole["text"]


def test_long_meeting_notes_are_refused_not_cut(tmp_path: Path, monkeypatch) -> None:
    from talkies.daemon import MEETING_NOTES_CHARS

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "note"})
    long_notes = "agenda line\n" * 3000 + "the final decision"
    assert len(long_notes) > 20_000
    assert instance.handle({"command": "meeting_notes", "text": long_notes})["ok"] is True
    too_long = "x" * (MEETING_NOTES_CHARS + 1)
    refused = instance.handle({"command": "meeting_notes", "text": too_long})
    assert refused["ok"] is False and "not saved" in refused["error"]
    finished = instance.handle({"command": "stop"})
    assert finished["metadata"]["notes"].endswith("the final decision")


def test_live_transcript_leaves_out_word_times(tmp_path: Path, monkeypatch) -> None:
    from talkies.live import Segment

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    timed = [Segment(0.0, 1.0, "hello there", "you", None, (0.0, 0.5))]
    instance.active.live.segments = lambda _since=None: timed
    response = instance.handle({"command": "live_transcript"})
    assert response["segments"] == [
        {"start": 0.0, "end": 1.0, "text": "hello there", "speaker": "you", "voice": None}
    ]


def test_a_voice_note_hands_over_only_what_the_speaker_kept(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    said = "The PIN is 1234. Scratch that. Call me."
    timed = [
        {"start": 0.0, "end": 2.0, "text": "The PIN is 1234."},
        {"start": 2.0, "end": 4.0, "text": "Scratch that. Call me."},
    ]
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake", "segments": timed})
    instance.handle({"command": "start", "mode": "note"})
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "Call me."
    assert "segments" not in finished["metadata"]
    note = Path(finished["note_path"]).read_text()
    assert "Call me." in note and "1234" not in note
    context = instance.handle({"command": "meeting_context"})
    assert context["ok"] and "Call me." in context["text"] and "1234" not in context["text"]
    # A note saved before this was fixed still has its timed lines: they are not handed over.
    older = instance.store.save(
        mode="note",
        text="Call me.",
        audio_path=None,
        note_path=None,
        metadata={"segments": timed},
        raw_text=said,
    )
    context = instance.handle({"command": "meeting_context", "transcript_id": older})
    assert "1234" not in context["text"]


def test_command_mode_refuses_an_ollama_cloud_model(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.notes_model = "gpt-oss:120b-cloud"
    instance.injector.copy_selection = lambda: "private text"
    instance.transcriber.transcribe = lambda _path: ("Make this shorter.", {})
    sent = []
    monkeypatch.setattr("talkies.daemon.chat", lambda *args, **kwargs: sent.append(args))
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] is False and "cloud" in done["error"]
    assert sent == [] and instance.injector.value == ""
    _saved(instance, "meeting", "a private client call")
    refused = instance.handle({"command": "write_up"})  # "on this computer"
    assert refused["ok"] is False and "cloud" in refused["error"]


def test_failed_transcription_keeps_a_meeting_private(tmp_path: Path, monkeypatch) -> None:
    from talkies.store import is_private

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    # A meeting keeps the transcriber it started with: this one fails at the stop.
    instance.transcriber = FailingTranscriber()
    instance.handle({"command": "start", "mode": "meeting"})
    instance.handle({"command": "set_private", "private": True})
    instance.handle({"command": "meeting_notes", "text": "the offer"})
    assert instance.handle({"command": "stop"})["ok"] is False
    row = instance.store.search(limit=1)[0]
    assert is_private(row) and json.loads(row["metadata_json"])["notes"] == "the offer"
    assert not list((tmp_path / "data" / "talkies" / "recordings").glob("*.json"))


def test_a_meeting_cut_off_by_a_quit_comes_back_private_with_its_notes(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.store import is_private

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "meeting"})
    instance.handle({"command": "set_private", "private": True})
    instance.handle({"command": "meeting_notes", "text": "- salary"})
    instance.recorder.stop()  # Talkies quits: the WAV is closed, nothing is saved
    instance.active = None

    again = service(tmp_path, monkeypatch)
    [row] = again.store.search(status="failed")
    assert row["mode"] == "meeting" and is_private(row)
    assert json.loads(row["metadata_json"])["notes"] == "- salary"


def test_a_retry_keeps_private_switched_on_while_it_ran(tmp_path: Path, monkeypatch) -> None:
    from talkies.store import is_private

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.keep_meeting_audio = True
    instance.handle({"command": "start", "mode": "meeting"})
    meeting = instance.handle({"command": "stop"})["transcript_id"]

    class SlowTranscriber(FakeTranscriber):
        def transcribe(self, path):
            instance.handle({"command": "set_private", "transcript_id": meeting})
            return super().transcribe(path)

    instance.transcriber = SlowTranscriber()
    assert instance.handle({"command": "retry_transcript", "transcript_id": meeting})["ok"]
    assert is_private(instance.store.get(meeting))


class TurnsTranscriber(FakeTranscriber):
    """Says "hello" for each stretch of sound, wherever it is (a whole file or a chunk)."""

    def transcribe_samples(self, mono):
        import numpy as np

        loud = np.abs(mono) > 0.1
        out, start = [], None
        for index in range(0, len(mono), 1600):  # tenths of a second
            heard = bool(loud[index : index + 1600].any())
            if heard and start is None:
                start = index / 16000
            elif not heard and start is not None:
                out.append((start, index / 16000, "hello"))
                start = None
        if start is not None:
            out.append((start, len(mono) / 16000, "hello"))
        return out


def test_transcribing_a_meeting_again_keeps_the_names_of_its_voices(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.transcriber = TurnsTranscriber()
    finished = instance.handle({"command": "stop"})
    meeting = finished["transcript_id"]
    instance.handle({"command": "name_voice", "voice": "them", "name": "Sam"})
    instance.handle({"command": "set_private", "transcript_id": meeting})

    retried = instance.handle({"command": "retry_transcript", "transcript_id": meeting})

    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["voices"]["them-1"]["name"] == "Sam" and metadata["private"] is True
    assert [(s["speaker"], s.get("voice")) for s in metadata["segments"]] == [
        ("you", None),
        ("them", "them-1"),
    ]
    assert "Sam: hello" in Path(retried["item"]["note_path"]).read_text()


def test_meetings_are_mixed_unless_the_channels_are_set_apart(tmp_path, monkeypatch) -> None:
    from talkies.config import BehaviorConfig

    assert BehaviorConfig().separate_channels is False
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    assert instance.active.live.by_channel is False
    instance.handle({"command": "cancel"})
    instance.config.behavior.separate_channels = True
    instance.handle({"command": "start", "mode": "meeting"})
    assert instance.active.live.by_channel is True
    instance.handle({"command": "cancel"})


@pytest.mark.parametrize("channels", ["mixed", "separate"])
def test_transcribe_again_mixes_the_channels_unless_set_apart(
    tmp_path, monkeypatch, channels
) -> None:
    from talkies.live import LiveTranscript

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    made: list[bool] = []

    class Watched(LiveTranscript):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            made.append(self.by_channel)

    monkeypatch.setattr("talkies.daemon.LiveTranscript", Watched)
    instance.config.behavior.separate_channels = channels == "separate"
    instance.handle({"command": "retry_transcript", "transcript_id": finished["transcript_id"]})
    assert made == [channels == "separate"]


def test_a_plain_retry_still_keeps_the_names_given(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    meeting = finished["transcript_id"]
    instance.handle({"command": "name_voice", "voice": "them", "name": "Sam"})
    instance.transcriber = FakeTranscriber()  # can't label lines: the text comes back whole
    instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["voices"]["them-1"]["name"] == "Sam"


def test_a_quit_while_voices_are_told_apart_recovers_no_second_copy(tmp_path, monkeypatch) -> None:
    from talkies.store import is_private

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.config.behavior.keep_meeting_audio = False
    instance.handle({"command": "set_private", "private": True})
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    running, release = threading.Event(), threading.Event()

    def separate(_path, *, channel):
        running.set()
        release.wait(10)  # Talkies quits before this ends
        raise RuntimeError("killed")

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", _per_channel(separate))
    finished = instance.handle({"command": "stop"})
    assert running.wait(5)
    recordings = tmp_path / "data" / "talkies" / "recordings"
    [audio] = recordings.glob("*.wav")
    try:
        again = TalkiesService(Config())  # the next start
        assert [row["id"] for row in again.store.search()] == [finished["transcript_id"]]
        assert is_private(again.store.get(finished["transcript_id"]))
        assert again.recover_interrupted_voices() == 1
        assert not audio.exists()  # the user keeps no meeting audio
    finally:
        release.set()


def test_the_pill_gets_the_microphone_level_while_recording(tmp_path: Path, monkeypatch) -> None:
    import time as _time

    published: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", published.append)
    monkeypatch.setattr("talkies.daemon.tail_level", lambda *_a, **_k: (0.25, 1.0))
    monkeypatch.setattr("talkies.daemon.LEVEL_INTERVAL_SECONDS", 0.01)
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: False)
    instance.handle({"command": "start", "mode": "dictation"})
    _time.sleep(0.05)
    assert not [p for p in published if p.get("kind") == "level"]  # no pill, no meter
    instance.handle({"command": "cancel"})
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: True)
    instance.handle({"command": "start", "mode": "dictation"})
    deadline = _time.time() + 2
    while not [p for p in published if p.get("kind") == "level"] and _time.time() < deadline:
        _time.sleep(0.01)
    levels = [p["level"] for p in published if p.get("kind") == "level"]
    assert levels and 0.5 < levels[0] < 1.0  # -12 dBFS: most of the way up
    instance.handle({"command": "cancel"})
    _time.sleep(0.05)
    count = len([p for p in published if p.get("kind") == "level"])
    _time.sleep(0.05)
    assert len([p for p in published if p.get("kind") == "level"]) == count  # stopped with it


def test_an_update_holds_new_recordings_only_when_nothing_is_under_way(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "hold_for_update"}) == {"ok": True, "held": False}
    instance.handle({"command": "cancel"})
    assert instance.handle({"command": "hold_for_update"}) == {"ok": True, "held": True}
    # Between that answer and the quit, the talk key starts nothing (it was cut off before).
    refused = instance.handle({"command": "start", "mode": "dictation"})
    assert refused["ok"] is False and "update" in refused["error"]
    assert instance.active is None
    assert instance.handle({"command": "toggle"})["ok"] is False


def test_each_recording_logs_what_asked_for_it(tmp_path: Path, monkeypatch, caplog) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    with caplog.at_level("INFO", logger="talkies.daemon"):
        instance.handle(
            {"command": "start", "mode": "dictation", "source": "hotkey", "hands_free": True}
        )
    assert "Recording requested: start dictation from hotkey, hands-free" in caplog.text
    instance.handle({"command": "cancel"})


def test_voice_notes_page_records_a_note_that_is_never_pasted(tmp_path: Path, monkeypatch) -> None:
    from talkies.overlay import pill_content

    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    started = instance.handle({"command": "record_note"})
    assert started["state"] == "recording" and started["mode"] == "note"
    # The pill: "Voice note" with its clock and a stop button.
    live = pill_content({**states[-1], "status": "recording"})
    assert (live.text, live.clock, live.control) == ("Voice note", True, "stop")
    # A second click from a page that has not caught up leaves the note recording.
    assert instance.handle({"command": "record_note"})["state"] == "recording"
    saved = instance.handle({"command": "stop_note"})
    assert saved["mode"] == "note" and saved["note_path"]
    assert Path(saved["note_path"]).read_text().count("hello") == 1
    assert instance.injector.value == ""  # never pasted
    assert states[-1] == {"kind": "done", "message": "Note saved", "detail": "2 words"}
    done = pill_content({**states[-1], "status": "done"})
    assert (done.shape, done.text, done.detail) == ("check", "Note saved", "2 words")
    assert instance.store.search(limit=1)[0]["mode"] == "note"


def test_stop_note_never_stops_a_dictation_or_meeting(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.hotkeys = ResettableHotkeys()
    assert instance.handle({"command": "stop_note"})["ok"] is False
    instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    refused = instance.handle({"command": "stop_note"})
    assert refused == {"ok": False, "error": "No voice note is being recorded"}
    assert instance.active.mode == "dictation"
    assert instance.hotkeys.resets == 0  # the held key still stops the dictation
    # Nor does the page's Record turn a dictation into a note: only the keys do.
    assert instance.handle({"command": "record_note"})["ok"] is False
    assert instance.active.mode == "dictation"


def test_fn_n_turns_the_dictation_it_started_into_a_note(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states = overlay_states(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation", "source": "hotkey"})
    started_at = states[-1]["started_at"]
    note = instance.handle({"command": "record_note", "mode": "note", "source": "hotkey"})
    assert note["mode"] == "note" and note["hands_free"] is True
    assert states[-1]["kind"] == "handsfree" and states[-1]["message"] == "Voice note"
    assert states[-1]["started_at"] == started_at  # the clock keeps counting
    saved = instance.handle({"command": "stop", "source": "hotkey"})
    assert saved["mode"] == "note" and saved["note_path"] and saved["status"] == "saved"
    assert instance.injector.value == ""
    assert states[-1]["message"] == "Note saved"


def test_fn_n_saves_a_note_started_elsewhere(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.hotkeys = ResettableHotkeys()
    instance.handle({"command": "start", "mode": "note"})
    saved = instance.handle({"command": "record_note", "source": "hotkey"})
    assert saved["mode"] == "note" and saved["note_path"]
    # The keys took it for a new note: they are told it was saved instead.
    assert instance.hotkeys.resets == 1
    instance.handle({"command": "start", "mode": "meeting"})
    refused = instance.handle({"command": "record_note", "source": "hotkey"})
    assert refused == {"ok": False, "error": "Already recording a meeting"}


def test_the_mac_note_key_reaches_the_daemon_as_a_note(monkeypatch) -> None:
    from talkies import macos
    from talkies.daemon import Daemon

    requests: list[dict[str, object]] = []
    made: dict[str, object] = {}

    class Listener:
        def __init__(
            self, callback, *, hold_key: str, note_key: str | None, talk_button: str
        ) -> None:
            self.callback = callback
            made["note_key"] = note_key
            self.machine = SimpleNamespace(locked=True)

    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    monkeypatch.setattr(macos, "MacHotkeyListener", Listener)
    monkeypatch.setattr(macos, "permissions", lambda prompt=False: {"accessibility": True})
    config = Config()
    fake_service = SimpleNamespace(config=config, begin=requests.append)
    listener = Daemon(service=fake_service)._create_hotkey_listener()
    assert made["note_key"] == "n"
    listener.callback("record_note")
    assert requests == [{"command": "record_note", "mode": "note", "source": "hotkey"}]
    config.behavior.note_key = ""  # turned off
    Daemon(service=fake_service)._create_hotkey_listener()
    assert made["note_key"] is None


def test_a_long_meeting_is_written_up_from_notes_on_every_part(tmp_path: Path, monkeypatch) -> None:
    # A local model can't read a long meeting at once; it used to see only the last 25 minutes.
    from talkies.writeup import LocalModel

    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    monkeypatch.setattr("talkies.llm.LocalProvider.window_chars", 60)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    meeting_id = finished["transcript_id"]
    segments = [
        {"start": i * 60.0, "end": i * 60.0 + 5, "text": f"point number {i}", "speaker": "you"}
        for i in range(6)
    ]
    instance.store.update_metadata(meeting_id, {"segments": segments})
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)
    prompts: list[str] = []

    def write(model, system: str, text: str, **_kwargs) -> str:
        prompts.append(text)
        return f"- note {len(prompts)}"

    monkeypatch.setattr("talkies.llm.local.chat", write)
    assert instance.handle({"command": "write_up", "template": "general"})["ok"]
    for _ in range(100):
        if not instance.status()["writing_up"]:
            break
        time.sleep(0.02)
    parts, final = prompts[:-1], prompts[-1]
    assert len(parts) >= 2
    assert "[00:00]" in parts[0] and "point number 5" in parts[-1]  # nothing left out
    assert all(f"of {len(parts)} of the transcript" in prompt for prompt in parts)
    assert "Write up notes for this meeting" in final
    assert all(f"- note {n}" in final for n in range(1, len(parts) + 1))
    metadata = json.loads(instance.store.get(meeting_id)["metadata_json"])
    assert metadata["summary_partial"] is False and metadata["summary_parts"] == len(parts)
    assert "later part of the meeting" not in metadata["summary"]
    assert any("part 2 of" in str(state.get("message")) for state in states)


def test_split_lines_keeps_whole_lines_within_the_size() -> None:
    from talkies.companion import split_lines

    body = "\n".join(f"[00:{n:02d}] You: line {n}" for n in range(10))
    parts = split_lines(body, 50)
    assert "\n".join(parts) == body
    assert all(len(part) <= 50 for part in parts)
    assert split_lines("x" * 120, 50) == ["x" * 50, "x" * 50, "x" * 20]  # carried over, kept


def test_peer_uid_names_the_user_at_the_other_end_of_the_socket() -> None:

    import socket

    from talkies.daemon import peer_uid

    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with left, right:
        assert peer_uid(left) == os.getuid()


def test_the_socket_refuses_another_user(monkeypatch) -> None:

    from talkies import daemon as daemon_module
    from talkies.daemon import Daemon

    handled: list[object] = []
    sent: list[bytes] = []
    monkeypatch.setattr(daemon_module, "peer_uid", lambda connection: os.getuid() + 1)
    daemon = Daemon(SimpleNamespace(begin=handled.append))
    connection = SimpleNamespace(
        recv=lambda size: b'{"command": "paste_last"}\n', sendall=sent.append
    )
    assert daemon._serve_connection(connection) == {}
    assert handled == []
    assert b"Not Talkies" in sent[0]
    monkeypatch.setattr(daemon_module, "peer_uid", lambda connection: None)  # unknown: refused
    assert daemon._serve_connection(connection) == {} and handled == []


def test_notify_send_reads_a_message_starting_with_a_dash_as_text(monkeypatch) -> None:
    from talkies import daemon as daemon_module

    commands: list[list[str]] = []

    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(daemon_module.subprocess, "run", run)
    daemon_module._notify_linux("--help", "-u critical", "normal")
    assert commands[0][-3:] == ["--", "--help", "-u critical"]


class FakeCloudProvider:
    """A subscription CLI that answers at once, recording what it was sent."""

    id = "claude-cli"
    name = "Claude"
    program = "Claude Code"
    company = "Anthropic"
    cloud = True
    window_chars = 150_000
    summary_label = "Claude sonnet via Claude Code"

    def __init__(self, on_call=None, *, on_start=None, while_sending=None) -> None:
        self.prompts: list[str] = []
        self.on_call = on_call
        self.on_start = on_start  # while the CLI starts, before the prompt goes to it
        self.while_sending = while_sending  # once it has the prompt, before it answers
        self.cancelled = False

    def complete(self, system: str, prompt: str, *, timeout: float, gate=None) -> str:
        # As run_cli does: the CLI starts, then the gate is passed just before the prompt is
        # written to it, and the run may be cancelled until it ends.
        if self.on_start:
            self.on_start()
        release = gate(lambda: setattr(self, "cancelled", True)) if gate else None
        try:
            self.prompts.append(prompt)
            if self.on_call:
                self.on_call(len(self.prompts))
            if self.while_sending:
                self.while_sending()
        finally:
            if release:
                release()
        if self.cancelled:  # killed: no answer
            from talkies.llm import ProviderError

            raise ProviderError("Claude Code didn't answer: exit status -9")
        return f"- note {len(self.prompts)}"

    def describe(self) -> dict[str, object]:
        return {"provider": self.id, "server": self.program, "model": self.name, "cloud": True}


def _wait_written(instance: TalkiesService) -> None:
    for _ in range(200):
        if not instance.status()["writing_up"]:
            return
        time.sleep(0.02)
    raise AssertionError("still writing up")


def test_write_up_with_claude_code_says_so_and_saves_it(tmp_path: Path, monkeypatch) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    provider = FakeCloudProvider()
    asked = []
    monkeypatch.setattr(
        "talkies.daemon.cli_provider", lambda pid, model="": asked.append((pid, model)) or provider
    )
    instance.config.behavior.notes_provider = "claude-cli"
    instance.config.behavior.notes_provider_model = "opus"
    assert instance.handle({"command": "notes_model"})["model"]["cloud"] is True
    states.clear()
    response = instance.handle({"command": "write_up", "template": "general"})
    assert response["ok"] and response["model"]["model"] == "Claude"
    _wait_written(instance)
    assert asked[-1] == ("claude-cli", "opus")
    assert "Write up notes for this meeting" in provider.prompts[0]
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["summary"] == "- note 1"
    assert metadata["summary_model"] == "Claude sonnet via Claude Code"
    writing = next(state for state in states if state.get("kind") == "info")
    assert writing["message"] == "Transcript sent to Anthropic"
    assert writing["detail"] == "Notes by Claude"
    assert states[-1]["message"] == "Notes written"


def test_a_private_meeting_is_never_sent_to_a_cli(tmp_path: Path, monkeypatch) -> None:
    from talkies.daemon import PRIVATE_REFUSAL

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    meeting = _saved(instance, "meeting", "the acquisition price", private=True)
    provider = FakeCloudProvider()
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "codex-cli"
    refused = instance.handle({"command": "write_up", "transcript_id": meeting})
    assert refused["ok"] is False and refused["error"] == PRIVATE_REFUSAL
    assert provider.prompts == [] and not instance.status()["writing_up"]


def test_a_meeting_made_private_midway_stops_before_the_next_part(
    tmp_path: Path, monkeypatch
) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    meeting_id = finished["transcript_id"]
    segments = [
        {"start": i * 60.0, "end": i * 60.0 + 5, "text": f"point number {i}", "speaker": "you"}
        for i in range(6)
    ]
    instance.store.update_metadata(meeting_id, {"segments": segments})

    def go_private(calls: int) -> None:
        if calls == 1:
            instance.handle({"command": "set_private", "transcript_id": meeting_id})

    provider = FakeCloudProvider(go_private)
    provider.window_chars = 60  # the cloud window sets the parts, as the local one does
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "claude-cli"
    assert instance.handle({"command": "write_up"})["ok"]
    _wait_written(instance)
    assert len(provider.prompts) == 1  # the parts after it were never sent
    assert any("Writing up notes, part 1 of" in str(state.get("message")) for state in states)
    assert states[-1]["kind"] == "error"
    assert "summary" not in json.loads(instance.store.get(meeting_id)["metadata_json"])


def test_a_meeting_made_private_as_the_cli_starts_is_not_sent(tmp_path: Path, monkeypatch) -> None:
    # "Make private" acknowledged while the CLI was starting: the transcript never reaches it.
    from talkies.daemon import PRIVATE_REFUSAL

    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    meeting_id = instance.handle({"command": "stop"})["transcript_id"]
    made: list[dict[str, object]] = []

    def go_private() -> None:
        made.append(instance.handle({"command": "set_private", "transcript_id": meeting_id}))

    provider = FakeCloudProvider(on_start=go_private)
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "claude-cli"
    assert instance.handle({"command": "write_up"})["ok"]
    _wait_written(instance)
    assert made[0]["ok"] and provider.prompts == []
    assert states[-1]["kind"] == "error" and PRIVATE_REFUSAL in str(states[-1])


def test_making_a_meeting_private_cancels_a_send_under_way(tmp_path: Path, monkeypatch) -> None:
    # Already handed to the CLI: the run is stopped before "Make private" is acknowledged.
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    meeting_id = instance.handle({"command": "stop"})["transcript_id"]
    seen: list[bool] = []

    def go_private() -> None:
        assert instance.handle({"command": "set_private", "transcript_id": meeting_id})["ok"]
        seen.append(provider.cancelled)

    provider = FakeCloudProvider(while_sending=go_private)
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "claude-cli"
    assert instance.handle({"command": "write_up"})["ok"]
    _wait_written(instance)
    assert seen == [True]
    assert "summary" not in json.loads(instance.store.get(meeting_id)["metadata_json"])


@pytest.mark.parametrize("when", ["on_start", "while_sending"])
def test_notes_no_longer_in_the_cloud_stops_a_write_up_there(
    tmp_path: Path, monkeypatch, when: str
) -> None:
    states: list[dict[str, object]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance = _live_meeting(tmp_path, monkeypatch)
    meeting_id = instance.handle({"command": "stop"})["transcript_id"]
    seen: list[tuple[bool, bool]] = []

    def stay_here() -> None:
        change = {"command": "set_option", "key": "notes_provider", "value": "local"}
        seen.append((instance.handle(change)["ok"], provider.cancelled))

    provider = FakeCloudProvider(**{when: stay_here})
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "claude-cli"
    assert instance.handle({"command": "write_up"})["ok"]
    _wait_written(instance)
    assert seen == [(True, when == "while_sending")]  # stopped by the time it is answered
    assert when == "while_sending" or provider.prompts == []
    assert "summary" not in json.loads(instance.store.get(meeting_id)["metadata_json"])
    assert states[-1]["kind"] == "error" and "turned off for meeting notes" in str(states[-1])


def test_a_long_meeting_fits_a_cloud_window_in_one_go(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.llm.LocalProvider.window_chars", 60)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    segments = [
        {"start": i * 60.0, "end": i * 60.0 + 5, "text": f"point number {i}", "speaker": "you"}
        for i in range(6)
    ]
    instance.store.update_metadata(finished["transcript_id"], {"segments": segments})
    provider = FakeCloudProvider()
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: provider)
    instance.config.behavior.notes_provider = "claude-cli"
    assert instance.handle({"command": "write_up"})["ok"]
    _wait_written(instance)
    assert len(provider.prompts) == 1 and "point number 5" in provider.prompts[0]


def test_notes_provider_selection(tmp_path: Path, monkeypatch) -> None:
    from talkies.config import load_config
    from talkies.llm import LocalProvider
    from talkies.writeup import LocalModel

    instance = service(tmp_path, monkeypatch)
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a: local)
    installed: dict[str, object] = {}
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda pid, model="": installed.get(pid))
    assert isinstance(instance._notes_provider(), LocalProvider)
    # An unknown provider in config.toml stays on this computer.
    instance.config.behavior.notes_provider = "openai"
    assert isinstance(instance._notes_provider(), LocalProvider)
    # Choosing one: only a known id, and only a CLI that is installed.
    for value in ("openai", True, "claude-cli"):
        refused = instance.handle(
            {"command": "set_option", "key": "notes_provider", "value": value}
        )
        assert refused["ok"] is False
    installed["claude-cli"] = FakeCloudProvider()
    chosen = instance.handle(
        {"command": "set_option", "key": "notes_provider", "value": "claude-cli"}
    )
    assert chosen["ok"] and instance._notes_provider() is installed["claude-cli"]
    assert load_config().behavior.notes_provider == "claude-cli"
    # Gone since: no provider, and the write-up says why.
    installed.clear()
    _saved(instance, "meeting", "hello there")
    failed = instance.handle({"command": "write_up"})
    assert failed["ok"] is False and "isn't installed" in failed["error"]
    back = instance.handle({"command": "set_option", "key": "notes_provider", "value": "local"})
    assert back["ok"] and isinstance(instance._notes_provider(), LocalProvider)


class ToneRecorder(FakeRecorder):
    """Writes two seconds of a 16 kHz tone, as a recording in progress would."""

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        import math
        import struct

        from talkies.capture import wav_header

        path.parent.mkdir(parents=True, exist_ok=True)
        samples = [int(8000 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(32000)]
        path.write_bytes(wav_header(16000, 1) + struct.pack(f"<{len(samples)}h", *samples))
        self.path = path
        self.system_audio = include_system_audio


class SampleTranscriber(FakeTranscriber):
    def __init__(self) -> None:
        self.partials = 0

    def transcribe_samples(self, samples):
        self.partials += 1
        return [(0.0, len(samples) / 16000, "my private words so far")]


def test_words_as_you_speak_is_a_switch_off_by_default(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.config.behavior.live_words is False
    assert "live_words = false" in (config_dir() / "config.toml").read_text()
    assert instance.handle({"command": "set_option", "key": "live_words", "value": True})["ok"]
    assert instance.config.behavior.live_words is True
    assert load_config(config_dir() / "config.toml").behavior.live_words is True
    assert not instance.handle({"command": "set_option", "key": "live_words", "value": "on"})["ok"]


def test_the_pill_shows_the_words_so_far_only_while_dictating(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    published: list = []
    monkeypatch.setattr("talkies.daemon.publish", published.append)
    monkeypatch.setattr("talkies.daemon.overlay_running", lambda: True)
    instance = service(tmp_path, monkeypatch)
    instance.recorder = ToneRecorder()
    instance.transcriber = SampleTranscriber()

    def partials() -> list:
        return [p for p in published if isinstance(p, dict) and p.get("kind") == "partial"]

    # Off (the default): nothing but the usual states.
    instance.handle({"command": "start", "mode": "dictation"})
    time.sleep(0.1)
    assert instance.active.words is None
    instance.handle({"command": "stop"})
    assert not partials()

    instance.config.behavior.live_words = True
    with caplog.at_level("DEBUG"):
        instance.handle({"command": "start", "mode": "dictation"})
        words = instance.active.words
        deadline = time.time() + 5
        while not partials() and time.time() < deadline:
            words.tick()
            time.sleep(0.01)
        assert partials()[0] == {"kind": "partial", "text": "my private words so far"}
        instance.handle({"command": "stop"})
    after_work = published[
        max(i for i, p in enumerate(published) if isinstance(p, dict) and p.get("kind") == "work") :
    ]
    assert not [p for p in after_work if p.get("kind") == "partial"]  # none after the final
    assert words.tick() is False  # and none starts any more
    assert "private words" not in caplog.text  # never logged

    # A voice note shows its clock, not words.
    published.clear()
    instance.handle({"command": "start", "mode": "note"})
    assert instance.active.words is None
    instance.handle({"command": "stop"})


def test_a_meeting_fills_its_holes_with_the_transcribers_careful_pass() -> None:
    from talkies.daemon import _careful

    calls = []

    class Words:
        def transcribe_words(self, samples, *, careful=False):
            calls.append(careful)
            return []

    _careful(Words())("samples")
    assert calls == [True]
    assert _careful(SimpleNamespace(transcribe_samples=lambda samples: [])) is None


def test_each_meeting_says_how_its_channels_were_transcribed(tmp_path, monkeypatch) -> None:
    """So the two ways can be compared on real calls, from History."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    for apart, expected in ((False, "mixed"), (True, "separate")):
        instance = _live_meeting(tmp_path / expected, monkeypatch, apart=apart)
        finished = instance.handle({"command": "stop"})
        item = instance.store.get(finished["transcript_id"])
        assert json.loads(item["metadata_json"])["channels"] == expected


def test_the_channels_switch_is_in_settings(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    saved: list[tuple[str, str, object]] = []
    monkeypatch.setattr("talkies.daemon.save_setting", lambda *a: saved.append(a))
    assert instance.set_option("separate_channels", True)["value"] is True
    assert instance.config.behavior.separate_channels is True
    assert saved == [("behavior", "separate_channels", True)]


def test_the_live_panel_switch_is_in_settings_and_in_the_status(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    saved: list[tuple[str, str, object]] = []
    monkeypatch.setattr("talkies.daemon.save_setting", lambda *a: saved.append(a))
    assert instance.status()["open_live_panel"] is False
    assert instance.set_option("open_live_panel", True)["value"] is True
    assert saved == [("behavior", "open_live_panel", True)]
    # The menu bar app (and the Linux tray) reads it from the status as a meeting starts.
    assert instance.status()["open_live_panel"] is True
    with pytest.raises(ValueError):
        instance.set_option("open_live_panel", "yes")


def test_control_command_l_asks_the_menu_bar_app_for_its_live_panel(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    asked: list[object] = []
    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    monkeypatch.setattr("talkies.macos_app.post_toggle_live_panel", lambda: asked.append("mac"))
    # As the key listener sends it, without starting or stopping anything.
    request = {"command": "live_panel", "mode": "dictation", "source": "hotkey"}
    assert instance.handle(request) == {"ok": True}
    assert asked == ["mac"] and instance.active is None
    # Linux: gnome_window.py's panel, shown or hidden; the Meeting page where it can't open.
    import threading

    class Now:  # the thread runs at once
        def __init__(self, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(threading, "Thread", Now)
    monkeypatch.setattr("talkies.daemon.IS_MACOS", False)
    instance.dashboard_url = "http://127.0.0.1:8765/"
    shown: list[bool] = [True]
    monkeypatch.setattr(
        "talkies.gnome_window.show",
        lambda url, page=None, *, log=None, live_panel=None: (
            asked.append(f"panel {live_panel} {url}") or shown[0]
        ),
    )
    monkeypatch.setattr("talkies.daemon.show_window", lambda page, url: asked.append(page))
    assert instance.handle(request) == {"ok": True}
    assert asked == ["mac", "panel toggle http://127.0.0.1:8765/"]
    shown[0] = False
    assert instance.handle(request) == {"ok": True}
    assert asked[-1] == "meetings"


def test_a_saved_meeting_is_filed_by_the_folder_rules(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    folder = instance.store.create_folder("Calls", rule="meeting")  # "Meeting": no app or title
    finished = instance.handle({"command": "stop"})
    assert instance.store.get(finished["transcript_id"])["folder_id"] == folder["id"]


def test_reset_pill_forgets_where_it_was_put_and_tells_the_pill(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies import overlay

    instance = service(tmp_path, monkeypatch)
    overlay.save_pill_spot("eDP-1", (0.5, 0.2))
    sent: list = []
    monkeypatch.setattr("talkies.overlay.publish", sent.append)
    assert instance.handle({"command": "reset_pill"}) == {"ok": True}
    assert overlay.load_pill_spots() == {}
    assert sent == [{"kind": overlay.PILL_RESET_KIND}]


@pytest.mark.parametrize("span", [(27, 0), SimpleNamespace(location=27, length=0)])
def test_a_watched_mac_fields_cursor_reads_either_kind_of_range(monkeypatch, span) -> None:
    # On macOS 26 PyObjC hands the selection back as a plain (location, length) tuple, not a
    # CFRange: reading .location there failed every watch, so no fix was ever suggested.
    from talkies import context

    value = "🎉" * 10 + " github and github"
    monkeypatch.setattr(context, "_get", lambda *_a: object())
    monkeypatch.setattr(context, "_secure", lambda _element: False)
    monkeypatch.setitem(
        sys.modules,
        "ApplicationServices",
        SimpleNamespace(
            kAXSelectedTextRangeAttribute="range",
            kAXValueAttribute="value",
            kAXValueCFRangeType=4,
            AXValueGetValue=lambda *_a: (True, span),
        ),
    )
    field = object.__new__(context.MacField)
    field._element = object()
    monkeypatch.setattr(context.MacField, "read", lambda self: value)
    # 27 UTF-16 units: the ten emoji (two each) and " github": after the first github.
    assert field.cursor() == 17


from talkies.live_speakers import LiveSpeakers as _LiveSpeakers  # noqa: E402 - before patching


class _HeardSpeakers:
    """``live_speakers.LiveSpeakers`` without its process: one voice on the call, 3.5-8 s."""

    def __new__(cls, path):
        import numpy as np

        speakers = _LiveSpeakers(path)
        probs = np.zeros((1000, 8), np.float32)
        probs[350:800, 2] = 0.9
        speakers.start = lambda: None
        speakers._probs, speakers._frames, speakers.steps = [probs], 1000, 3
        return speakers


def test_the_calls_voices_are_labelled_live_and_their_names_kept(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", _HeardSpeakers)
    monkeypatch.setattr("talkies.daemon.live_speakers.available", lambda _method: True)
    instance = _live_meeting(tmp_path, monkeypatch, live_speakers=True)
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    assert instance.active.speakers is not None
    instance.active.live.step(final=True)  # the call's line too
    shown = instance.live_transcript()
    them = [s for s in shown["segments"] if s["speaker"] == "them"]
    assert them[0]["voice"] == "them-1"
    assert shown["voices"]["them-1"]["live"] and "embedding" not in shown["voices"]["them-1"]
    named = instance.handle({"command": "name_live_voice", "voice": "them-1", "name": "Priya"})
    assert named == {"ok": True, "voice": "them-1"}
    wrong = instance.handle({"command": "name_live_voice", "voice": "you", "name": "Me"})
    assert not wrong["ok"]
    unheard = instance.handle({"command": "name_live_voice", "voice": "them-2", "name": "Ben"})
    assert not unheard["ok"]  # no one has that number yet: whoever gets it isn't named Ben
    other = instance.handle(
        {"command": "name_live_voice", "voice": "them-1", "name": "X", "started_at": "then"}
    )
    assert not other["ok"]  # a window left on an earlier meeting
    assert "Priya: hello" in instance.live_transcript()["text"]
    # After the meeting the separation finds the voice again (numbered 3 by it): the name stays.
    found = {"turns": [[4.0, 7.0, 3]], "voices": {"3": {"seconds": 3.0, "embedding": [1.0]}}}
    monkeypatch.setattr(
        "talkies.daemon.diarize.run_channels",
        _per_channel(lambda _path, *, channel: found),
    )
    instance.active.speakers.prints[3] = [0.6, 0.8]
    finished = instance.handle({"command": "stop"})
    # What the window gets back has no voiceprints; the note has the name typed.
    assert finished["metadata"]["voices"]["them-1"]["name"] == "Priya"
    assert all("embedding" not in v for v in finished["metadata"]["voices"].values())
    assert "Priya" in Path(finished["note_path"]).read_text()
    metadata = _wait_for_voices(instance, finished["transcript_id"])
    assert metadata["voices"]["them-1"]["name"] == "Priya"
    assert "live" not in metadata["voices"]["them-1"]  # the separation's voice now
    assert [s.get("voice") for s in metadata["segments"]] == [None, "them-1"]


def test_no_live_labels_without_telling_speakers_apart(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", _HeardSpeakers)
    monkeypatch.setattr("talkies.daemon.live_speakers.available", lambda _method: True)
    instance = service(tmp_path, monkeypatch)
    assert not instance.config.behavior.live_speakers  # off until it passes its gates
    assert not instance._live_speakers_on()
    instance.config.behavior.live_speakers = True
    instance.config.behavior.separate_speakers = False
    assert not instance._live_speakers_on()
    instance.config.behavior.separate_speakers = True
    assert instance._live_speakers_on()


def test_live_voices_are_numbered_by_the_whole_meeting_whatever_part_is_read(
    tmp_path, monkeypatch
) -> None:
    import numpy as np

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", _HeardSpeakers)
    monkeypatch.setattr("talkies.daemon.live_speakers.available", lambda _method: True)
    instance = _live_meeting(tmp_path, monkeypatch, live_speakers=True)
    instance.active.live.step(final=True)
    speakers = instance.active.speakers
    probs = np.zeros((3000, 8), np.float32)
    probs[350:800, 2] = 0.9  # the first voice, 3.5-8 s
    probs[2000:2900, 5] = 0.9  # a second, 20-29 s
    speakers._probs, speakers._frames = [probs], 3000
    with instance.active.live._lock:
        first = instance.active.live._segments[-1]
        instance.active.live._segments.append(
            type(first)(start=20.5, end=28.0, text="later", speaker="them")
        )
    tail = instance.live_transcript(since_seconds=5)  # only the last line asked for
    assert [s.get("voice") for s in tail["segments"]] == ["them-2"]
    whole = instance.live_transcript()
    assert [s.get("voice") for s in whole["segments"] if s["speaker"] == "them"] == [
        "them-1",
        "them-2",
    ]
    instance.handle({"command": "cancel"})


def test_names_said_during_the_call_are_offered_live(tmp_path, monkeypatch) -> None:
    import numpy as np

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", _HeardSpeakers)
    monkeypatch.setattr("talkies.daemon.live_speakers.available", lambda _method: True)
    instance = _live_meeting(tmp_path, monkeypatch, live_speakers=True)
    instance.active.live.step(final=True)
    speakers = instance.active.speakers
    probs = np.zeros((5000, 8), np.float32)
    probs[350:800, 2] = 0.9  # the first voice, 3.5-8 s
    probs[2000:2900, 5] = 0.9  # a second, 20-29 s
    probs[4000:4500, 2] = 0.9  # the first again, 40-45 s
    speakers._probs, speakers._frames = [probs], 5000
    with instance.active.live._lock:
        first = instance.active.live._segments[-1]
        instance.active.live._segments += [
            type(first)(start=20.5, end=28.0, text="Hi all, this is Zed.", speaker="them"),
            type(first)(start=40.5, end=44.0, text="Welcome.", speaker="them"),
        ]
    shown = instance.live_transcript()
    assert shown["voice_hints"]["them-2"]["offer"] == {
        "name": "Zed",
        "why": "introduced themselves",
    }
    # Asked for the last line only, the names said are still those of the whole call.
    tail = instance.live_transcript(since_seconds=5)
    assert [s["text"] for s in tail["segments"]] == ["Welcome."]
    assert tail["voice_hints"] == shown["voice_hints"]
    instance.handle({"command": "cancel"})


def test_a_failure_after_the_voices_are_found_says_so(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    tid = instance.store.save(
        mode="meeting", text="hello", audio_path=None, note_path=None, metadata={}
    )
    found = {"turns": [[0.0, 2.0, 1]], "voices": {"1": {"seconds": 2.0, "embedding": None}}}
    monkeypatch.setattr(
        "talkies.daemon.diarize.run_channels", lambda _path, channels, *, progress=None: {1: found}
    )

    def broken(*_args, **_kwargs):
        raise RuntimeError("labels")

    monkeypatch.setattr("talkies.daemon.diarize.label", broken)
    assert not instance._separate_voices(tid, tmp_path / "unused.wav")["ok"]
    metadata = json.loads(instance.store.get(tid)["metadata_json"])
    assert metadata["voices_status"] == "failed" and metadata["voices_error"] == "labels"


# ---- capture integrity ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["dictation", "meeting"])
def test_speaking_time_is_the_recording_not_the_transcription(
    tmp_path: Path, monkeypatch, mode
) -> None:
    from datetime import timedelta

    asked: list[float] = []

    class Slow(FakeTranscriber):
        def transcribe(self, path: Path):
            asked.append(time.monotonic())
            time.sleep(0.3)
            return super().transcribe(path)

    instance = service(tmp_path, monkeypatch)
    instance.transcriber = Slow()
    began = time.monotonic()
    instance.handle({"command": "start", "mode": mode})
    instance.active.started_at -= timedelta(seconds=1)  # a one-second recording
    finished = instance.handle({"command": "stop"})
    seconds = instance.store.get(finished["transcript_id"])["duration_seconds"]
    # Over before the model was asked, however long a busy computer took to get there: the 300 ms
    # of transcription is no speaking time.
    assert 1.0 <= seconds <= 1.0 + asked[0] - began + 0.05


def test_a_failed_transcription_stores_the_recording_length(tmp_path: Path, monkeypatch) -> None:
    from datetime import timedelta

    asked: list[float] = []

    class SlowFailing(FakeTranscriber):
        def transcribe(self, _path: Path):
            asked.append(time.monotonic())
            time.sleep(0.3)
            raise RuntimeError("model failed")

    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SlowFailing()
    began = time.monotonic()
    instance.handle({"command": "start", "mode": "note"})
    instance.active.started_at -= timedelta(seconds=1)
    with pytest.raises(RuntimeError):
        instance.stop()
    [failed] = instance.store.search(status="failed")
    assert 1.0 <= failed["duration_seconds"] <= 1.0 + asked[0] - began + 0.05


@pytest.mark.parametrize("mode", ["meeting", "note"])
def test_a_no_to_the_microphone_question_is_said_while_it_records(
    tmp_path: Path, monkeypatch, mode: str
) -> None:
    instance = service(tmp_path, monkeypatch)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr("talkies.daemon.publish", lambda _event: None)
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, body="", **_k: notes.append((title, body))
    )
    instance.recorder.endings = []
    instance.handle({"command": "start", "mode": mode})
    begun = instance.active.started_at.timestamp()
    instance.recorder.refusal = "Not allowed. Turn it on in Settings."
    instance.recorder.endings.append({"input": "microphone", "at": None, "error": "refused"})
    instance.check_recording(now=begun + 2.0)
    instance.check_recording(now=begun + 3.0)
    said = [body for title, body in notes if title == "Talkies can’t use the microphone"]
    going_on = " The call is still being recorded." if mode == "meeting" else ""
    assert said == ["Not allowed. Turn it on in Settings." + going_on]
    assert not [title for title, _ in notes if title == "Your microphone stopped"]


def test_a_meeting_says_when_the_microphone_stopped(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime

    instance = service(tmp_path, monkeypatch)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr("talkies.daemon.publish", lambda _event: None)
    monkeypatch.setattr(
        "talkies.daemon.notify", lambda title, body="", **_k: notes.append((title, body))
    )
    instance.recorder.endings = []
    instance.handle({"command": "start", "mode": "meeting"})
    active = instance.active
    begun = active.started_at.timestamp()
    instance.check_recording(now=begun + 1.0)
    assert not [title for title, _ in notes if "microphone" in title.lower()]
    ended = {"input": "microphone", "at": "2026-12-07T12:04:31+00:00", "error": "I/O error"}
    instance.recorder.endings.append(ended)
    instance.check_recording(now=begun + 2.0)
    instance.check_recording(now=begun + 3.0)
    stopped = [body for title, body in notes if title == "Your microphone stopped"]
    clock = datetime.fromisoformat(ended["at"]).astimezone().strftime("%H:%M")
    assert stopped == [f"Your microphone stopped at {clock}; the call kept recording."]
    finished = instance.handle({"command": "stop"})
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["inputs_ended"] == [ended]  # History shows it
    # The next recording starts with nothing ended.
    instance.recorder.endings = []
    instance.handle({"command": "start", "mode": "dictation"})
    finished = instance.handle({"command": "stop"})
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert "inputs_ended" not in metadata


def test_a_recording_that_ended_by_itself_counts_only_what_it_captured(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import timedelta

    class EndedEarly(FakeRecorder):
        endings: list = []

        def stop(self) -> Path:
            _write_wav(self.path, seconds=0.5)  # the microphone died half a second in
            return self.path

    instance = service(tmp_path, monkeypatch)
    instance.recorder = EndedEarly()
    instance.handle({"command": "start", "mode": "dictation"})
    instance.recorder.endings = [{"input": "microphone", "at": "2026-12-07T12:04:00+00:00"}]
    instance.active.started_at -= timedelta(seconds=5)  # stopped minutes later, say
    finished = instance.handle({"command": "stop"})
    row = instance.store.get(finished["transcript_id"])
    assert row["duration_seconds"] == pytest.approx(0.5)


def test_transcribe_again_keeps_which_input_stopped(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    ended = [{"input": "microphone", "at": "2026-12-07T12:04:00+00:00", "error": None}]
    instance.recorder.endings = ended
    instance.handle({"command": "start", "mode": "meeting"})
    finished = instance.handle({"command": "stop"})
    retried = instance.handle(
        {"command": "retry_transcript", "transcript_id": finished["transcript_id"]}
    )
    assert retried["ok"] is True
    metadata = json.loads(instance.store.get(finished["transcript_id"])["metadata_json"])
    assert metadata["inputs_ended"] == ended


def test_a_history_moved_here_keeps_its_recordings_and_what_is_too_old_goes(
    tmp_path, monkeypatch
) -> None:
    """Found before anything old is deleted, or that recording's sound would stay here, and turn
    up again as one that was never transcribed."""

    first = service(tmp_path / "ana", monkeypatch)
    folder, made = tmp_path / "ana/data/talkies/recordings", {}
    folder.mkdir(parents=True, exist_ok=True)
    for name, days in (("old", 60), ("new", 1)):
        path = folder / f"{name}-dictation.wav"
        _write_wav(path, 2)
        made[name] = first.store.save(
            mode="dictation",
            text=f"The {name} one.",
            audio_path=path,
            note_path=None,
            metadata={},
            created_at=datetime.now().astimezone() - timedelta(days=days),
        )
    (tmp_path / "ana").rename(tmp_path / "ana.lima")
    moved = service(tmp_path / "ana.lima", monkeypatch)
    here = tmp_path / "ana.lima/data/talkies/recordings"
    assert [path.name for path in here.glob("*.wav")] == ["new-dictation.wav"]
    assert moved.store.get(made["new"])["audio_path"] == str(here / "new-dictation.wav")
    assert moved.store.get(made["old"])["audio_path"] is None
    assert [row["status"] for row in moved.store.recent()] == ["saved", "saved"]


@pytest.mark.parametrize("mode", ["dictation", "meeting", "note"])
def test_blank_result_preserves_long_recording_even_with_retention_off(
    tmp_path, monkeypatch, mode, caplog
):
    instance = service(tmp_path, monkeypatch)
    setattr(instance.config.behavior, f"keep_{mode}_audio", False)
    instance.transcriber = SilentTranscriber()
    instance.handle({"command": "start", "mode": mode})
    path = instance.active.path
    _write_wav(path, 180)
    response = instance.handle({"command": "stop"})
    assert response["status"] == "failed" and not response["ok"]
    row = instance.store.get(response["transcript_id"])
    assert row["status"] == "failed" and row["duration_seconds"] == 180
    assert Path(row["audio_path"]) == path and path.exists()
    assert "No speech" in json.loads(row["metadata_json"])["error"]
    assert "Audio saved" in caplog.text
    assert not instance.store.recover_orphaned_audio(path.parent)
    assert not instance.injector.value
    instance.transcriber = FakeTranscriber()
    retry = instance.handle({"command": "retry_transcript", "transcript_id": row["id"]})
    assert retry["ok"] and retry["item"]["status"] == "saved"
    assert retry["item"]["text"] and "error" not in json.loads(retry["item"]["metadata_json"])
    assert len(instance.store.search()) == 1 and not instance.injector.value


@pytest.mark.parametrize("stage", ["stop", "normalize", "note", "database"])
def test_failure_after_capture_registers_one_retryable_meeting(tmp_path, monkeypatch, stage):
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "meeting"})
    instance.handle({"command": "set_private", "private": True})
    instance.handle({"command": "meeting_notes", "text": "my reminder"})
    path = instance.active.path
    _write_wav(path, 3)

    def fail(*args, **kwargs):
        raise RuntimeError("test failure")

    if stage == "stop":
        monkeypatch.setattr(instance.recorder, "stop", fail)
    elif stage == "database":
        save = instance.store.save

        def once(**kwargs):
            monkeypatch.setattr(instance.store, "save", save)
            fail()

        monkeypatch.setattr(instance.store, "save", once)
    else:
        monkeypatch.setattr(
            "talkies.daemon." + ("write_note" if stage == "note" else "normalize_text"), fail
        )
    response = instance.handle({"command": "stop"})
    assert not response["ok"]
    assert instance.active is None and instance._finishing == []
    (row,) = instance.store.search()
    assert row["status"] == "failed" and Path(row["audio_path"]) == path
    assert path.exists() and row["duration_seconds"] == 3
    meta = json.loads(row["metadata_json"])
    assert meta["private"] and meta["notes"] == "my reminder" and meta["error"]
    assert not instance.store.recover_orphaned_audio(path.parent)


def test_empty_retry_does_not_erase_prior_transcript(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    key = instance.handle({"command": "stop"})["transcript_id"]
    before = instance.store.get(key)
    instance.transcriber = SilentTranscriber()
    response = instance.handle({"command": "retry_transcript", "transcript_id": key})
    assert not response["ok"]
    assert instance.store.get(key) == before


def test_capture_diagnostics_link_stages_without_dictation_content(tmp_path, monkeypatch, caplog):
    instance = service(tmp_path, monkeypatch)
    caplog.set_level("INFO", logger="talkies.daemon")
    instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    active = instance.active
    _write_mono(active.path, 65, 1000)
    instance.check_recording(now=active.started_at.timestamp() + 65)
    instance.check_recording(now=active.started_at.timestamp() + 66)
    result = instance.handle({"command": "stop", "source": "hotkey"})
    assert result["ok"]
    log = caplog.text
    capture = active.started_at.strftime("%H%M%S%f")
    assert log.count(f"Capture progress id={capture}") == 1
    assert f"Capture started id={capture}" in log and "hands_free=True" in log
    assert f"Capture stopped id={capture}" in log and "audio_s=65.0" in log
    assert f"Capture saved id={capture} history={result['transcript_id']}" in log
    assert "raw_words=4" in log and "cleaned_words=2" in log and "source=hotkey" in log
    assert "hello" not in log and "world" not in log and str(active.path) not in log


def test_failed_capture_diagnostics_preserve_location_not_exception_content(
    tmp_path, monkeypatch, caplog
):
    instance = service(tmp_path, monkeypatch)

    def fail(path):
        raise RuntimeError("sensitive error detail")

    monkeypatch.setattr(instance.transcriber, "transcribe", fail)
    instance.handle({"command": "start", "mode": "dictation"})
    _write_mono(instance.active.path, 3, 900)
    result = instance.handle({"command": "stop"})
    assert not result["ok"]
    assert "test_service.py:fail:" in caplog.text
    assert "sensitive error detail" not in caplog.text
    assert "reason=transcription_error" in caplog.text and "signal=present" in caplog.text
    assert instance.store.recovery_counts()["error"] == 1


def test_empty_capture_does_not_offer_retry(tmp_path, monkeypatch, caplog):
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    _write_wav(instance.active.path, 0)
    result = instance.handle({"command": "stop"})
    assert not result["ok"] and "reason=empty_capture" in caplog.text
    assert instance.store.recovery_counts()["all"] == 0


def test_sound_but_no_text_can_retry_and_keep_original_failure(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SilentTranscriber()
    instance.handle({"command": "start", "mode": "dictation"})
    _write_mono(instance.active.path, 2, 900)
    result = instance.handle({"command": "stop"})
    key = result["transcript_id"]
    (row,) = instance.store.search(recovery="signal")
    assert row["id"] == key
    health = json.loads(row["metadata_json"])["recovery"]
    assert health["reason"] == "no_output" and health["raw_words"] == 0
    assert health["audio_seconds"] == 2 and health["signal"] == "present"
    assert not instance.handle({"command": "retry_transcript", "transcript_id": key})["ok"]
    assert Path(row["audio_path"]).exists() and instance.store.recovery_counts()["signal"] == 1
    instance.transcriber = FakeTranscriber()
    assert instance.handle({"command": "retry_transcript", "transcript_id": key})["ok"]
    assert not instance.store.recovery_counts()["all"]


def test_long_session_without_frames_shows_up_without_phantom_retry(tmp_path, monkeypatch):
    from datetime import timedelta

    instance = service(tmp_path, monkeypatch)
    instance.recorder = EmptyRecorder()
    instance.handle({"command": "start", "mode": "meeting"})
    instance.active.started_at -= timedelta(seconds=185)
    instance.active.notes = "typed during the meeting"
    instance.active.private = True
    result = instance.handle({"command": "stop"})
    assert not result["ok"]
    (row,) = instance.store.search(recovery="empty")
    assert row["id"] == result["transcript_id"] and row["audio_path"] is None
    meta = json.loads(row["metadata_json"])
    assert meta["recovery"]["wall_seconds"] >= 185
    assert meta["recovery"]["audio_seconds"] == 0
    assert meta["private"] and meta["notes"] == "typed during the meeting"
    assert instance.store.recovery_counts()["all"] == 0


def test_stale_zero_length_header_does_not_destroy_pcm(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SilentTranscriber()
    instance.handle({"command": "start", "mode": "dictation"})
    path = instance.active.path
    _write_mono(path, 3, 1000)
    with path.open("r+b") as stream:
        stream.seek(40)
        stream.write(bytes(4))
    before = path.read_bytes()
    result = instance.handle({"command": "stop"})
    assert not result["ok"] and path.read_bytes() == before
    assert instance.store.recovery_counts()["error"] == 1


def test_only_the_live_display_leases_uncommitted_meeting_captions(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.live import PREVIEW_POLL_SECONDS, Segment

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    live = instance.active.live
    assert live.poll_seconds == PREVIEW_POLL_SECONDS
    assert live.preview_status()["enabled"]
    command = {"command": "live_transcript"}
    stable = instance.handle(command)
    assert "partial_segments" not in stable
    assert not live.preview_status()["display_active"]
    draft = Segment(6.0, 7.1, "provisional", "them", "them-2", (6.0,))
    monkeypatch.setattr(live, "display_segments", lambda: (live.segments(), [draft]))
    display = {**command, "include_partial": True}
    result = instance.handle(display)
    assert result["partial_segments"] == [
        {"start": 6.0, "end": 7.1, "text": "provisional", "speaker": "them"}
    ]
    for field in ("text", "segments", "segment_count"):
        assert result[field] == stable[field]
    for extra in ({"since_seconds": 5}, {"after_segment": 0}, {"include_partial": "false"}):
        assert "partial_segments" not in instance.handle({**display, **extra})


def test_meeting_retry_leaves_weak_or_tied_voice_matches_unassigned() -> None:
    from talkies.daemon import _carry_voices

    segment = {"start": 0, "end": 5, "speaker": "them", "text": "hello"}
    old = {**segment, "voice": "them-1"}
    assert _carry_voices([segment], [{**old, "end": 0.01}]) == [segment]
    assert _carry_voices([segment], [old, {**old, "voice": "them-2"}]) == [segment]
    assert _carry_voices([segment], [old]) == [old]


@pytest.mark.parametrize(
    ("app", "record"),
    [("Zoom", True), ("Google Meet", True), ("Slack", False), ("FaceTime", False)],
)
def test_zoom_meet_limits_automatic_recording_to_selected_apps(
    tmp_path: Path, monkeypatch, app, record
) -> None:
    from talkies.meetings import MeetingSignal

    states = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance, sense = _detecting(tmp_path, monkeypatch, "zoom_meet")
    sense.signal = MeetingSignal(app, "example", 10)
    instance.check_meetings()
    if record:
        assert instance.active and instance.active.mode == "meeting"
        sense.on = False
        instance.check_meetings()
        instance.check_meetings()
        assert instance.active is None
        assert eventually(lambda: instance.store.search(mode="meeting"))
    else:
        assert instance.active is None
        assert states[-1]["action"] == "record_meeting"


def test_auto_offers_a_facetime_call_and_records_the_others(tmp_path: Path, monkeypatch) -> None:
    from talkies.meetings import MeetingSignal

    states = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    sense.signal = MeetingSignal("FaceTime", "com.apple.avconferenced", 780)
    instance.check_meetings()
    assert instance.active is None  # a call from family is not recorded unasked
    assert states[-1]["message"] == "FaceTime call"
    assert states[-1]["action"] == "record_meeting"
    instance.start("meeting")
    assert instance.active.mode == "meeting"  # asked for: recorded like any other


def test_switching_to_zoom_meet_drops_a_pending_unrelated_call(tmp_path, monkeypatch):
    from talkies.meetings import MeetingSignal

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance, sense = _detecting(tmp_path, monkeypatch, "auto")
    sense.signal = MeetingSignal("Slack", "slack", 10)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.check_meetings()
    assert instance._auto_start_pending
    assert instance.set_option("meeting_detection", "zoom_meet")["ok"]
    assert not instance._auto_start_pending
    instance.handle({"command": "stop"})
    instance.check_meetings()
    assert instance.active is None


def test_remote_silence_is_visible_and_clears_without_a_false_failure(
    tmp_path, monkeypatch, caplog
):
    notes = []
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    # After it: the service made for a test has a notify of its own.
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: notes.append(title))
    active = instance.active
    active.silent_noticed = True  # the file stands still here, which is another notice
    live = active.live
    silent = [True]
    monkeypatch.setattr(live, "remote_silent", lambda: silent[0])
    for _ in range(2):
        instance.check_recording(now=active.started_at.timestamp() + 1)
    assert instance.live_transcript(include_partial=True)["remote_silent"]
    assert active.warning == "Only mic audio"
    assert not active.call_lost_noticed
    assert "remote_silent=True" in caplog.text
    silent[0] = False
    instance.check_recording(now=active.started_at.timestamp() + 2)
    assert not instance.live_transcript(include_partial=True).get("remote_silent")
    assert active.warning is None
    assert not notes
    # A call that works is never silent for long: after 30 s it is said, once.
    silent[0], seconds = True, [29.0]
    monkeypatch.setattr(live, "remote_silent_seconds", lambda: seconds[0])
    instance.check_recording(now=active.started_at.timestamp() + 40)
    assert not notes
    for seconds[0] in (31.0, 90.0):
        instance.check_recording(now=active.started_at.timestamp() + 60 + seconds[0])
    assert notes == ["No sound from the call"]
