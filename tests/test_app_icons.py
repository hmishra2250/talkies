"""The icon before a row in History: found by the app's name, never by a place on the disk."""

from __future__ import annotations

import http.client
import json
import os
import plistlib
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote, urlparse

import pytest
from test_files import talkies  # noqa: F401 - a fixture

from talkies import app_icons
from talkies.dashboard import start_dashboard

PNG = b"\x89PNG\r\n\x1a\n and the rest"
TOKEN = "t" * 43


@pytest.fixture(autouse=True)
def nothing_missed(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(app_icons, "_missed", {})
    monkeypatch.setattr(app_icons, "state_dir", lambda: tmp_path / "state")


def on(monkeypatch, *, mac: bool) -> None:
    monkeypatch.setattr(app_icons, "IS_MACOS", mac)


@pytest.mark.parametrize(
    "name", ["", "  ", "../../etc/passwd", "/etc/passwd", ".hidden", "a\0b", "x" * 101]
)
def test_only_a_name_is_looked_for(monkeypatch, name: str) -> None:
    def looked(_name: str) -> None:
        raise AssertionError("looked for it")

    monkeypatch.setattr(app_icons, "_mac_icon", looked)
    monkeypatch.setattr(app_icons, "_linux_icon", looked)
    assert app_icons.icon(name) is None


def test_a_macs_icon_is_drawn_once_and_outlives_its_app(monkeypatch, tmp_path: Path) -> None:
    on(monkeypatch, mac=True)
    drawn: list[Path] = []
    places = {"Slack": tmp_path / "Slack.app"}
    monkeypatch.setattr(app_icons, "_mac_app", places.get)
    monkeypatch.setattr(app_icons, "_mac_picture", lambda app: drawn.append(app) or PNG)

    first = app_icons.icon("Slack")
    assert first and first.read_bytes() == PNG and first.suffix == ".png"
    assert app_icons.icon("Slack") == first
    assert len(drawn) == 1

    # A month later it is drawn again, or stays as it was where the app is gone.
    long_ago = time.time() - app_icons.KEPT_SECONDS - 1
    os.utime(first, (long_ago, long_ago))
    assert app_icons.icon("Slack") == first
    assert len(drawn) == 2
    os.utime(first, (long_ago, long_ago))
    places.clear()
    assert app_icons.icon("Slack") == first
    assert len(drawn) == 2


def test_an_app_that_isnt_here_is_looked_for_again_only_later(monkeypatch) -> None:
    on(monkeypatch, mac=True)
    looked: list[str] = []
    monkeypatch.setattr(app_icons, "_mac_app", lambda name: looked.append(name))
    assert app_icons.icon("Gone") is None
    assert app_icons.icon("Gone") is None
    assert looked == ["Gone"]
    app_icons._missed["Gone"] -= app_icons.MISSED_SECONDS
    assert app_icons.icon("Gone") is None
    assert looked == ["Gone", "Gone"]


def test_a_failure_to_draw_is_no_icon(monkeypatch, tmp_path: Path) -> None:
    on(monkeypatch, mac=True)
    monkeypatch.setattr(app_icons, "_mac_app", lambda _name: tmp_path)

    def broken(_app: Path) -> bytes:
        raise RuntimeError("no window server")

    monkeypatch.setattr(app_icons, "_mac_picture", broken)
    assert app_icons.icon("Slack") is None


def test_a_mac_app_is_found_by_its_file_or_the_name_it_goes_by(monkeypatch, tmp_path: Path) -> None:
    apps = tmp_path / "Applications"
    for file, name in (("Slack", "Slack"), ("Visual Studio Code", "Code")):
        inside = apps / f"{file}.app" / "Contents"
        inside.mkdir(parents=True)
        (inside / "Info.plist").write_bytes(plistlib.dumps({"CFBundleName": name}))
    (apps / "Broken.app").mkdir()
    monkeypatch.setattr(app_icons, "_MAC_FOLDERS", (str(apps),))
    monkeypatch.setattr(app_icons.Path, "home", lambda: tmp_path / "nobody")
    monkeypatch.setattr(app_icons, "_mac_running", lambda _name: None)
    assert app_icons._mac_app("Slack") == apps / "Slack.app"
    assert app_icons._mac_app("Code") == apps / "Visual Studio Code.app"
    assert app_icons._mac_app("Broken Thing") is None


def test_on_linux_the_desktop_entry_says_which_picture(monkeypatch, tmp_path: Path) -> None:
    on(monkeypatch, mac=False)
    home, system = tmp_path / "home", tmp_path / "usr"
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("XDG_DATA_DIRS", str(system))
    entries = {
        "org.mozilla.firefox": "Name=Firefox\nIcon=firefox",
        "code": "Name=Visual Studio Code\nStartupWMClass=Code\nIcon=vscode",
        "other": f"Name=Other\nIcon={tmp_path / 'other.svg'}",
        "bare": "Name=Bare\nIcon=nowhere",
    }
    (system / "applications").mkdir(parents=True)
    for file, lines in entries.items():
        text = f"[Desktop Entry]\nType=Application\n{lines}\nExec=x %U\n"
        (system / "applications" / f"{file}.desktop").write_text(text)
    (system / "applications" / "broken.desktop").write_text("no section here")
    firefox = system / "icons/hicolor/48x48/apps/firefox.png"
    code = home / "pixmaps/vscode.png"
    other = tmp_path / "other.svg"
    for picture in (firefox, code, other):
        picture.parent.mkdir(parents=True, exist_ok=True)
        picture.write_bytes(PNG)

    assert app_icons.icon("firefox") == firefox  # by its file's last part, or by its name
    assert app_icons.icon("Code") == code  # by the class its windows have
    assert app_icons.icon("Other") == other
    assert app_icons.icon("Bare") is None
    assert app_icons.icon("Nothing") is None


def test_the_apps_a_meetings_sound_can_come_from_are_listed_by_name(
    monkeypatch, tmp_path: Path
) -> None:
    def made(place: str, bundle: object, **more: object) -> None:
        contents = tmp_path / place / "Contents"
        contents.mkdir(parents=True)
        info = {"CFBundleIdentifier": bundle, **more} if bundle else more
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))

    made("apps/zoom.us.app", "us.zoom.xos")
    made("apps/Suite/Player.app", "com.example.player")
    made("apps/Chrome.app", "com.google.Chrome")  # its sound comes from a helper
    made("apps/Odd.app", "not an id")
    made("apps/None.app", None, CFBundleName="None")
    made("home/Applications/amp.app", "com.example.amp")
    made("home/Applications/zoom.us.app", "us.zoom.xos")  # a second copy
    (tmp_path / "apps/Broken.app/Contents").mkdir(parents=True)
    (tmp_path / "apps/Broken.app/Contents/Info.plist").write_bytes(b"no")
    monkeypatch.setattr(app_icons, "_APP_FOLDERS", (str(tmp_path / "apps"),))
    monkeypatch.setattr(app_icons.Path, "home", lambda: tmp_path / "home")

    on(monkeypatch, mac=True)
    assert app_icons.with_sound() == [
        {"id": "com.example.amp", "name": "amp", "calls": False},
        {"id": "com.example.player", "name": "Player", "calls": False},
        {"id": "us.zoom.xos", "name": "zoom.us", "calls": True},
    ]
    on(monkeypatch, mac=False)
    assert app_icons.with_sound() == []


@pytest.fixture
def address(talkies) -> Iterator[str]:  # noqa: F811
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    yield urlparse(handle.url).netloc
    handle.shutdown()


def test_the_window_asks_for_it_with_its_key(monkeypatch, tmp_path: Path, address: str) -> None:
    picture = tmp_path / "slack.png"
    picture.write_bytes(PNG)
    asked: list[str] = []

    def icon(name: str) -> Path | None:
        asked.append(name)
        return picture if name == "Slack & co" else None

    monkeypatch.setattr(app_icons, "icon", icon)

    def get(name: str, key: str | None = TOKEN) -> tuple[int, str | None, bytes]:
        connection = http.client.HTTPConnection(address, timeout=10)
        try:
            headers = {"X-Talkies-Token": key} if key else {}
            connection.request("GET", f"/api/app-icon?name={quote(name)}", headers=headers)
            answer = connection.getresponse()
            return answer.status, answer.getheader("Content-Type"), answer.read()
        finally:
            connection.close()

    assert get("Slack & co", key=None)[0] == 403
    assert asked == []
    assert get("Slack & co") == (200, "image/png", PNG)
    status, _type, body = get("Gone")
    assert (status, body) == (204, b"")
    assert asked == ["Slack & co", "Gone"]


def test_the_window_asks_for_the_apps_with_sound(monkeypatch, address: str) -> None:
    apps = [{"id": "us.zoom.xos", "name": "zoom.us", "calls": True}]
    monkeypatch.setattr(app_icons, "with_sound", lambda: apps)
    connection = http.client.HTTPConnection(address, timeout=10)
    try:
        connection.request("GET", "/api/sound-apps", headers={"X-Talkies-Token": TOKEN})
        answer = json.loads(connection.getresponse().read())
    finally:
        connection.close()
    assert answer == {"ok": True, "apps": apps}
