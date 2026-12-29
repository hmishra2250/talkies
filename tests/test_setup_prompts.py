"""Explicit prompt previews reserve playback without opening or queuing a recording."""

import threading
from urllib.error import HTTPError

import pytest
from test_first_run import FakeSource, until
from test_service import service

from talkies import first_run, sound_check
from talkies.mic_meter import MicMeter


def preview_service(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(first_run, "can_play", lambda: True)
    return instance


def test_preview_plays_only_bundled_phrases_without_recording_or_saving(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)
    played = []
    monkeypatch.setattr(instance.speakers, "meeting_prompt", played.append)

    def unexpected(*_args, **_kwargs):
        pytest.fail("Preview opened a recording input")

    monkeypatch.setattr(instance.recorder, "start", unexpected)
    monkeypatch.setattr(instance.first_run.meter, "read", unexpected)
    monkeypatch.setattr(instance.sound_check, "start", unexpected)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert instance.handle({"command": "setup_prompts", "path": "/other.wav"}) == {"ok": True}
    assert played == ["starting", "stopped"]
    assert not instance.first_run.previewing
    assert instance.active is None
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_preview_refuses_new_recordings_and_checks_without_queuing_them(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)
    playing, release = threading.Event(), threading.Event()
    answers = []

    def play(_word):
        playing.set()
        assert release.wait(4)

    monkeypatch.setattr(instance.speakers, "meeting_prompt", play)
    preview = threading.Thread(
        target=lambda: answers.append(instance.handle({"command": "setup_prompts"}))
    )
    preview.start()
    try:
        assert playing.wait(2)
        for command in ("setup_prompts", "start", "record_note"):
            answer = instance.handle({"command": command, "mode": "dictation"})
            assert not answer["ok"] and "playing" in answer["error"]
        assert not instance.handle({"command": "meeting_sound_check", "action": "start"})["ok"]
        assert instance.first_run.live(meter=True, key=False)["meter"]["state"] == "busy"
        assert not instance.first_run.meter.running and not instance.sound_check.running
        assert instance.active is None
    finally:
        release.set()
        preview.join(4)
    assert not preview.is_alive() and answers == [{"ok": True}]
    assert instance.active is None
    instance.start("dictation")
    instance.stop(cancelled=True)


def test_recording_and_active_checks_refuse_preview(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)
    played = []
    monkeypatch.setattr(instance.speakers, "meeting_prompt", played.append)
    instance.start("dictation")
    try:
        assert not instance.handle({"command": "setup_prompts"})["ok"]
    finally:
        instance.stop(cancelled=True)
    source = FakeSource()
    monkeypatch.setattr(instance.first_run.meter, "_open", lambda _device: source)
    try:
        until(lambda: instance.first_run.live(meter=True, key=False)["meter"]["heard"])
        assert not instance.handle({"command": "setup_prompts"})["ok"]
    finally:
        instance.first_run.meter.stop()
        assert source.closed.wait(2)
    monkeypatch.setattr(instance.sound_check, "_state", "checking")
    assert not instance.handle({"command": "setup_prompts"})["ok"]
    assert played == []


def test_preview_recovers_after_playback_failure_and_rejects_missing_player(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)

    def fail(_word):
        raise RuntimeError("Playback failed")

    monkeypatch.setattr(instance.speakers, "meeting_prompt", fail)
    assert instance.handle({"command": "setup_prompts"}) == {
        "ok": False,
        "error": "Playback failed",
    }
    assert not instance.first_run.previewing
    monkeypatch.setattr(first_run, "can_play", lambda: False)
    assert "player" in instance.handle({"command": "setup_prompts"})["error"]


@pytest.mark.parametrize("kind", ["setup", "meeting"])
def test_preview_waits_for_a_stopped_meter_to_finish_closing(tmp_path, monkeypatch, kind):
    instance = preview_service(tmp_path, monkeypatch)
    closing, release = threading.Event(), threading.Event()
    played = []

    class SlowClose(FakeSource):
        def close(self):
            closing.set()
            assert release.wait(4)
            super().close()

    source = SlowClose()
    meter = instance.first_run.meter if kind == "setup" else MicMeter(lambda _device: source)
    monkeypatch.setattr(meter, "_open", lambda _device: source)
    monkeypatch.setattr(instance.speakers, "meeting_prompt", played.append)
    until(lambda: meter.read("test")["heard"])
    meter.stop()
    if kind == "meeting":
        instance.sound_check._meters = {"call": meter}
        # Simulate starting another check while the first source is still closing.
        instance.sound_check._closing = [meter]
        instance.sound_check._meters = {}
    try:
        assert closing.wait(2)
        assert not instance.handle({"command": "setup_prompts"})["ok"]
        assert played == []
    finally:
        release.set()
        until(lambda: not meter.in_use)
    assert instance.handle({"command": "setup_prompts"}) == {"ok": True}
    assert played == ["starting", "stopped"]


def test_preview_waits_for_a_stopped_checks_delayed_opener_and_close(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)
    opening, opened, closing = threading.Event(), threading.Event(), threading.Event()
    release_open, release_close = threading.Event(), threading.Event()
    played = []

    class SlowClose(FakeSource):
        def close(self):
            closing.set()
            assert release_close.wait(4)
            super().close()

    source = SlowClose()

    def open_microphone(_device, _config):
        opening.set()
        assert release_open.wait(4)
        opened.set()
        return source

    monkeypatch.setattr(sound_check, "_open_input", open_microphone)
    monkeypatch.setattr(instance.sound_check, "_open_call", lambda *_args: FakeSource())
    monkeypatch.setattr(instance.speakers, "meeting_prompt", played.append)
    try:
        # Starting, polling and stopping return while permission is still unanswered.
        token = instance.sound_check.start()["id"]
        assert opening.wait(2)
        assert instance.sound_check.read(token)["state"] == "checking"
        workers = [meter._run.thread for meter in instance.sound_check._meters.values()]
        assert instance.sound_check.stop(token)["state"] == "stopped"
        # A nested asynchronous opener lets its meter worker exit early. Give those workers
        # time to finish, then check that the underlying input still prevents playback.
        for worker in workers:
            worker.join(0.5)
        assert not opened.is_set()
        assert not instance.handle({"command": "setup_prompts"})["ok"]
        assert played == []
        release_open.set()
        assert closing.wait(2)
        assert not source.closed.is_set()
        assert not instance.handle({"command": "setup_prompts"})["ok"]
        assert played == []
    finally:
        release_open.set()
        release_close.set()
        instance.sound_check.stop()
        assert source.closed.wait(2)
    until(lambda: not instance.sound_check.running)
    assert instance.handle({"command": "setup_prompts"}) == {"ok": True}
    assert played == ["starting", "stopped"]


def test_preview_refuses_a_recording_still_starting(tmp_path, monkeypatch):
    instance = preview_service(tmp_path, monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def busy():
        with instance._capture_lock:
            entered.set()
            assert release.wait(4)

    thread = threading.Thread(target=busy)
    thread.start()
    try:
        assert entered.wait(2)
        assert "starting or stopping" in instance.handle({"command": "setup_prompts"})["error"]
        assert not instance.first_run.previewing
    finally:
        release.set()
        thread.join(4)


def test_preview_endpoint_requires_the_dashboard_key_and_ignores_payload_paths(
    tmp_path, monkeypatch
):
    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    instance = preview_service(tmp_path, monkeypatch)
    played = []
    monkeypatch.setattr(instance.speakers, "meeting_prompt", played.append)
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:
        with pytest.raises(HTTPError) as refused:
            _send_json(f"{window.url}api/setup/prompts", "POST", {}, {"X-Talkies-Token": "wrong"})
        assert refused.value.code in (401, 403) and played == []
        assert _send_json(
            f"{window.url}api/setup/prompts", "POST", {"path": "/private.wav", "mode": "note"}
        ) == {"ok": True}
        assert played == ["starting", "stopped"]
    finally:
        window.shutdown()


@pytest.mark.parametrize("mode", ["dictation", "note", "meeting"])
def test_tone_preview_never_overlaps_a_recording(tmp_path, monkeypatch, mode):
    instance = preview_service(tmp_path, monkeypatch)
    instance.start(mode)
    assert "Finish the recording" in instance.handle({"command": "setup_tones"})["error"]
    instance.stop(cancelled=True)


def test_tone_preview_reserves_capture_until_playback_really_finishes(tmp_path, monkeypatch):
    from concurrent.futures import Future

    instance = preview_service(tmp_path, monkeypatch)
    pending = Future()
    entered = threading.Event()
    answers = []

    def sample():
        entered.set()
        return pending

    monkeypatch.setattr(instance.speakers, "preview_tones", sample)
    worker = threading.Thread(
        target=lambda: answers.append(instance.handle({"command": "setup_tones"}))
    )
    worker.start()
    try:
        assert entered.wait(2)
        assert instance.first_run.previewing and instance.active is None
        for command in ("start", "record_note", "setup_prompts", "setup_tones"):
            answer = instance.handle({"command": command})
            assert not answer["ok"] and "playing" in answer["error"]
        assert not instance.first_run.meter.in_use
        pending.set_result(None)
        worker.join(3)
        assert answers == [{"ok": True}] and not instance.first_run.previewing
        assert instance.active is None
    finally:
        if not pending.done():
            pending.set_result(None)
        worker.join(3)


def test_failed_tone_preview_clears_reservation_and_surfaces_playback_error(tmp_path, monkeypatch):
    from concurrent.futures import Future

    instance = preview_service(tmp_path, monkeypatch)
    pending = Future()
    pending.set_exception(OSError("Output is unavailable"))
    monkeypatch.setattr(instance.speakers, "preview_tones", lambda: pending)
    answer = instance.handle({"command": "setup_tones"})
    assert not answer["ok"] and "Output is unavailable" in answer["error"]
    assert not instance.first_run.previewing and instance.active is None


def test_tone_endpoint_requires_dashboard_key_and_only_plays_fixed_pair(tmp_path, monkeypatch):
    from concurrent.futures import Future

    from test_dashboard import TOKEN, _send_json

    from talkies.dashboard import start_dashboard

    instance = preview_service(tmp_path, monkeypatch)
    played = []

    def play():
        played.append("pair")
        done = Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(instance.speakers, "preview_tones", play)
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:
        with pytest.raises(HTTPError) as refused:
            _send_json(f"{window.url}api/setup/tones", "POST", {}, {"X-Talkies-Token": "wrong"})
        assert refused.value.code in (401, 403) and played == []
        assert _send_json(f"{window.url}api/setup/tones", "POST", {"path": "/private.wav"}) == {
            "ok": True
        }
        assert played == ["pair"] and instance.active is None
    finally:
        window.shutdown()
