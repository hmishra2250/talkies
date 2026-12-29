"""The GNOME Talkies window (gnome_window.py), without GTK: its addresses, command line, the
page bridge, its look, and how the package launches it. Runs on any host; gi is never needed."""

import ast
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli, dashboard, gnome_window
from talkies.gnome_window import Bridge, Status

URL = "http://127.0.0.1:8765/"
REAL_WANTED = gnome_window.wanted  # conftest replaces it for every test


@pytest.fixture(autouse=True)
def fresh_probe_cache(monkeypatch):
    monkeypatch.setattr(gnome_window, "_checked", {})


# -- addresses


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (URL, URL),
        ("http://localhost:9000", "http://localhost:9000/"),
        ("http://127.0.0.1:8765/?shell=native#history", URL),
        ("http://127.0.0.1/", None),  # no port
        ("https://127.0.0.1:8765/", None),
        ("http://example.com:8765/", None),
        ("http://user:pw@127.0.0.1:8765/", None),
        ("http://127.0.0.1:notaport/", None),
        ("", None),
        (None, None),
    ],
)
def test_local_dashboard_only_accepts_this_computer(url, expected) -> None:
    assert gnome_window.local_dashboard(url) == expected


def test_page_url_asks_for_the_gnome_skin_without_the_page_sidebar() -> None:
    assert gnome_window.page_url(URL, "history") == (
        "http://127.0.0.1:8765/?shell=native&skin=gnome#history"
    )


def test_same_origin_and_links_out() -> None:
    assert gnome_window.same_origin("http://127.0.0.1:8765/api/x", URL)
    assert not gnome_window.same_origin("http://127.0.0.1:8766/", URL)
    assert not gnome_window.same_origin("https://example.org/", URL)
    assert gnome_window.opens_outside("https://example.org/")
    assert gnome_window.opens_outside("mailto:a@example.org")
    assert not gnome_window.opens_outside("javascript:alert(1)")
    assert not gnome_window.opens_outside("file:///etc/passwd")
    # Only web pages and mail: never another app's scheme, which a page could abuse.
    assert not gnome_window.opens_outside("steam://run/1")
    assert not gnome_window.opens_outside("ssh://host")
    assert not gnome_window.opens_outside("x-scheme-handler:foo")


def test_the_page_is_given_the_dashboard_key_in_its_fragment(tmp_path) -> None:
    token = "abc-_" * 9
    assert gnome_window.page_url(URL, "history", token) == (
        f"http://127.0.0.1:8765/?shell=native&skin=gnome#t={token}&page=history"
    )
    key = tmp_path / "talkies" / "dashboard-token"
    key.parent.mkdir()
    key.write_text(token + "\n")
    env = {"XDG_STATE_HOME": str(tmp_path)}
    assert gnome_window.token_path(env) == key
    assert gnome_window.read_token(env) == token
    key.write_text("not a key")
    assert gnome_window.read_token(env) is None
    # Read at each load: a daemon started since has a new key.
    keys = iter(["k" * 40, "n" * 40])
    loads: list[str] = []
    bridge = Bridge(load_url=loads.append, run=lambda s: None, key=lambda: next(keys))
    bridge.open(URL, "home")
    assert loads[-1].endswith("#t=" + "k" * 40 + "&page=home")
    # The page says its key was refused (Talkies restarted): the window loads it again.
    bridge.receive({"reload": True})
    assert loads[-1].endswith("#t=" + "n" * 40 + "&page=home")


def test_only_a_clicked_link_opens_outside_the_window() -> None:
    source = Path(gnome_window.__file__).read_text()
    assert "if clicked and opens_outside(uri):" in source


# -- command line


def test_parse_args_reads_flags_and_both_forms() -> None:
    options = gnome_window.parse_args(
        ["--base", URL, "--page=insights", "--color-scheme", "dark", "--unknown"]
    )
    assert (options.base, options.page, options.color_scheme) == (URL, "insights", "dark")
    assert not options.check


def test_parse_args_takes_a_dashboard_address_with_its_page() -> None:
    by_query = gnome_window.parse_args(["http://127.0.0.1:8765/?page=meetings"])
    assert (by_query.base, by_query.page) == (URL, "meetings")
    by_fragment = gnome_window.parse_args(["http://127.0.0.1:8765/#notes"])
    assert (by_fragment.base, by_fragment.page) == (URL, "notes")


def test_parse_args_never_exits_on_bad_input() -> None:
    assert gnome_window.parse_args(["--page"]).page is None
    assert gnome_window.parse_args(["--color-scheme", "purple"]).color_scheme is None
    assert gnome_window.parse_args(["--check"]).check


def test_command_runs_this_file_isolated() -> None:
    args = gnome_window.command("/usr/bin/python3", URL, "history")
    assert args[:2] == ["/usr/bin/python3", "-I"]
    assert Path(args[2]).name == "gnome_window.py" and Path(args[2]).is_file()
    assert args[3:] == ["--base", URL, "--page", "history"]
    assert gnome_window.command("/usr/bin/python3", URL)[3:] == ["--base", URL]


def test_the_module_imports_only_the_standard_library_and_gi() -> None:
    tree = ast.parse(Path(gnome_window.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no package-relative imports: the system Python runs it"
            names.add(node.module.split(".")[0])
    outside = {n for n in names if n not in sys.stdlib_module_names} - {"gi"}
    assert not outside


def test_the_script_runs_alone_and_says_when_it_cannot_show_the_window() -> None:
    """Under -I, the way the package runs it; this test's Python has no gi (or no display)."""

    done = subprocess.run(
        [sys.executable, "-I", gnome_window.__file__, "--check"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert done.returncode == 1, done.stderr
    assert "Traceback" not in done.stderr


# -- launching


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("linux", {"DISPLAY": ":0"}, True),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
        ("linux", {}, False),
        ("linux", {"DISPLAY": ":0", "TALKIES_WEB_WINDOW": "1"}, False),
        ("darwin", {"DISPLAY": ":0"}, False),
    ],
)
def test_wanted_on_a_linux_desktop_only(monkeypatch, platform, env, expected) -> None:
    monkeypatch.setattr(gnome_window.sys, "platform", platform)
    assert REAL_WANTED(env) is expected


def test_find_python_prefers_the_override_then_the_system_python(monkeypatch, tmp_path) -> None:
    override = tmp_path / "python3"
    override.write_text("")
    probed: list[str] = []

    def run(args, **_):
        probed.append(args[0])
        return SimpleNamespace(returncode=0 if args[0] == gnome_window.SYSTEM_PYTHON else 1)

    monkeypatch.setattr(gnome_window, "_run", run)
    monkeypatch.setattr(gnome_window.os.path, "exists", lambda path: True)
    monkeypatch.setattr(gnome_window.shutil, "which", lambda name: None)
    env = {"TALKIES_GNOME_PYTHON": str(override)}
    assert gnome_window.find_python(env) == gnome_window.SYSTEM_PYTHON
    assert probed == [str(override), gnome_window.SYSTEM_PYTHON]
    assert gnome_window.find_python(env) == gnome_window.SYSTEM_PYTHON
    assert len(probed) == 2  # probed once per Python


def test_find_python_none_when_no_python_has_gi(monkeypatch) -> None:
    monkeypatch.setattr(gnome_window, "_run", lambda args, **_: SimpleNamespace(returncode=1))
    assert gnome_window.find_python({}) is None


def test_show_launches_the_window_with_the_page(monkeypatch) -> None:
    spawned: list[tuple[list[str], object]] = []
    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: True)
    monkeypatch.setattr(gnome_window, "sandbox_allowed", lambda run=None, via=None: True)
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: "/usr/bin/python3")
    monkeypatch.setattr(
        gnome_window, "_spawn", lambda args, log: spawned.append((args, log)) or True
    )

    assert gnome_window.show(URL, "history", log=Path("/tmp/w.log"))
    assert spawned == [
        (gnome_window.command("/usr/bin/python3", URL, "history"), Path("/tmp/w.log"))
    ]
    assert gnome_window.show(URL, "nonsense")
    assert spawned[-1][0] == gnome_window.command("/usr/bin/python3", URL)


def test_show_refuses_other_hosts_and_missing_gi(monkeypatch) -> None:
    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: True)
    monkeypatch.setattr(gnome_window, "_spawn", lambda *a: pytest.fail("must not launch"))
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: "/usr/bin/python3")
    assert not gnome_window.show("http://example.com:8765/")
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: None)
    assert not gnome_window.show(URL)


def test_show_is_off_where_not_wanted(monkeypatch) -> None:
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: pytest.fail("no probe"))
    assert not gnome_window.show(URL)


# -- a packaged install (the .deb): the window through its AppArmor launcher


def _packaged(tmp_path, monkeypatch) -> str:
    """A packaged prefix naming an executable launcher, as scripts/package-linux.sh writes."""

    launcher = tmp_path / "bin" / gnome_window.LAUNCHER_NAME
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o755)
    prefix = tmp_path / "python"
    prefix.mkdir()
    (prefix / gnome_window.PACKAGE_FILE).write_text(
        json.dumps({"command": "/usr/bin/talkies", "window": str(launcher)})
    )
    monkeypatch.setattr(gnome_window.sys, "prefix", str(prefix))
    return str(launcher)


def test_packaged_launcher_is_read_from_the_package_file(tmp_path, monkeypatch) -> None:
    assert gnome_window.packaged_launcher(str(tmp_path)) is None  # not a packaged install
    launcher = _packaged(tmp_path, monkeypatch)
    assert gnome_window.packaged_launcher() == launcher
    Path(launcher).chmod(0o644)
    assert gnome_window.packaged_launcher() is None  # not something to run
    (tmp_path / "python" / gnome_window.PACKAGE_FILE).write_text("not json")
    assert gnome_window.packaged_launcher() is None


def test_the_launcher_runs_the_window_by_itself() -> None:
    launcher = "/opt/talkies/bin/talkies-window"
    assert gnome_window.command(launcher, URL, "notes") == [
        launcher,
        "--base",
        URL,
        "--page",
        "notes",
    ]


def test_a_packaged_install_shows_the_window_only_through_its_launcher(
    tmp_path, monkeypatch
) -> None:
    launcher = _packaged(tmp_path, monkeypatch)
    probed: list[list[str]] = []

    def run(args, **_):
        probed.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(gnome_window, "_run", run)
    assert gnome_window.find_python({}) == launcher
    assert probed == [[launcher, "--check"]]  # never the system Python on its own
    monkeypatch.setattr(gnome_window, "_run", lambda args, **_: SimpleNamespace(returncode=1))
    monkeypatch.setattr(gnome_window, "_checked", {})
    assert gnome_window.find_python({}) is None  # no fallback that would lose the sandbox


def test_a_packaged_install_asks_its_launcher_about_the_sandbox(tmp_path, monkeypatch) -> None:
    launcher = _packaged(tmp_path, monkeypatch)
    spawned: list[list[str]] = []
    asked: list[list[str]] = []
    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: True)
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: launcher)
    monkeypatch.setattr(gnome_window, "_spawn", lambda args, log: spawned.append(args) or True)
    # This process has no AppArmor profile: its own bwrap probe must not decide.
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: pytest.fail("asked here"))

    def run(args, **_):
        asked.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(gnome_window, "_run", run)
    monkeypatch.setenv(gnome_window.UNSANDBOXED_ENV, "0")
    assert gnome_window.show(URL, "home")
    assert asked == [[launcher, "--check-sandbox"]]
    assert spawned == [[launcher, "--base", URL, "--page", "home"]]
    monkeypatch.setattr(gnome_window, "_run", lambda args, **_: SimpleNamespace(returncode=1))
    assert not gnome_window.show(URL)  # the browser, as the user chose


def test_check_sandbox_answers_from_inside_the_window_process(monkeypatch) -> None:
    assert gnome_window.parse_args(["--check-sandbox"]).check_sandbox
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: True)
    assert gnome_window.main(["--check-sandbox"]) == 0
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: False)
    assert gnome_window.main(["--check-sandbox"]) == 1


def test_sandbox_probe(monkeypatch) -> None:
    monkeypatch.setattr(gnome_window.shutil, "which", lambda name: "/usr/bin/bwrap")
    assert gnome_window.sandbox_works(lambda args, **_: SimpleNamespace(returncode=0))
    assert not gnome_window.sandbox_works(lambda args, **_: SimpleNamespace(returncode=1))
    monkeypatch.setattr(gnome_window.shutil, "which", lambda name: None)
    assert gnome_window.sandbox_works(lambda args, **_: pytest.fail("no bwrap to run"))


def test_register_fonts_adds_each_bundled_face_for_this_process(monkeypatch, tmp_path) -> None:
    for name in ("A.ttf", "B.ttf", "notes.txt"):
        (tmp_path / name).write_text("")
    added: list[bytes] = []

    class AddFile:  # a ctypes function: typed, then called with (config, path)
        argtypes = restype = None

        def __call__(self, config, path):
            added.append(path)
            return 1

    monkeypatch.setattr(
        gnome_window.ctypes, "CDLL", lambda name: SimpleNamespace(FcConfigAppFontAddFile=AddFile())
    )
    registered = gnome_window.register_fonts(tmp_path)
    assert [Path(p).name for p in registered] == ["A.ttf", "B.ttf"]
    assert [Path(p.decode()).name for p in added] == ["A.ttf", "B.ttf"]


def test_bundled_fonts_are_where_the_window_looks() -> None:
    names = {path.name for path in gnome_window.FONTS_DIR.glob("*.ttf")}
    assert "AtkinsonHyperlegibleNext.ttf" in names
    icon = gnome_window.ICONS_DIR / "hicolor/scalable/actions/talkies-insights-symbolic.svg"
    assert icon.is_file()


# -- the bridge


def make_bridge() -> tuple[Bridge, list[str], list[str]]:
    loads: list[str] = []
    scripts: list[str] = []
    bridge = Bridge(load_url=loads.append, run=scripts.append, key=lambda: None)
    return bridge, loads, scripts


def test_first_open_loads_the_page_asked_for() -> None:
    bridge, loads, scripts = make_bridge()
    bridge.open(None, "history")
    assert loads == ["http://127.0.0.1:8765/?shell=native&skin=gnome#history"]
    assert scripts == []


def test_bringing_it_forward_on_the_same_page_does_not_route() -> None:
    bridge, loads, scripts = make_bridge()
    bridge.open(URL, "history")
    bridge.receive({"page": "history"})
    bridge.open(URL, "history")
    bridge.open(None, None)
    assert len(loads) == 1 and scripts == []


def test_another_page_is_routed_in_the_page() -> None:
    bridge, loads, scripts = make_bridge()
    bridge.open(URL, None)
    bridge.receive({"page": "home"})
    bridge.open(URL, "meetings")
    assert len(loads) == 1
    assert scripts == ["typeof go === 'function' && go(\"meetings\")"]
    assert bridge.page == "meetings"


def test_a_page_asked_for_while_loading_is_visited_once_ready() -> None:
    bridge, _loads, scripts = make_bridge()
    bridge.open(URL, None)
    bridge.go("dictionary")
    assert scripts == []
    bridge.receive({"page": "home"})
    assert scripts == ["typeof go === 'function' && go(\"dictionary\")"]
    bridge.receive({"page": "dictionary"})
    assert bridge.pending is None and bridge.page == "dictionary"


def test_a_new_dashboard_address_reloads_and_others_are_ignored() -> None:
    bridge, loads, _ = make_bridge()
    bridge.open(URL, None)
    bridge.receive({"page": "home"})
    bridge.open("http://127.0.0.1:9000/", "notes")
    assert loads[-1] == "http://127.0.0.1:9000/?shell=native&skin=gnome#notes"
    bridge.open("http://example.com:9000/", None)
    assert len(loads) == 2 and bridge.base == "http://127.0.0.1:9000/"


def test_a_new_dashboard_drops_the_page_queued_for_the_old_one() -> None:
    # History asked for while the first load ran, then the window reopened on a new dashboard
    # for Notes: Notes is what the new load shows, and its first message must not replay History.
    bridge, loads, scripts = make_bridge()
    bridge.open(URL, None)
    bridge.go("history")
    bridge.open("http://127.0.0.1:9000/", "notes")
    bridge.receive({"page": "notes"})
    assert loads[-1] == "http://127.0.0.1:9000/?shell=native&skin=gnome#notes"
    assert scripts == [] and bridge.page == "notes" and bridge.pending is None


def test_a_toast_on_its_own_keeps_the_sub_page_and_its_back_button() -> None:
    # The page posts a toast as its own message ({toast}), as it does from a narrow transcript.
    bridge, _, scripts = make_bridge()
    bridge.receive({"page": "history", "title": "Slack", "subtitle": "Today", "back": True})
    bridge.receive({"toast": {"text": "Copied", "tone": "ok"}})
    assert bridge.back and bridge.heading() == ("Slack", "Today")
    assert bridge.page == "history" and bridge.toasts == ["Copied"]
    # One with a button is the page's Undo; any other command is only a line.
    offer = {
        "text": "Discarded",
        "tone": "ok",
        "button": "Undo",
        "command": "undo",
        "keys": "Ctrl+Z",
    }
    bridge.receive({"toast": offer})
    bridge.receive({"toast": {**offer, "command": "updates"}})
    assert bridge.offers == [("Discarded", "Undo", "undo")]
    assert bridge.toasts == ["Copied", "Discarded"]
    # Nor is a toast the page saying it is ready for a page asked for while it loads.
    waiting, _, scripts = make_bridge()
    waiting.open(URL, None)
    waiting.go("notes")
    waiting.receive({"toast": "Copied"})
    assert scripts == [] and waiting.pending == "notes" and not waiting.ready


def test_an_error_is_told_apart_from_what_passes() -> None:
    # It is shown until it is dismissed: the only word on a setting that went back.
    bridge, _, _ = make_bridge()
    bridge.receive({"toast": {"text": "Couldn’t save that", "tone": "error"}})
    bridge.receive({"toast": {"text": "Copied", "tone": "ok"}})
    assert bridge.errors == ["Couldn’t save that"] and bridge.toasts == ["Copied"]


def test_the_page_loads_only_once_the_address_answers_as_talkies() -> None:
    asked: list[tuple[str, object]] = []
    loads: list[str] = []
    bridge = Bridge(
        load_url=loads.append,
        run=lambda s: None,
        check=lambda b, then: asked.append((b, then)),
        key=lambda: None,
    )
    bridge.open(URL, "history")
    assert loads == [] and asked[0][0] == URL
    asked[0][1](True)
    assert loads == ["http://127.0.0.1:8765/?shell=native&skin=gnome#history"]
    # Another program on the port: nothing is loaded, and Talkies shows as not responding.
    bridge.open("http://127.0.0.1:9000/", None)
    asked[1][1](False)
    assert len(loads) == 1 and bridge.status.state == "offline"
    # An answer for an address since replaced is ignored.
    bridge.open("http://127.0.0.1:9001/", None)
    bridge.open("http://127.0.0.1:9002/", None)
    asked[2][1](True)
    assert len(loads) == 1
    asked[3][1](True)
    assert loads[-1] == "http://127.0.0.1:9002/?shell=native&skin=gnome#history"


def test_is_dashboard_knows_talkies_from_another_local_server() -> None:
    import http.server
    import threading

    token = "k" * 43
    talkies = dashboard.start_dashboard(object(), port=0, token=token)

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # An impostor that answers as Talkies' old health check did.
            body = (
                b'{"ok": true, "build": "x", "service": {}, "proof": "00"}'
                if self.path.startswith("/api/health")
                else b"<html>other</html>"
            )
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert gnome_window.is_dashboard(talkies.url, token)
        assert not gnome_window.is_dashboard(talkies.url, "w" * 43)  # another launch's key
        assert not gnome_window.is_dashboard(f"http://127.0.0.1:{other.server_address[1]}/", token)
    finally:
        talkies.shutdown()
        other.shutdown()
        other.server_close()
    port = other.server_address[1]
    assert not gnome_window.is_dashboard(f"http://127.0.0.1:{port}/", token, timeout=1)

    # Something on the port that doesn't speak HTTP.
    import socket

    raw = socket.create_server(("127.0.0.1", 0))

    def babble() -> None:
        conn, _ = raw.accept()
        with conn:
            conn.recv(1024)
            conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")

    threading.Thread(target=babble, daemon=True).start()
    try:
        assert not gnome_window.is_dashboard(f"http://127.0.0.1:{raw.getsockname()[1]}/", token)
    finally:
        raw.close()


def test_is_dashboard_refuses_a_listener_that_relays_the_health_check() -> None:
    # Another account's listener on another loopback port forwards the window's check to the
    # real dashboard: the proof it relays covers the real port, not the relay's.
    import http.server
    import threading
    import urllib.request

    token = "k" * 43
    talkies = dashboard.start_dashboard(object(), port=0, token=token)
    real = talkies.server.server_address[1]

    class Relay(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            with urllib.request.urlopen(f"http://127.0.0.1:{real}{self.path}") as answer:
                body = answer.read()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    relay = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    try:
        assert gnome_window.is_dashboard(talkies.url, token)
        assert not gnome_window.is_dashboard(f"http://127.0.0.1:{relay.server_address[1]}/", token)
    finally:
        talkies.shutdown()
        relay.shutdown()
        relay.server_close()


def test_receive_takes_counts_status_and_the_optional_fields() -> None:
    bridge, _, _ = make_bridge()
    changes: list[bool] = []
    bridge.changed = lambda: changes.append(True)
    bridge.receive(
        {
            "page": "history",
            "counts": {"history": "1,899", "dictionary": 18},
            "status": {"state": "recording", "title": "Listening", "detail": "Let go to paste"},
            "title": "Slack",
            "subtitle": "Today at 21:12",
            "back": True,
            "gradient": "subtle",
        }
    )
    bridge.receive({"toast": {"text": "Copied"}})
    assert bridge.page == "history" and bridge.ready and changes
    assert bridge.counts == {"history": "1,899", "dictionary": "18"}
    assert bridge.status == Status("recording", "Listening", "Let go to paste")
    assert bridge.heading() == ("Slack", "Today at 21:12") and bridge.back
    assert bridge.gradient == "subtle" and bridge.toasts == ["Copied"]
    bridge.receive({"page": "nowhere", "gradient": "neon"})
    assert bridge.page == "history" and bridge.gradient == "subtle"
    assert bridge.heading() == ("History", "") and not bridge.back


def test_receive_ignores_what_is_not_a_message() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive("hello")
    bridge.receive(None)
    assert not bridge.ready


def test_going_to_a_section_drops_the_sub_page_heading() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive({"page": "history", "title": "Slack", "back": True})
    bridge.go("insights")
    assert bridge.heading() == ("Insights", "") and not bridge.back


def test_failure_says_talkies_is_not_responding() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive({"page": "home"})
    bridge.failed()
    assert bridge.status.state == "offline" and bridge.status.title == "Not running"
    assert not bridge.ready


def test_heading_dates_home_and_names_preferences() -> None:
    bridge, _, _ = make_bridge()
    sunday = time.strptime("2026-12-06", "%Y-%m-%d")
    assert bridge.heading(sunday) == ("Home", "Sunday 6 December")
    bridge.page = "settings"
    assert bridge.heading() == ("Preferences", "")


# -- look


def test_field_css_follows_the_spec_gradient_and_its_settings() -> None:
    rich = gnome_window.field_css(False)
    assert "radial-gradient(ellipse 60% 70% at 0% 0%, #BFE5E4 0%" in rich
    assert "linear-gradient(180deg, #E6F0EE 0%, #F0EEE9 38%, #F1ECE6 100%)" in rich
    subtle = gnome_window.field_css(False, "subtle")
    assert "#BFE5E4" not in subtle and "radial-gradient" in subtle
    assert gnome_window.field_css(True, "off") == (
        "background-color: #141D1F; background-image: none;"
    )
    grained = gnome_window.field_css(True, "rich", "data:image/png;base64,AAAA")
    assert grained.count("url(") == 1 and "background-blend-mode: overlay, normal" in grained


def test_tone_halves_saturation_and_keeps_grey() -> None:
    assert gnome_window._tone("#808080", 0.5) == "#808080"
    assert gnome_window._tone("#FF0000", 0.5) == "#BF4040"


def test_grain_is_a_png_of_the_asked_size() -> None:
    png = gnome_window.grain_png(size=8)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert int.from_bytes(png[16:20], "big") == 8 == int.from_bytes(png[20:24], "big")
    assert gnome_window.grain_url().startswith("data:image/png;base64,")


def test_window_css_sets_the_type_and_the_sidebar_wash() -> None:
    light = gnome_window.window_css(False)
    dark = gnome_window.window_css(True)
    assert 'font-family: "Atkinson Hyperlegible Next"' in light
    assert "rgba(255,255,255,0.5)" in light and "rgba(255,255,255,0.04)" in dark
    assert "@define-color accent_bg_color #85CED1;" in dark


def test_bigger_text_makes_all_of_the_windows_own_text_bigger() -> None:
    sizes = [
        [float(size) for size in re.findall(r"font-size: ([\d.]+)px", css)]
        for css in (gnome_window.window_css(False), gnome_window.window_css(False, size=2.0))
    ]
    assert sizes[0] and sizes[1] == [size * 2 for size in sizes[0]]


def test_the_text_size_is_kept_between_starts(tmp_path: Path) -> None:
    path = tmp_path / "talkies" / "text-size"
    assert gnome_window.load_text_size(path) == 1
    size = 1.0
    for expected in (1.1, 1.25, 1.5, 1.75, 2, 2):
        size = gnome_window.next_text_size(size, 1)
        assert size == expected
    gnome_window.save_text_size(size, path)
    assert gnome_window.load_text_size(path) == 2
    assert gnome_window.next_text_size(size, -1) == 1.75
    assert gnome_window.next_text_size(size, 0) == 1 == gnome_window.next_text_size(1.0, -1)
    path.write_text("40")
    assert gnome_window.load_text_size(path) == 1
    assert gnome_window.text_size_path({"XDG_STATE_HOME": str(tmp_path)}) == path


def test_sections_match_the_page_keys() -> None:
    assert gnome_window.SECTION_KEYS == (
        "home",
        "history",
        "notes",
        "meetings",
        "insights",  # after a space: what shapes what was said
        "dictionary",
        "modes",
        "shortcuts",
        "settings",
    )


# -- the package opens it


def test_open_dashboard_on_linux_tries_the_talkies_window_first(monkeypatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(
        gnome_window, "show", lambda url, page=None, log=None: shown.append(url) or True
    )
    monkeypatch.setattr(cli, "_default_browser", lambda: pytest.fail("no browser needed"))
    assert cli.open_dashboard(URL)
    assert shown == [URL]


def test_open_dashboard_falls_back_to_the_browser(monkeypatch) -> None:
    launched: list[list[str]] = []
    monkeypatch.setattr(gnome_window, "show", lambda url, page=None, log=None: False)
    monkeypatch.setattr(cli, "_default_browser", lambda: "chromium_chromium.desktop")
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli, "_launch", lambda command: launched.append(command) or True)
    assert cli.open_dashboard(URL)
    assert launched == [["/usr/bin/chromium", f"--app={URL}"]]


def test_dashboard_command_on_linux_opens_the_window(monkeypatch, capsys) -> None:
    shown: list[str] = []
    monkeypatch.setattr(cli, "send_request", lambda *a, **k: {"ok": True, "dashboard_url": URL})
    monkeypatch.setattr(
        gnome_window, "show", lambda url, page=None, log=None: shown.append(url) or True
    )
    assert cli.main(["dashboard"]) == 0
    assert shown == [URL]
    assert URL in capsys.readouterr().out


def test_start_dashboard_with_open_browser_uses_the_window(monkeypatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(
        gnome_window, "show", lambda url, page=None, log=None: shown.append(url) or True
    )
    monkeypatch.setattr(dashboard.webbrowser, "open", lambda url: pytest.fail("no browser"))
    handle = dashboard.start_dashboard(object(), port=0, background=False, open_browser=True)
    try:
        assert shown == [handle.url]
    finally:
        handle.server.server_close()


def test_without_a_sandbox_the_window_still_opens_unless_the_user_chose_the_browser(
    monkeypatch,
) -> None:
    # No browser is needed: where the sandbox can't start (Ubuntu 24.04) the window opens
    # anyway, showing only Talkies' own pages; =0 sends the dashboard to the browser instead.
    monkeypatch.delenv(gnome_window.UNSANDBOXED_ENV, raising=False)
    monkeypatch.setattr(gnome_window.shutil, "which", lambda name: "/usr/bin/bwrap")
    blocked = lambda args, **_: SimpleNamespace(returncode=1)  # noqa: E731
    assert gnome_window.sandbox_allowed(blocked)
    monkeypatch.setenv(gnome_window.UNSANDBOXED_ENV, "0")
    assert not gnome_window.sandbox_allowed(blocked)
    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: True)
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: False)
    monkeypatch.setattr(gnome_window, "_spawn", lambda args, log: pytest.fail("no window"))
    assert not gnome_window.show(URL)  # the caller opens the browser instead
    monkeypatch.setattr(gnome_window, "register_fonts", lambda: None)
    assert gnome_window.main([]) == 3
    assert "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS" not in gnome_window.os.environ


def test_an_inherited_webkit_sandbox_switch_is_cleared(monkeypatch) -> None:
    # Set by whatever started Talkies, WebKit would honour it on its own: the window runs
    # unsandboxed only where the sandbox can't start.
    monkeypatch.delenv(gnome_window.UNSANDBOXED_ENV, raising=False)
    env = {gnome_window.WEBKIT_NO_SANDBOX: "1"}
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: True)
    assert gnome_window.settle_sandbox(env) and env == {}
    monkeypatch.setattr(gnome_window, "sandbox_works", lambda run=None: False)
    env = {gnome_window.WEBKIT_NO_SANDBOX: "1", gnome_window.UNSANDBOXED_ENV: "0"}
    assert not gnome_window.settle_sandbox(env)
    assert gnome_window.WEBKIT_NO_SANDBOX not in env
    env = {}
    assert gnome_window.settle_sandbox(env) and env[gnome_window.WEBKIT_NO_SANDBOX] == "1"
    monkeypatch.setenv(gnome_window.UNSANDBOXED_ENV, "0")
    # main() refuses before WebKit loads, with the inherited switch gone.
    monkeypatch.setenv(gnome_window.WEBKIT_NO_SANDBOX, "1")
    monkeypatch.setattr(gnome_window, "register_fonts", lambda: None)
    assert gnome_window.main([]) == 3
    assert gnome_window.WEBKIT_NO_SANDBOX not in gnome_window.os.environ


def test_the_check_wants_the_apis_the_window_uses() -> None:
    def lib(**names):
        return SimpleNamespace(**names)

    gtk = lib(CssProvider=lib(load_from_string=object()), UriLauncher=object())
    adw = lib(
        AlertDialog=object(),
        NavigationSplitView=object(),
        ToolbarView=object(),
        Breakpoint=object(),
    )
    webkit = lib(NetworkSession=lib(new_ephemeral=object()))
    assert gnome_window.missing_apis(gtk, adw, webkit) == []
    # GTK 4.10 and libadwaita 1.4: the browser instead.
    old_gtk = lib(CssProvider=lib(load_from_data=object()), UriLauncher=object())
    old_adw = lib(NavigationSplitView=object(), ToolbarView=object(), Breakpoint=object())
    assert gnome_window.missing_apis(old_gtk, old_adw, webkit) == [
        "Gtk.CssProvider.load_from_string",
        "Adw.AlertDialog",
    ]


# -- the live panel (--live-panel)


def test_the_live_panel_loads_the_compact_live_page() -> None:
    assert gnome_window.live_panel_url(URL, "k" * 40) == (
        f"{URL}?compact=1&skin=gnome#t={'k' * 40}&page=live"
    )
    assert gnome_window.live_panel_url(URL) == f"{URL}?compact=1&skin=gnome#live"


def test_the_live_panel_is_asked_for_on_the_command_line() -> None:
    assert gnome_window.parse_args(["--live-panel"]).live_panel == "toggle"
    assert gnome_window.parse_args(["--live-panel", "show"]).live_panel == "show"
    assert gnome_window.parse_args(["--live-panel=show"]).live_panel == "show"
    assert gnome_window.parse_args(["--live-panel=nonsense"]).live_panel == "toggle"
    options = gnome_window.parse_args(["--base", URL, "--live-panel", "--page", "history"])
    assert (options.base, options.live_panel, options.page) == (URL, "toggle", "history")
    assert gnome_window.parse_args(["--base", URL]).live_panel is None
    args = gnome_window.command("/usr/bin/python3", URL, None, "toggle")
    assert args[3:] == ["--base", URL, "--live-panel", "toggle"]
    # Its own application: it never takes over the Talkies window's single instance.
    assert gnome_window.LIVE_PANEL_APP_ID != gnome_window.APP_ID


def test_show_launches_the_live_panel(monkeypatch) -> None:
    spawned: list[list[str]] = []
    monkeypatch.setattr(gnome_window, "wanted", lambda env=None: True)
    monkeypatch.setattr(gnome_window, "sandbox_allowed", lambda run=None, via=None: True)
    monkeypatch.setattr(gnome_window, "find_python", lambda env=None: "/usr/bin/python3")
    monkeypatch.setattr(gnome_window, "_spawn", lambda args, log: spawned.append(args) or True)
    assert gnome_window.show(URL, live_panel="show")
    assert spawned == [gnome_window.command("/usr/bin/python3", URL, None, "show")]


def test_the_live_panel_runs_on_x11_where_there_is_one() -> None:
    # GNOME's Wayland session has Xwayland (DISPLAY): there the panel may stay on top.
    assert gnome_window.live_panel_backend({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}) == (
        "x11"
    )
    assert gnome_window.live_panel_backend({"DISPLAY": ":0"}) == "x11"
    # Wayland alone, or the user's own choice: left to GTK.
    assert gnome_window.live_panel_backend({"WAYLAND_DISPLAY": "wayland-0"}) is None
    assert gnome_window.live_panel_backend({"DISPLAY": ":0", "GDK_BACKEND": "wayland"}) is None


def test_the_live_panel_asks_the_window_manager_to_keep_it_on_top() -> None:
    event = gnome_window.above_message(0x3A00007, wm_state=301, above=302, sticky=303)
    message = event.xclient
    assert (message.type, message.window, message.message_type, message.format) == (
        33,  # ClientMessage
        0x3A00007,
        301,
        32,
    )
    # _NET_WM_STATE_ADD, above, on every workspace, asked by an application.
    assert list(message.data) == [1, 302, 303, 1, 0]


def test_the_live_panel_keeps_its_size(tmp_path: Path) -> None:
    path = tmp_path / "talkies" / "live-panel-size"
    assert gnome_window.load_live_panel_size(path) == (360, 520)
    gnome_window.save_live_panel_size(420, 640, path)
    assert gnome_window.load_live_panel_size(path) == (420, 640)
    path.write_text("9 99999")
    assert gnome_window.load_live_panel_size(path) == (360, 520)
    assert gnome_window.live_panel_size_path({"XDG_STATE_HOME": str(tmp_path)}) == path


def test_the_window_s_keys_go_to_the_page_s_commands(tmp_path) -> None:
    from test_web_app import run_page

    from talkies.gnome_window import COMMAND_KEYS

    bridge, _, scripts = make_bridge()
    bridge.open(URL, None)
    bridge.command("note")
    assert scripts == []  # nothing to do it yet
    bridge.command("page meetings")
    assert bridge.pending == "meetings"
    bridge.receive({"page": "meetings"})
    bridge.command("page history")
    assert "talkiesCommand" in scripts[-1] and '"page history"' in scripts[-1]

    # Each is one of the page's, on the key the page shows for it.
    known = run_page(
        tmp_path,
        "return Object.fromEntries(allCommands().map((one) => [one.id, one.keys || []]));",
        search="?shell=native&skin=gnome",
    )
    named = {"mod+[": "bracketleft", "mod+,": "comma", "mod+/": "slash"}
    for _action, command, keys in COMMAND_KEYS:
        shown = [
            "<Control>" + named.get(key, key.removeprefix("mod+").replace("shift+", "<Shift>"))
            for key in known[command]
            if key.startswith("mod+")
        ]
        assert set(shown) & set(keys), (command, shown, keys)
    every = [key for _action, _command, keys in COMMAND_KEYS for key in keys]
    assert len(every) == len(set(every))


def test_the_window_steps_back_while_the_palette_is_open_and_keeps_its_sub_page() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive({"page": "history", "title": "Slack", "back": True})
    bridge.receive({"aside": True})
    assert bridge.aside and bridge.back and bridge.heading()[0] == "Slack"
    bridge.receive({"aside": False, "taken": True})
    assert not bridge.aside


def test_access_checklist_blocks_background_navigation_until_closed() -> None:
    bridge, loads, scripts = make_bridge()
    bridge.open(URL, "history")
    bridge.receive({"page": "history", "title": "Slack", "back": True})
    bridge.receive({"accessSheet": True})
    for command in ("note", "file", "page settings", "back", "palette"):
        bridge.command(command)
    bridge.go("meetings")
    bridge.open(None, "notes")
    assert scripts == [] and len(loads) == 1
    assert bridge.page == "history" and bridge.heading()[0] == "Slack" and bridge.back
    bridge.receive({"accessSheet": False})
    bridge.command("page settings")
    assert 'talkiesCommand("page settings")' in scripts[-1]
    bridge.go("notes")
    assert bridge.page == "notes" and 'go("notes")' in scripts[-1]


def test_access_checklist_remeasures_insets_after_resize_without_changing_page() -> None:
    bridge, _, scripts = make_bridge()
    bridge.receive({"page": "history", "title": "Slack", "back": True})
    dimensions = iter(((250.0, 47.5), (0.0, 46.0), (-1.0, -1.0)))
    bridge.access_insets = lambda: next(dimensions)
    for _ in range(3):
        bridge.receive({"accessSheet": True})
    assert scripts == [
        "typeof accessInsets === 'function' && accessInsets(250, 47.5)",
        "typeof accessInsets === 'function' && accessInsets(0, 46)",
        "typeof accessInsets === 'function' && accessInsets(0, 0)",
    ]
    assert bridge.page == "history" and bridge.heading()[0] == "Slack" and bridge.back
    bridge.receive({"accessSheet": False})
    assert len(scripts) == 3


def test_reload_releases_the_access_checklist_before_loading_new_page() -> None:
    bridge, loads, _ = make_bridge()
    changed = []
    bridge.changed = lambda: changed.append(bridge.access_sheet)
    bridge.receive({"accessSheet": True})
    assert not bridge.ready
    bridge.receive({"reload": True})
    assert not bridge.access_sheet and not bridge.aside
    assert changed == [True, False] and len(loads) == 1


def test_access_checklist_closing_keeps_the_existing_palette_state() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive({"aside": True})
    bridge.receive({"accessSheet": True})
    bridge.receive({"accessSheet": False})
    assert bridge.aside and not bridge.access_sheet
    bridge.receive({"aside": False})
    assert not bridge.aside


def test_connection_recovery_removes_only_the_matching_queued_error() -> None:
    bridge, _, _ = make_bridge()
    bridge.receive({"toast": {"text": "Talkies isn’t answering", "tone": "error"}})
    bridge.receive({"toast": {"text": "Couldn’t save the change", "tone": "error"}})
    bridge.receive({"toast": {"text": "Copied", "tone": "ok"}})
    bridge.receive({"connectionRestored": True})
    assert bridge.errors == ["Couldn’t save the change"]
    assert bridge.toasts == ["Copied"] and bridge.connection_restored
