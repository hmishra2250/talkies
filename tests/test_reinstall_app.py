"""A reinstalled Mac app must be searchable and open a window when launched explicitly."""

import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from talkies import companion, macos_app, macos_bundle, window_home


@pytest.mark.parametrize(
    ("background", "explicit", "shown"),
    [(False, False, True), (True, False, False), (True, True, True)],
)
def test_cold_launch_opens_window_except_login_or_background(
    monkeypatch, background, explicit, shown
):
    from talkies import config

    monkeypatch.setattr(macos_app, "acquire_single_instance", lambda: object())
    monkeypatch.setattr(macos_app, "DaemonSupervisor", Mock())
    monkeypatch.setattr(macos_app, "AppCore", Mock())
    monkeypatch.setattr(macos_app, "_configure_logging", Mock())
    monkeypatch.setattr(macos_app, "daemon_command", lambda: [])
    monkeypatch.setattr(macos_app.os, "umask", Mock())
    monkeypatch.setattr(config, "secure_user_dirs", Mock())
    monkeypatch.setattr(config, "ensure_user_dirs", Mock())
    monkeypatch.delenv("TALKIES_APP_BUNDLE", raising=False)
    ui = Mock(return_value=0)
    monkeypatch.setattr(macos_app, "_define_ui", lambda: ui)
    macos_app.run_app(show_window=explicit, background=background)
    assert ui.call_args.kwargs["show_window"] is shown


def test_reinstall_matches_signature_but_still_refreshes_discovery(tmp_path, monkeypatch):
    app = tmp_path / "Talkies.app"
    app.mkdir()
    monkeypatch.setattr(macos_bundle, "_existing_fingerprint", lambda a: "same")
    monkeypatch.setattr(macos_bundle, "fingerprint", lambda *args: "same")
    monkeypatch.setattr(macos_bundle, "_signature_valid", lambda a: True)
    refresh = Mock()
    monkeypatch.setattr(macos_bundle, "register_app", refresh)
    macos_bundle.build_app(app, python="/a", register=False)
    refresh.assert_not_called()
    macos_bundle.build_app(app, python="/a")
    refresh.assert_called_once_with(app)
    assert list(app.iterdir()) == []


@pytest.mark.parametrize(
    "failure", [None, FileNotFoundError(), subprocess.TimeoutExpired("test", 3)]
)
def test_discovery_is_best_effort_and_only_for_the_given_app(tmp_path, monkeypatch, failure):
    app = tmp_path / "Name with spaces.app"
    run = Mock(side_effect=failure)
    monkeypatch.setattr(macos_bundle.subprocess, "run", run)
    macos_bundle.register_app(app)
    commands = [call.args[0] for call in run.call_args_list]
    assert len(commands) == 2
    assert commands[0][0].endswith("/lsregister") and commands[0][1:] == ["-f", str(app)]
    assert commands[1] == ["/usr/bin/mdimport", "-i", str(app)]
    assert all(call.kwargs.get("timeout") for call in run.call_args_list)


def test_reveal_only_the_launching_bundle_and_never_a_path_from_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(window_home, "IS_MACOS", True)
    monkeypatch.setattr(macos_bundle, "running_bundle", lambda: None)
    show = Mock()
    monkeypatch.setattr(companion, "show_file", show)
    service = SimpleNamespace(first_run=SimpleNamespace(status=lambda: {"ok": True}))
    monkeypatch.delenv("TALKIES_APP_BUNDLE", raising=False)
    assert not window_home._setup_status(service, {}).get("can_reveal_app")
    reveal = window_home.COMMANDS["setup_reveal_app"]
    with pytest.raises(ValueError):
        reveal(service, {"path": "/tmp"})
    show.assert_not_called()
    app = tmp_path / "Active" / "Talkies.app"
    binary = app / "Contents/MacOS/Talkies"
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setenv("TALKIES_APP_BUNDLE", str(app))
    assert window_home._setup_status(service, {})["can_reveal_app"]
    assert reveal(service, {"path": "/tmp"}) == {"ok": True}
    show.assert_called_once_with(app)
    monkeypatch.setattr(window_home, "IS_MACOS", False)
    with pytest.raises(ValueError):
        reveal(service, {})
    assert show.call_count == 1


def test_first_open_refreshes_only_an_unindexed_installed_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(macos_bundle.Path, "home", lambda: tmp_path)
    lookup = Mock(return_value=SimpleNamespace(returncode=0, stdout=macos_bundle.BUNDLE_ID))
    register = Mock()
    monkeypatch.setattr(macos_bundle.subprocess, "run", lookup)
    monkeypatch.setattr(macos_bundle, "register_app", register)
    macos_bundle.refresh_discovery(tmp_path / "Backups" / "Talkies.app")
    lookup.assert_not_called()
    app = tmp_path / "Applications" / "Talkies.app"
    macos_bundle.refresh_discovery(app)
    register.assert_not_called()
    lookup.return_value = SimpleNamespace(returncode=0, stdout="(null)")
    macos_bundle.refresh_discovery(app)
    register.assert_called_once_with(app)
    assert lookup.call_args.args[0][-1] == str(app)
