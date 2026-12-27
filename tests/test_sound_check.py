"""The meeting precheck measures two real capture sources without creating a recording."""

from __future__ import annotations

import threading
import time

import pytest
from test_first_run import FakeSource, tone, until
from test_service import service

from talkies import sound_check, window_home
from talkies.audio import SYSTEM_AUDIO_PIPE, AudioRecorder


def checks(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "_recording_microphone", lambda: "headset")
    opened = {}

    def open_source(device, _config):
        opened[device] = FakeSource(tone(0.05, 8000 if device == "headset" else 0))
        return opened[device]

    monkeypatch.setattr(sound_check, "open_microphone", open_source)
    monkeypatch.setattr(AudioRecorder, "_speaker_side", lambda *_: ("call.monitor", None))
    return instance, opened


def test_the_check_is_explicit_and_measures_each_input_without_a_file(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    assert not opened
    before = set(tmp_path.rglob("*"))
    started = instance.handle({"command": "meeting_sound_check", "action": "start"})
    token = started["id"]
    reading = until(
        lambda: (
            value if (value := instance.sound_check.read(token))["microphone"]["heard"] else None
        )
    )
    assert reading["state"] == "checking"
    assert reading["microphone"]["source"] == "headset"
    assert reading["microphone"]["level"] > 0
    assert reading["call"]["level"] == 0
    assert reading["call"]["source"] == "call.monitor"
    assert instance.active is None
    instance.sound_check.stop()
    assert all(source.closed.wait(2) for source in opened.values())
    assert set(tmp_path.rglob("*")) == before


def test_late_reads_do_not_restart_a_stopped_check(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    token = instance.sound_check.start()["id"]
    until(lambda: len(opened) == 2)
    instance.sound_check.stop(token)
    assert instance.sound_check.read(token)["state"] == "stopped"
    assert all(source.closed.wait(2) for source in opened.values())
    assert not any(meter.running for meter in instance.sound_check._meters.values())


def test_a_late_stop_does_not_end_a_new_check(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)
    first = instance.sound_check.start()["id"]
    second = instance.sound_check.start()["id"]
    try:
        instance.sound_check.stop(first)
        assert instance.sound_check.read(first)["state"] == "stopped"
        assert instance.sound_check.read(second)["state"] == "checking"
        assert first != second
    finally:
        instance.sound_check.stop()


def test_inputs_close_when_the_check_expires_or_stops_being_watched(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    now = [100.0]
    instance.sound_check = sound_check.SoundCheck(instance, clock=lambda: now[0])
    for gap, state in [(2, "stopped"), (sound_check.SECONDS + 1, "finished")]:
        token = instance.sound_check.start()["id"]
        until(lambda: len(opened) == 2)
        now[0] += gap
        assert instance.sound_check.read(token)["state"] == state
        assert all(source.closed.wait(2) for source in opened.values())
        opened.clear()


def test_the_deadline_closes_inputs_even_if_no_more_requests_arrive(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    monkeypatch.setattr(sound_check, "SECONDS", 0.2)
    token = instance.sound_check.start()["id"]
    until(lambda: len(opened) == 2)
    assert all(source.closed.wait(2) for source in opened.values())
    assert instance.sound_check.read(token)["state"] == "finished"


def test_a_source_still_opening_is_released_when_it_arrives_after_stop(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)
    opening = threading.Event()
    release = threading.Event()
    source = FakeSource()

    def slow(_device, _config):
        opening.set()
        release.wait(2)
        return source

    monkeypatch.setattr(sound_check, "open_microphone", slow)
    token = instance.sound_check.start()["id"]
    assert opening.wait(2)
    instance.sound_check.stop(token)
    time.sleep(0.1)  # the meter has time to close its LateSource
    release.set()
    assert source.closed.wait(2)


def test_source_errors_are_visible_on_the_affected_side(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)

    def fail(_self, _system):
        raise RuntimeError("No speaker monitor source was found")

    monkeypatch.setattr(AudioRecorder, "_speaker_side", fail)
    token = instance.sound_check.start()["id"]
    try:
        reading = until(
            lambda: (
                value
                if (value := instance.sound_check.read(token))["call"]["state"] == "failed"
                else None
            )
        )
        assert "No speaker monitor" in reading["call"]["error"]
        assert reading["microphone"]["state"] != "failed"
    finally:
        instance.sound_check.stop()


@pytest.mark.parametrize("permission", ["denied", "authorized", "unknown", "undetermined"])
def test_native_tap_permission_is_checked_once_and_attached_to_its_meter(
    tmp_path, monkeypatch, permission
):
    instance, _opened = checks(tmp_path, monkeypatch)
    source = FakeSource(tone(0.05, 0))
    probes = []
    monkeypatch.setattr(sound_check, "IS_MACOS", True)
    monkeypatch.setattr(AudioRecorder, "_speaker_side", lambda *_: (SYSTEM_AUDIO_PIPE, object()))
    monkeypatch.setattr(sound_check, "_TapSource", lambda _tap: source)
    monkeypatch.setattr(sound_check.systap, "permission", lambda: probes.append(True) or permission)
    token = instance.sound_check.start()["id"]
    try:
        reading = until(
            lambda: (
                value
                if (value := instance.sound_check.read(token))["call"].get("permission")
                else None
            )
        )
        assert reading["call"]["permission"] == permission
        assert "permission" not in reading["microphone"]
        for _ in range(3):
            assert instance.sound_check.read(token)["call"]["permission"] == permission
        assert probes == [True]
    finally:
        instance.sound_check.stop()
    assert source.closed.wait(2)


@pytest.mark.parametrize("is_mac", [False, True])
def test_monitor_sources_do_not_probe_native_system_audio_permission(tmp_path, monkeypatch, is_mac):
    instance, _opened = checks(tmp_path, monkeypatch)
    monkeypatch.setattr(sound_check, "IS_MACOS", is_mac)
    probes = []
    monkeypatch.setattr(sound_check.systap, "permission", lambda: probes.append(True) or "denied")
    token = instance.sound_check.start()["id"]
    try:
        until(lambda: instance.sound_check.read(token)["call"]["source"] == "call.monitor")
        assert "permission" not in instance.sound_check.read(token)["call"]
        assert probes == []
    finally:
        instance.sound_check.stop()


def test_a_late_permission_result_does_not_replace_a_new_checks_result(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)
    opening, release = threading.Event(), threading.Event()
    first_source, next_source = FakeSource(), FakeSource()
    sources = iter((first_source, next_source))
    probes = []

    def permission():
        probes.append(True)
        if len(probes) == 1:
            opening.set()
            release.wait(2)
            return "denied"
        return "authorized"

    monkeypatch.setattr(sound_check, "IS_MACOS", True)
    monkeypatch.setattr(AudioRecorder, "_speaker_side", lambda *_: (SYSTEM_AUDIO_PIPE, object()))
    monkeypatch.setattr(sound_check, "_TapSource", lambda _tap: next(sources))
    monkeypatch.setattr(sound_check.systap, "permission", permission)
    instance.sound_check.start()
    try:
        assert opening.wait(2)
        token = instance.sound_check.start()["id"]
        until(lambda: instance.sound_check.read(token)["call"].get("permission") == "authorized")
        release.set()
        assert first_source.closed.wait(2)
        assert instance.sound_check.read(token)["call"]["permission"] == "authorized"
    finally:
        release.set()
        instance.sound_check.stop()
    assert next_source.closed.wait(2)


def test_a_failed_permission_probe_releases_the_native_tap(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)
    source = FakeSource()

    def fail():
        raise RuntimeError("Permission could not be checked")

    monkeypatch.setattr(sound_check, "IS_MACOS", True)
    monkeypatch.setattr(AudioRecorder, "_speaker_side", lambda *_: (SYSTEM_AUDIO_PIPE, object()))
    monkeypatch.setattr(sound_check, "_TapSource", lambda _tap: source)
    monkeypatch.setattr(sound_check.systap, "permission", fail)
    token = instance.sound_check.start()["id"]
    try:
        until(lambda: instance.sound_check.read(token)["call"]["state"] == "failed")
        assert source.closed.wait(2)
    finally:
        instance.sound_check.stop()


def test_a_recording_prevents_a_check_and_releases_existing_inputs(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    token = instance.sound_check.start()["id"]
    until(lambda: len(opened) == 2)
    instance.active = object()
    result = sound_check.command(instance, {"action": "start"})
    assert result["ok"] is False
    assert "Finish the recording" in result["error"]
    assert instance.sound_check.read(token)["state"] == "stopped"
    assert all(source.closed.wait(2) for source in opened.values())


def test_check_keeps_the_selected_app_scope(tmp_path, monkeypatch):
    instance, _opened = checks(tmp_path, monkeypatch)
    instance.config.audio.system_audio_app = "us.zoom.xos"
    seen = []

    def selected(recorder, _system):
        seen.append(recorder._system_audio_app)
        return "call.monitor", None

    monkeypatch.setattr(AudioRecorder, "_speaker_side", selected)
    instance.sound_check.start()
    try:
        until(lambda: seen)
        assert seen == ["us.zoom.xos"]
    finally:
        instance.sound_check.stop()


def test_sound_check_route_accepts_only_the_expected_fields():
    assert window_home.WRITES["/api/meeting/sound-check"] == (
        "meeting_sound_check",
        ("action", "id"),
    )
    with pytest.raises(ValueError, match="Choose start"):
        sound_check.command(None, {"action": "record"})


def test_explicit_pyav_on_linux_checks_the_same_device_through_a_bounded_pipe(monkeypatch):
    from talkies.config import AudioConfig

    calls = []
    monkeypatch.setattr(sound_check, "IS_MACOS", False)
    monkeypatch.setattr(sound_check, "recorder_kind", lambda _config: "pyav")
    source = FakeSource()
    monkeypatch.setattr(sound_check, "_FfmpegSource", lambda device: calls.append(device) or source)
    assert sound_check._open_input("chosen.monitor", AudioConfig()) is source
    assert calls == ["chosen.monitor"]


def test_starting_a_real_recording_stops_both_check_inputs(tmp_path, monkeypatch):
    instance, opened = checks(tmp_path, monkeypatch)
    token = instance.sound_check.start()["id"]
    until(lambda: len(opened) == 2)
    try:
        assert instance.handle({"command": "start", "mode": "note"})["ok"]
        assert all(source.closed.wait(2) for source in opened.values())
        assert instance.sound_check.read(token)["state"] == "stopped"
    finally:
        instance.handle({"command": "cancel"})
