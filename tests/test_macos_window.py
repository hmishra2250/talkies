from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from talkies import macos_window


def test_open_url_carries_the_page_and_the_dashboard() -> None:
    url = macos_window.open_url("http://127.0.0.1:8765/", "history")
    parsed = urlparse(url)
    assert parsed.scheme == "talkies-window"
    assert parse_qs(parsed.query) == {"base": ["http://127.0.0.1:8765/"], "page": ["history"]}


def test_the_window_app_claims_its_url_scheme() -> None:
    plist = macos_window.info_plist("1.2.3")
    assert plist["CFBundleIdentifier"] == "dev.talkies.window"
    assert plist["CFBundleURLTypes"][0]["CFBundleURLSchemes"] == ["talkies-window"]
    assert plist["CFBundleName"] == "Talkies"


def test_show_falls_back_when_the_window_is_not_built(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(macos_window, "IS_MACOS", True)
    monkeypatch.setattr(macos_window, "app_path", lambda: tmp_path / "Talkies Window.app")
    assert macos_window.show("http://127.0.0.1:8765/", "home") is False
    monkeypatch.setenv("TALKIES_WEB_WINDOW", "1")
    assert not macos_window.wanted() and macos_window.build() is None


def test_the_window_source_ships_with_the_package() -> None:
    source = macos_window._source().decode()
    assert "NavigationSplitView" in source and "messageHandlers.talkies" in source
