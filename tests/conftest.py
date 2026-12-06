import pytest

from talkies import audio, cli, daemon, injector, install, media


@pytest.fixture(autouse=True)
def linux_platform(request, monkeypatch):
    """Run the Linux-path tests on any host; macOS tests opt out with the `macos` marker.

    Without this, a test run on a Mac would reach the real clipboard and post real key events.
    """
    if request.node.get_closest_marker("macos"):
        return
    for module in (audio, cli, daemon, injector, install, media):
        monkeypatch.setattr(module, "IS_MACOS", False)


@pytest.fixture(autouse=True)
def no_real_mute(monkeypatch):
    """Never mute the speakers of the machine running the tests."""

    def refuse(command):
        raise AssertionError(f"tests must not run {command[0]}")

    monkeypatch.setattr(media, "_run", refuse)
    monkeypatch.setattr(media, "_spawn", refuse)
    monkeypatch.setattr(media, "_mac_sound", refuse)
