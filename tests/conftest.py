import ipaddress
import os
import shutil
import socket
import sys
from pathlib import Path

import pytest

from talkies import (
    apps,
    audio,
    cli,
    daemon,
    gnome_window,
    hearing,
    hush,
    injector,
    install,
    keylayout,
    macos,
    macos_notify,
    media,
    outbound,
    platform,
    project_folder,
    qwen,
    speech_model,
    terminals,
)

_REAL_HOME = Path.home()
_DOWNLOADED = {
    "HF_HOME": ".cache/huggingface",
    "UV_CACHE_DIR": ".cache/uv",
    "UV_PYTHON_INSTALL_DIR": ".local/share/uv/python",
}


def pytest_configure(config):
    """The window's tests run its scripts in node and skip without it: fine on a desk, but in CI
    a green run would then say nothing about the window."""

    if os.environ.get("CI") and shutil.which("node") is None:
        pytest.exit("CI needs node: the window's tests would all be skipped", returncode=3)


@pytest.fixture(autouse=True)
def linux_platform(request, monkeypatch):
    """Run the Linux-path tests on any host; macOS tests opt out with the `macos` marker.

    Without this, a test run on a Mac would reach the real clipboard and post real key events.
    """
    if request.node.get_closest_marker("macos"):
        return
    for module in (apps, audio, cli, daemon, injector, install, media, platform, terminals):
        monkeypatch.setattr(module, "IS_MACOS", False)


@pytest.fixture(autouse=True)
def no_recording_outlives_its_test(monkeypatch):
    """A test may leave its Talkies recording. Its threads went on, and said "Meeting" on the pill
    of whichever test came 1.5 s later (daemon._say_now)."""

    made = []
    begin = daemon.TalkiesService.__init__

    def init(self, *args, **kwargs):
        made.append(self)
        begin(self, *args, **kwargs)

    monkeypatch.setattr(daemon.TalkiesService, "__init__", init)
    yield
    for service in made:
        waiting = getattr(getattr(service, "active", None), "hearing", None)
        if waiting is not None:
            waiting.stop()
        service.active = None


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
    # Nor anything else in the home folder: a test of the setup wrote its service file over the
    # real ~/.config/systemd/user/talkies.service, and the next login would have started the
    # test's copy of Talkies. What was downloaded there is still found.
    for name, place in _DOWNLOADED.items():
        monkeypatch.setenv(name, os.environ.get(name) or str(_REAL_HOME / place))
    home = root / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # Without this the socket is in the state folder: a test that asks a running service to end
    # must never find the one in use here.
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)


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
    monkeypatch.setattr(hearing, "input_devices", lambda: [])


@pytest.fixture(autouse=True)
def no_real_window(monkeypatch):
    """Never open the GNOME Talkies window (a real GTK process) from a test run on Linux."""

    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: False)


class _NoProcesses:
    def children(self, pid):
        return ()

    def servers(self, name):
        return ()

    def directory(self, pid):
        return None

    def last_typed(self, terminal):
        return 0.0


@pytest.fixture(autouse=True)
def no_real_project_in_front(monkeypatch):
    """A test's made-up target ("42") may be a process here: never ask what it runs, where, or
    what its window is called."""

    monkeypatch.setattr(project_folder, "system_processes", _NoProcesses)
    monkeypatch.setattr(project_folder, "_mac_title", lambda pid: "")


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
    monkeypatch.setattr(hush, "MacOutputs", lambda: refuse(["Core Audio"]))


@pytest.fixture(autouse=True)
def us_keyboard(monkeypatch):
    """Never read the keyboard layout of the machine running the tests: a US one."""

    us = keylayout.KeyLayout(read=lambda: dict(keylayout.US_KEYS))
    monkeypatch.setattr(keylayout, "current", us)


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
    # Nor depend on whether this Mac's screen happens to be locked.
    monkeypatch.setattr(injector, "_mac_screen_away", lambda: False)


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


@pytest.fixture
def empty_model_cache(monkeypatch, tmp_path):
    """No model in the Hugging Face cache, whatever this machine has."""

    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path / "hub"))


@pytest.fixture(autouse=True)
def speech_model_downloaded(monkeypatch):
    """The speech model counts as downloaded, whatever this machine has; the first-run tests
    say otherwise for themselves."""

    monkeypatch.setattr(speech_model, "on_disk", lambda name: True)


# Programs that reach the network, or open something on this screen. A test runs fakes of them
# (in its own folder); these are the real ones on this computer.
OUTSIDE = ("claude", "codex", "curl", "gh", "gio", "open", "uv", "uvx", "wget", "xdg-open")
REAL_PROGRAMS = {os.path.realpath(path) for name in OUTSIDE if (path := shutil.which(name))}
_left: list[str] = []


def _nothing_leaves(event: str, args: tuple) -> None:
    """Every connection and program start in the tests' process, however it is made: what
    no_network patches can be reached another way, and a test must not send anything."""

    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        address = args[1]
        left = "" if outbound.here(address[0] if isinstance(address, tuple) else None) else address
    elif event == "socket.getaddrinfo":
        left = "" if outbound.here(args[0]) else args[0]
    elif event == "subprocess.Popen":
        command = args[1] if isinstance(args[1], (list, tuple)) else [args[0]]
        program = shutil.which(os.fspath(args[0] or command[0])) if command else None
        left = program if program and os.path.realpath(program) in REAL_PROGRAMS else ""
    else:
        return
    if left:
        _left.append(str(left))
        raise AssertionError(f"tests must not reach past this computer ({left})")


sys.addaudithook(_nothing_leaves)


@pytest.fixture(autouse=True)
def nothing_left_this_computer():
    """Fails the test even where the code under it swallowed the refusal."""

    _left.clear()
    yield
    assert _left == [], f"this test tried to reach past this computer: {_left}"
