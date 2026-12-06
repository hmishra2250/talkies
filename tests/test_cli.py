import pytest

from talkies import cli

URL = "http://127.0.0.1:8765/"


@pytest.fixture
def linux(monkeypatch) -> None:
    monkeypatch.setattr(cli, "IS_MACOS", False)


def _fake_which(available: set[str]):
    return lambda name: f"/usr/bin/{name}" if name in available else None


@pytest.mark.usefixtures("linux")
def test_open_dashboard_uses_chromium_app_window(monkeypatch) -> None:
    launched: list[list[str]] = []
    monkeypatch.setattr(cli, "_default_browser", lambda: "chromium_chromium.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"chromium", "xdg-open"}))
    monkeypatch.setattr(cli, "_launch", lambda command: launched.append(command) or True)

    assert cli.open_dashboard(URL)
    assert launched == [["/usr/bin/chromium", f"--app={URL}"]]


@pytest.mark.usefixtures("linux")
def test_open_dashboard_falls_back_to_xdg_open(monkeypatch) -> None:
    ran: list[list[str]] = []

    class Result:
        returncode = 0

    monkeypatch.setattr(cli, "_default_browser", lambda: "firefox.desktop")
    monkeypatch.setattr(cli.shutil, "which", _fake_which({"xdg-open"}))
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **_: ran.append(command) or Result())

    assert cli.open_dashboard(URL)
    assert ran == [["xdg-open", URL]]


@pytest.mark.usefixtures("linux")
def test_open_dashboard_reports_failure(monkeypatch) -> None:
    monkeypatch.setattr(cli, "_default_browser", lambda: "")
    monkeypatch.setattr(cli.shutil, "which", _fake_which(set()))
    monkeypatch.setattr(cli.webbrowser, "open", lambda _url: False)

    assert not cli.open_dashboard(URL)
