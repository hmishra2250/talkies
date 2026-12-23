import ipaddress
import socket

import pytest

from talkies import (
    apps,
    audio,
    cli,
    daemon,
    gnome_window,
    injector,
    install,
    macos,
    macos_notify,
    media,
    qwen,
    speech_model,
)


@pytest.fixture(autouse=True)
def linux_platform(request, monkeypatch):
    """Run the Linux-path tests on any host; macOS tests opt out with the `macos` marker.

    Without this, a test run on a Mac would reach the real clipboard and post real key events.
    """
    if request.node.get_closest_marker("macos"):
        return
    for module in (apps, audio, cli, daemon, injector, install, media):
        monkeypatch.setattr(module, "IS_MACOS", False)


@pytest.fixture(autouse=True)
def private_user_folders(monkeypatch, tmp_path_factory):
    """Never read or write the real state, data or config folders: the dashboard key, history
    and settings of a Talkies running on this machine leaked into tests once it wrote a key."""

    # Beside each test's tmp_path, not in it: tests that list tmp_path expect only their files.
    root = tmp_path_factory.mktemp("xdg")
    for name in ("XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        folder = root / name.lower()
        folder.mkdir()
        monkeypatch.setenv(name, str(folder))


@pytest.fixture(autouse=True)
def no_hindi_on_this_computer(monkeypatch):
    """Settings offers Qwen3-ASR with Auto where the computer's languages include Hindi: tests
    don't depend on the machine they run on. Nor on a Qwen runtime named in the environment."""

    monkeypatch.setattr(qwen, "hindi_detected", lambda: False)
    monkeypatch.setattr(qwen, "unsupported", lambda: None)  # nor on its processor or macOS
    monkeypatch.delenv("TALKIES_QWEN_PYTHON", raising=False)
    # Nor on a Nano runtime or weights named in the environment (test_nano reads them first).
    monkeypatch.delenv("TALKIES_NANO_PYTHON", raising=False)
    monkeypatch.delenv("TALKIES_NANO_MODEL", raising=False)


@pytest.fixture(autouse=True)
def not_a_wayland_session(monkeypatch):
    """Tests take the X11 paths unless they choose Wayland: run in a Wayland session, they
    would otherwise start the real Wayland helper and its portal."""

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)


@pytest.fixture(autouse=True)
def no_real_microphones(monkeypatch):
    """The service's Automatic microphone never lists this machine's devices (ffmpeg, pactl,
    system_profiler) in a test: none are connected unless a test says so."""

    monkeypatch.setattr(daemon, "input_devices", lambda: [])


@pytest.fixture(autouse=True)
def no_real_window(monkeypatch):
    """Never open the GNOME Talkies window (a real GTK process) from a test run on Linux."""

    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: False)


# The real one, for the test that checks which copy of the helper a packaged app runs.
REAL_NOTIFY_APP_PATH = macos_notify.app_path


@pytest.fixture(autouse=True)
def no_real_notifications(monkeypatch, tmp_path):
    """Never build Talkies' notification bundle, nor post a notification, from a test run."""

    monkeypatch.setattr(macos_notify, "IS_MACOS", False)
    monkeypatch.setattr(macos_notify, "app_path", lambda: tmp_path / macos_notify.APP_NAME)
    monkeypatch.setattr(macos_notify, "_fallback", lambda *_args: None)


@pytest.fixture(autouse=True)
def no_real_mute(monkeypatch):
    """Never mute the speakers of the machine running the tests."""

    def refuse(command):
        raise AssertionError(f"tests must not run {command[0]}")

    monkeypatch.setattr(media, "_run", refuse)
    monkeypatch.setattr(media, "_spawn", refuse)
    monkeypatch.setattr(media, "_mac_sound", refuse)


@pytest.fixture(autouse=True)
def no_real_keys_or_app_switches(monkeypatch):
    """Never press a key on the Mac running the tests, nor bring one of its apps forward: a key
    no app wants makes it beep, and one that an app does want is worse."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("tests must not press real keys or switch apps")

    for module, name in (
        (macos, "_send_command_key"),
        (injector, "_press_mac_key"),
        (injector, "_press_mac_arrow"),
        (injector, "_post_mac_copy"),
        (apps, "_mac_forward"),
    ):
        monkeypatch.setattr(module, name, refuse)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Nothing in the tests reaches the network: no model download, no hub lookup. Local
    sockets (the service's, the dashboard on 127.0.0.1) still work."""

    def local(address) -> bool:
        if not isinstance(address, tuple):
            return True  # a Unix socket
        host = str(address[0])
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host.split("%")[0]).is_loopback
        except ValueError:
            return False

    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def guarded(original):
        def call(self, address):
            if not local(address):
                raise AssertionError(f"tests must not reach the network ({address!r})")
            return original(self, address)

        return call

    resolve = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if host not in (None, "localhost") and not local((host, 0)):
            raise AssertionError(f"tests must not look up {host!r}")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded(connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guarded(connect_ex))
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")


@pytest.fixture(autouse=True)
def speech_model_downloaded(monkeypatch):
    """The speech model counts as downloaded, whatever this machine has; the first-run tests
    say otherwise for themselves."""

    monkeypatch.setattr(speech_model, "on_disk", lambda name: True)
