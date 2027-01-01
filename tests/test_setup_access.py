"""Permission requests belong to a deliberate, authenticated setup action."""

from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest
from test_dashboard import TOKEN, _send_json
from test_service import service

from talkies import daemon, macos, window_home
from talkies.dashboard import start_dashboard


@pytest.mark.parametrize("key", ["input_monitoring", "accessibility"])
def test_setup_requests_only_the_selected_mac_permission(tmp_path, monkeypatch, key):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "IS_MACOS", True)
    requested = Mock()
    monkeypatch.setattr(macos, "request_permission", requested)
    monkeypatch.setattr(instance.first_run, "status", lambda: {"ok": True, "access": []})

    assert instance.handle({"command": "setup_access", "key": key}) == {
        "ok": True,
        "access": [],
    }
    requested.assert_called_once_with(key)


@pytest.mark.parametrize("key", [None, "microphone", "screen", "", [], {"key": "accessibility"}])
def test_setup_rejects_permissions_outside_the_keyboard_step(tmp_path, monkeypatch, key):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "IS_MACOS", True)
    requested = Mock()
    monkeypatch.setattr(macos, "request_permission", requested)

    answer = instance.handle({"command": "setup_access", "key": key})
    assert answer["ok"] is False
    assert "Choose Input Monitoring or Accessibility" in answer["error"]
    requested.assert_not_called()


def test_setup_refuses_mac_permission_requests_on_other_desktops(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "IS_MACOS", False)
    requested = Mock()
    monkeypatch.setattr(macos, "request_permission", requested)

    answer = instance.handle({"command": "setup_access", "key": "accessibility"})
    assert answer["ok"] is False and "macOS" in answer["error"]
    requested.assert_not_called()


def test_permission_buttons_require_the_window_key_and_filter_the_payload(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(window_home, "IS_MACOS", True)
    requested = Mock()
    monkeypatch.setattr(macos, "request_permission", requested)
    monkeypatch.setattr(instance.first_run, "status", lambda: {"ok": True})
    handled = Mock(wraps=instance.handle)
    monkeypatch.setattr(instance, "handle", handled)
    window = start_dashboard(instance, port=0, token=TOKEN)
    try:
        url = f"{window.url}api/setup/access"
        with pytest.raises(HTTPError) as denied:
            _send_json(url, "POST", {"key": "accessibility"}, {"X-Talkies-Token": "wrong"})
        assert denied.value.code in (401, 403)
        requested.assert_not_called()
        assert _send_json(url, "POST", {"key": "accessibility", "meter": True}) == {"ok": True}
        requested.assert_called_once_with("accessibility")
        handled.assert_called_once_with({"command": "setup_access", "key": "accessibility"})
        with pytest.raises(HTTPError) as invalid:
            _send_json(url, "POST", {"key": "microphone"})
        assert invalid.value.code == 400
        assert requested.call_count == 1
    finally:
        window.shutdown()


def test_startup_checks_permissions_without_requesting_them(tmp_path, monkeypatch):
    """Run the startup sequence with inactive socket, threads and desktop helpers."""
    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = SimpleNamespace(
        config=SimpleNamespace(
            behavior=SimpleNamespace(screen_ocr=False, sound_cues=False, spoken_cues=False)
        ),
        speakers=SimpleNamespace(restore=Mock()),
        recover_interrupted_voices=lambda: 0,
        warm_model_in_background=Mock(),
        recording_inbox=Mock(),
    )
    instance.dashboard = None
    instance.key_watch = Mock()
    for name in (
        "_signal",
        "_pill_action",
        "_watch_meetings",
        "_watch_calendar",
        "_watch_shared_words",
        "_hold_hotkey_changed",
        "_open_dashboard",
        "_serve_requests",
        "_wind_up",
    ):
        setattr(instance, name, Mock())
    path = tmp_path / "service.sock"
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    monkeypatch.setattr(daemon, "secure_user_dirs", Mock())
    monkeypatch.setattr(daemon, "socket_path", lambda: path)
    monkeypatch.setattr(daemon, "dashboard_token_path", lambda: tmp_path / "token")
    monkeypatch.setattr(daemon, "dashboard_port_path", lambda: tmp_path / "port")
    monkeypatch.setattr(daemon, "start_overlay", Mock())
    monkeypatch.setattr(daemon.os, "umask", Mock())
    monkeypatch.setattr(daemon.os, "chmod", Mock())
    monkeypatch.setattr(daemon.signal, "signal", Mock())
    monkeypatch.setattr(daemon.socket, "socket", Mock())
    monkeypatch.setattr(daemon.threading, "Thread", Mock())
    monkeypatch.setattr(daemon.outbound, "begin", Mock())
    monkeypatch.setattr(daemon.macos_window, "wanted", lambda: False)
    monkeypatch.setattr(daemon.shell_command, "refresh", Mock())

    instance.serve()

    instance._hold_hotkey_changed.assert_called_once_with(True, ask=False)
    instance._open_dashboard.assert_called_once_with()
    instance.service.listen_again()
    assert instance._hold_hotkey_changed.call_count == 2
    assert instance._hold_hotkey_changed.call_args.kwargs == {"ask": False}


def test_intentionally_enabling_the_talk_key_can_still_request_access():
    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = SimpleNamespace(hotkeys=None)
    instance.hotkeys = None
    instance._create_hotkey_listener = Mock(return_value=None)

    instance._hold_hotkey_changed(True)

    instance._create_hotkey_listener.assert_called_once_with(ask=True)
