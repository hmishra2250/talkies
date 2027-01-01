"""Linux shells follow the service lock, including abrupt exits and quick restarts."""

import fcntl
import os
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from talkies import gnome_window
from talkies.gnome_window import BackendWatch, Bridge, _application, _live_panel_application


def test_backend_watch_is_read_only_and_waits_without_a_lock(tmp_path):
    path = tmp_path / "service.lock"
    watch = BackendWatch(path)
    assert watch.poll(0) == "unknown"
    assert not path.exists()
    path.write_text("do not change")
    assert watch.poll(0) == "waiting"
    assert watch.poll(7.99) == "waiting"  # systemd waits 2 s, then a cold Python has to start
    assert watch.poll(8) == "stopped"
    assert path.read_text() == "do not change"


@pytest.mark.parametrize("abrupt", [False, True])
def test_actual_service_exit_releases_lock_and_replacement_recovers(tmp_path, abrupt):
    path = tmp_path / "service.lock"
    script = (
        "import fcntl,sys; "
        "f=open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); "
        "print('ready', flush=True); sys.stdin.read()"
    )

    def start():
        proc = subprocess.Popen(
            [sys.executable, "-c", script, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout.readline() == "ready\n"
        return proc

    proc = start()
    watch = BackendWatch(path)
    try:
        assert watch.poll(0) == "running"
        assert watch.poll(1000) == "running"  # no HTTP server is needed to prove liveness
        if abrupt:
            proc.kill()
        else:
            proc.stdin.close()
        proc.wait(timeout=5)
        assert watch.poll(1001) == "waiting"
        replacement = start()
        try:
            assert watch.poll(1002) == "running"
        finally:
            replacement.kill()
            replacement.wait(timeout=5)
        assert watch.poll(1003) == "waiting"
        assert watch.poll(1011) == "stopped"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_lock_observers_do_not_interfere_or_follow_symlinks(tmp_path):
    path = tmp_path / "service.lock"
    path.touch()
    with path.open() as service:
        fcntl.flock(service, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert BackendWatch(path).poll() == "running"
        assert BackendWatch(path).poll() == "running"
    watch = BackendWatch(path)
    assert watch.poll(0) == "waiting"
    path.unlink()
    assert watch.poll(8) == "stopped"
    path.symlink_to(tmp_path / "missing")
    assert watch.poll(8) == "unknown"


def test_observation_error_never_means_backend_exit(tmp_path, monkeypatch):
    watch = BackendWatch(tmp_path / "service.lock", seen=True, missing_since=0)
    monkeypatch.setattr(os, "open", Mock(side_effect=PermissionError))
    assert watch.poll(100) == "unknown"


def test_stopped_bridge_cannot_reload_route_or_claim_ready():
    loads, scripts, checks = [], [], []
    bridge = Bridge(
        load_url=loads.append, run=scripts.append, check=lambda _, then: checks.append(then)
    )
    bridge.open(None, "notes")
    bridge.available = False
    checks[0](True)  # late HTTP success from the old process
    bridge.load()
    bridge.receive({"reload": True})
    bridge.receive({"page": "home", "status": {"state": "ready"}})
    bridge.go("history")
    bridge.command("note")
    assert not bridge.ready
    assert bridge.page == "notes"
    assert loads == scripts == []


def native_classes(monkeypatch):
    """Load the actual native callbacks without opening a display or requiring GTK."""

    class Application:
        def __init__(self, **_kwargs):
            pass

    repository = ModuleType("gi.repository")
    repository.Adw = SimpleNamespace(Application=Application, ApplicationWindow=object)
    repository.Gdk = repository.Gtk = repository.Pango = repository.WebKit = SimpleNamespace()
    repository.Gio = SimpleNamespace(ApplicationFlags=SimpleNamespace(HANDLES_COMMAND_LINE=1))
    repository.GLib = SimpleNamespace()
    gi = ModuleType("gi")
    gi.require_version = Mock(side_effect=ValueError)
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)

    def window_class(app):
        return next(
            cell.cell_contents
            for cell in app.do_command_line.__func__.__closure__
            if isinstance(cell.cell_contents, type)
        )

    return window_class(_application()), window_class(_live_panel_application())


@pytest.mark.parametrize("unsaved", [False, True])
def test_native_window_freezes_then_closes_or_preserves_draft(monkeypatch, unsaved):
    window_type, _ = native_classes(monkeypatch)
    window = window_type.__new__(window_type)
    window.closing = window.exit_checked = False
    window.backend_state = "running"
    window.backend = SimpleNamespace(poll=Mock(side_effect=["waiting", "stopped", "stopped"]))
    window.bridge = Bridge(load_url=Mock(), run=Mock())
    window.refresh = Mock()
    window.ask_unsaved = lambda callback: callback(unsaved)
    window.close_now = Mock()
    window.say = Mock()
    assert window.watch_backend()
    assert not window.bridge.available
    assert "talkiesBackendStopped" in window.bridge.run.call_args.args[0]
    assert not window.close_now.called
    assert window.watch_backend()
    assert window.close_now.called is (not unsaved)
    assert window.say.called is unsaved
    count = window.close_now.call_count
    window.watch_backend()
    assert window.close_now.call_count == count


def test_native_window_reconnects_after_short_restart_without_closing(monkeypatch):
    window_type, _ = native_classes(monkeypatch)
    window = window_type.__new__(window_type)
    window.closing = window.exit_checked = False
    window.backend_state = "running"
    window.backend = SimpleNamespace(poll=Mock(side_effect=["waiting", "unknown", "running"]))
    window.bridge = Bridge(load_url=Mock(), run=Mock())
    window.refresh, window.close_now, window.reconnect = Mock(), Mock(), Mock()
    for _ in range(3):
        assert window.watch_backend()
    window.reconnect.assert_called_once()


def test_native_live_panel_disables_and_closes_on_service_death(monkeypatch):
    _, panel_type = native_classes(monkeypatch)
    panel = panel_type.__new__(panel_type)
    panel.closed = False
    panel.backend_state = "running"
    panel.backend = SimpleNamespace(poll=Mock(side_effect=["waiting", "stopped"]))
    panel.loads = 0
    panel.web = panel.heading = SimpleNamespace(set_sensitive=Mock(), set_subtitle=Mock())
    panel.close = Mock()
    assert panel.watch_backend()
    panel.web.set_sensitive.assert_called_once_with(False)
    assert panel.loads == 1
    assert not panel.watch_backend()
    panel.close.assert_called_once()


@pytest.mark.parametrize("unsaved", [False, True])
def test_reconnect_checks_drafts_before_loading_new_key(monkeypatch, unsaved):
    window_type, _ = native_classes(monkeypatch)
    window = window_type.__new__(window_type)
    window.closing = window.reconnecting = False
    window.backend_state = "running"
    loads = []
    window.bridge = Bridge(load_url=loads.append, run=Mock(), key=lambda: "n" * 40)
    window.refresh = Mock()
    window.ask_unsaved = lambda callback: callback(unsaved)
    dialog = SimpleNamespace(
        add_response=Mock(),
        set_response_appearance=Mock(),
        set_default_response=Mock(),
        set_close_response=Mock(),
        connect=Mock(),
        present=Mock(),
    )
    adw = sys.modules["gi.repository"].Adw
    adw.AlertDialog = Mock(return_value=dialog)
    adw.ResponseAppearance = SimpleNamespace(DESTRUCTIVE=1)
    window.reconnect()
    if unsaved:
        assert not loads
        assert not window.bridge.available
        dialog.set_default_response.assert_called_once_with("keep")
        chosen = dialog.connect.call_args.args[1]
        chosen(dialog, "keep")
        assert not loads
        assert not window.reconnecting
        window.reconnect()
        chosen = dialog.connect.call_args.args[1]
        chosen(dialog, "reload")
    assert len(loads) == 1
    assert window.bridge.available
    assert loads[0].endswith("#t=" + "n" * 40 + "&page=home")


def test_panel_recovers_from_a_brief_owner_gap_and_ignores_unknown(monkeypatch):
    _, panel_type = native_classes(monkeypatch)
    panel = panel_type.__new__(panel_type)
    panel.closed = False
    panel.backend_state = "running"
    panel.backend = SimpleNamespace(poll=Mock(side_effect=["waiting", "unknown", "running"]))
    panel.loads = 0
    panel.web = panel.heading = SimpleNamespace(set_sensitive=Mock(), set_subtitle=Mock())
    panel.close, panel.load = Mock(), Mock()
    for _ in range(3):
        assert panel.watch_backend()
    assert not panel.close.called
    panel.load.assert_called_once()
    assert panel.web.set_sensitive.call_args.args == (True,)


def test_failed_draft_check_preserves_window_instead_of_assuming_saved(monkeypatch):
    window_type, _ = native_classes(monkeypatch)
    window = window_type.__new__(window_type)
    sys.modules["gi.repository"].GLib.Error = RuntimeError
    window.web = SimpleNamespace(evaluate_javascript_finish=Mock(side_effect=RuntimeError))

    def evaluate(*args):
        args[-1](window.web, object())

    window.web.evaluate_javascript = evaluate
    answers = []
    window.ask_unsaved(answers.append)
    assert answers == [True]


@pytest.mark.parametrize("record", ["0", "65536", "-3", "8765/", "http://evil:80/", "１２３", ""])
def test_dashboard_port_record_accepts_only_a_loopback_port(tmp_path, record):
    state = tmp_path / "talkies"
    state.mkdir()
    (state / "dashboard-port").write_text(record)
    env = {"XDG_STATE_HOME": str(tmp_path)}
    assert gnome_window.dashboard_base("https://example.org", env) == gnome_window.DEFAULT_BASE
    (state / "dashboard-port").write_text(" 54321\n")
    assert gnome_window.dashboard_base("https://example.org", env) == "http://127.0.0.1:54321/"


def native_network(monkeypatch, tmp_path):
    """Run GTK idle/thread callbacks synchronously; explicitly advance retry timers."""

    window_type, panel_type = native_classes(monkeypatch)
    retries = []
    glib = sys.modules["gi.repository"].GLib
    glib.idle_add = lambda callback, *args: callback(*args)
    glib.timeout_add_seconds = lambda _, callback: retries.append(callback)
    monkeypatch.setattr(
        gnome_window,
        "threading",
        SimpleNamespace(Thread=lambda target, daemon: SimpleNamespace(start=target)),
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    state = tmp_path / "talkies"
    state.mkdir()
    (state / "dashboard-token").write_text("a" * 40)
    (state / "dashboard-port").write_text("8765")
    return window_type, panel_type, retries, state


@pytest.mark.parametrize("missed_gap", [False, True])
def test_main_rediscovers_delayed_port_record_and_keeps_proven_key(
    monkeypatch, tmp_path, missed_gap
):
    window_type, _, retries, state = native_network(monkeypatch, tmp_path)
    window = window_type.__new__(window_type)
    window.closing = window.reconnecting = window.exit_checked = False
    window.backend_state = "running"
    window.loaded_key = None
    window.backend = SimpleNamespace(poll=Mock(return_value="running"))
    window.refresh = Mock()
    window.ask_unsaved = lambda callback: callback(False)
    loads = []
    window.bridge = Bridge(
        load_url=loads.append,
        run=Mock(),
        check=window.check_dashboard,
        key=lambda: window.loaded_key,
    )
    probes = []
    expected = ["http://127.0.0.1:8765/", "a" * 40]

    def prove(base, key):
        probes.append((base, key))
        return [base, key] == expected

    monkeypatch.setattr(gnome_window, "is_dashboard", prove)
    window.bridge.load()
    window.bridge.receive({"page": "home"})
    if not missed_gap:
        window.backend.poll.return_value = "waiting"
        window.watch_backend()
    expected[:] = ["http://127.0.0.1:9876/", "b" * 40]
    (state / "dashboard-token").write_text(expected[1])
    window.backend.poll.return_value = "running"
    window.watch_backend()  # the lock is back, but the port record is still stale
    assert len(loads) == 1
    assert probes[-1] == ("http://127.0.0.1:8765/", "b" * 40)
    assert len(retries) == 1
    (state / "dashboard-port").write_text("9876")
    retries.pop()()
    assert len(loads) == 2
    assert loads[-1].startswith("http://127.0.0.1:9876/")
    assert "#t=" + "b" * 40 in loads[-1]
    assert window.bridge.base == expected[0]
    assert window.loaded_key == expected[1]


@pytest.mark.parametrize("missed_gap", [False, True])
def test_live_panel_rediscovers_delayed_port_on_each_retry(monkeypatch, tmp_path, missed_gap):
    _, panel_type, retries, state = native_network(monkeypatch, tmp_path)
    panel = panel_type.__new__(panel_type)
    panel.closed = False
    panel.backend_state = "running"
    panel.base, panel.loaded_key, panel.loads = gnome_window.DEFAULT_BASE, None, 0
    panel.backend = SimpleNamespace(poll=Mock(return_value="running"))
    panel.web = SimpleNamespace(load_uri=Mock(), set_sensitive=Mock())
    panel.heading = SimpleNamespace(set_subtitle=Mock())
    expected = [panel.base, "a" * 40]
    proofs = Mock(side_effect=lambda base, key: [base, key] == expected)
    monkeypatch.setattr(gnome_window, "is_dashboard", proofs)
    panel.load()
    if not missed_gap:
        panel.backend.poll.return_value = "waiting"
        panel.watch_backend()
    expected[:] = ["http://127.0.0.1:9876/", "b" * 40]
    (state / "dashboard-token").write_text(expected[1])
    panel.backend.poll.return_value = "running"
    (panel.watch_key if missed_gap else panel.watch_backend)()
    assert panel.web.load_uri.call_count == 1
    assert len(retries) == 1
    (state / "dashboard-port").write_text("9876")
    retries.pop()()
    assert panel.web.load_uri.call_count == 2
    assert panel.web.load_uri.call_args.args[0].startswith(expected[0])
    assert "#t=" + expected[1] in panel.web.load_uri.call_args.args[0]
    proofs.assert_called_with(*expected)


@pytest.mark.parametrize("kind", ["main", "panel"])
def test_key_changed_during_nonce_check_is_not_loaded(monkeypatch, tmp_path, kind):
    window_type, panel_type, retries, state = native_network(monkeypatch, tmp_path)

    def prove(_base, _key):
        (state / "dashboard-token").write_text("b" * 40)
        return True

    monkeypatch.setattr(gnome_window, "is_dashboard", prove)
    if kind == "main":
        window = window_type.__new__(window_type)
        window.closing = False
        window.loaded_key = None
        load = Mock()
        window.bridge = Bridge(load_url=load, run=Mock(), check=window.check_dashboard)
        window.bridge.load()
    else:
        panel = panel_type.__new__(panel_type)
        panel.closed = False
        panel.backend_state, panel.base, panel.loads = "running", gnome_window.DEFAULT_BASE, 0
        load = Mock()
        panel.web = SimpleNamespace(load_uri=load)
        panel.load()
    assert not load.called
    assert len(retries) == 1


@pytest.mark.parametrize("backend", ["GtkTestATContext", "GtkAtSpiContext", None])
def test_stopped_warning_survives_a_missing_accessibility_bus(monkeypatch, backend):
    window_type, _ = native_classes(monkeypatch)
    gi = sys.modules["gi.repository"]
    gi.Adw.Toast = Mock()
    gi.Adw.ToastPriority = gi.Gtk.AccessibleAnnouncementPriority = SimpleNamespace(HIGH=1)
    window = window_type.__new__(window_type)
    window.error = window.offered = None
    window.toasts = Mock()
    window.announce = Mock()
    window.get_at_context = lambda: type(backend, (), {})() if backend else None
    window.say("Talkies stopped", error=True)
    window.toasts.add_toast.assert_called_once()
    assert window.announce.called == (backend == "GtkAtSpiContext")
