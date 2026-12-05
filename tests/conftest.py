import pytest

from talkies import audio, cli, daemon, injector, install


@pytest.fixture(autouse=True)
def linux_platform(request, monkeypatch):
    """Run the Linux-path tests on any host; macOS tests opt out with the `macos` marker.

    Without this, a test run on a Mac would reach the real clipboard and post real key events.
    """
    if request.node.get_closest_marker("macos"):
        return
    for module in (audio, cli, daemon, injector, install):
        monkeypatch.setattr(module, "IS_MACOS", False)
