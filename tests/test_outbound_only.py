"""Nothing connects, opens a link or starts a cloud program except through outbound.py.

The window tells people what left their computer. That is a promise, and one forgotten request
would make it false, so this reads the source of every module and fails on a new way out. If it
failed on your change, the fix is almost always to go through outbound.py:

    with outbound.leave(outbound.Trip("fetched", "GitHub", why="update")):
        with outbound.urlopen(request, timeout=10) as response: ...

Only when what you added can't reach past this computer does it belong in a table below, with the
reason in words.
"""

from __future__ import annotations

import ast
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[1] / "src" / "talkies"

# Libraries that can reach the network -> who may import them, and why that isn't a way out.
LIBRARIES = {
    "aiohttp", "asyncio", "ftplib", "http.client", "http.server", "httpx", "huggingface_hub",
    "imaplib", "paramiko", "poplib", "requests", "smtplib", "socket", "socketserver", "ssl",
    "telnetlib", "urllib.request", "urllib3", "webbrowser", "websocket", "websockets",
    "xmlrpc.client",
}  # fmt: skip
MAY_IMPORT = {
    "outbound.py": {
        "http.client": "the door itself",
        "ssl": "the door itself",
        "urllib.request": "the door itself",
    },
    "answerers.py": {
        "urllib.request": "builds the request; writeup._fetch_json sends it to 127.0.0.1",
    },
    "assemblyai.py": {"http.client": "an exception’s name, requests use outbound.https"},
    "calendars.py": {
        "http.client": "an exception's name",
        "urllib.request": "builds the request; outbound.urlopen sends it",
    },
    "cli.py": {
        "socket": "the service's Unix socket",
        "webbrowser": "opens Talkies' own window page, on this computer",
    },
    "client.py": {"socket": "the service's Unix socket"},
    "daemon.py": {"socket": "listens on its Unix socket"},
    "dashboard.py": {
        "http.server": "the window's page, on 127.0.0.1 alone",
        "webbrowser": "opens Talkies' own window page, on this computer",
    },
    "destinations.py": {
        "http.client": "a webhook on this computer; the rest is outbound.https",
        "ssl": "the certificates for outbound.https",
    },
    "diarize.py": {"huggingface_hub": "inside outbound.download"},
    "gnome_window.py": {
        "http.client": "an exception's name",
        "urllib.request": "asks Talkies' own page, on 127.0.0.1, whether it is up",
    },
    "nano.py": {"huggingface_hub": "inside outbound.download"},
    "meaning.py": {"huggingface_hub": "inside outbound.download"},
    "nemotron.py": {"huggingface_hub": "inside outbound.download"},
    "notes_here.py": {
        "http.client": "asks Ollama on 127.0.0.1 to fetch a model, inside its trip",
        "socket": "hangs up on Ollama when that is stopped",
        "urllib.request": "builds a request; writeup._fetch_json sends it to 127.0.0.1",
    },
    "parakeet.py": {"huggingface_hub": "inside outbound.download"},
    "qwen.py": {"huggingface_hub": "inside outbound.download"},
    "shadow.py": {
        "socket": "finds a free port on 127.0.0.1 for llama-server",
        "urllib.request": "builds the request; writeup._fetch_json sends it to 127.0.0.1",
    },
    "speech_model.py": {"huggingface_hub": "inside outbound.download, and the cache's folder"},
    "speech_api.py": {"http.client": "an exception's name, requests use outbound.https"},
    "transcriber.py": {"huggingface_hub": "looks in the cache"},
    "transforms.py": {"http.client": "an exception's name"},
    "uninstall.py": {"huggingface_hub": "the cache's folder"},
    "updater.py": {
        "http.client": "an exception's name",
        "urllib.request": "builds the request, and refuses a redirect away from GitHub; "
        "outbound.urlopen sends it",
    },
    "writeup.py": {
        "http.client": "a model server on this computer (is_loopback)",
        "socket": "hangs up on that server at the deadline",
        "urllib.request": "builds the request to it",
    },
}

# Calls that connect, download, or open something in another program. Each is made inside a
# ``with outbound.leave(...)`` or ``outbound.download(...)``, or is listed with why it needn't be.
CALLS = {
    "HTTPConnection", "HTTPSConnection", "WhisperModel", "build_opener", "create_connection",
    "download_model", "from_pretrained", "hf_hub_download", "load_model", "open_connection",
    "open_new", "open_new_tab", "open_target", "openURL_", "snapshot_download", "urlopen",
    "urlretrieve",
}  # fmt: skip
MAY_CALL = {
    ("outbound.py", "https"): "only while a trip is open (_under_way)",
    ("outbound.py", "urlopen"): "only while a trip is open (_under_way)",
    ("destinations.py", "_open"): "http:// is refused unless it is this computer (_is_loopback); "
    "deliver has the trip open around it",
    ("writeup.py", "_fetch_json"): "every address passes is_loopback first, and the port must be "
    "one this user listens on",
    ("companion.py", "show_file"): "a folder of Talkies' own on this computer, or the one just "
    "written: things.py knows which, and a page can only name them",
    ("gnome_window.py", "is_dashboard"): "127.0.0.1, no proxy, no redirects",
    ("macos_app.py", "_define_ui.open_url"): "System Settings, and links in the page, which has "
    "none that leave (test_the_window_reaches_only_this_computer)",
    ("macos_live_panel.py", "_define.open_url"): "as macos_app.py",
    ("parakeet.py", "ParakeetTranscriber._load"): "loads a folder that is here",
    ("nano_worker.py", "_Nano.__init__"): "loads a folder that is here, with HF_HUB_OFFLINE=1",
    ("qwen_worker.py", "_Qwen.__init__"): "loads a folder that is here, with HF_HUB_OFFLINE=1",
    ("transcriber.py", "Transcriber.load"): "loads a folder that is here; whisper_tokenizer "
    "refuses one faster-whisper would fetch a tokenizer for",
}

# Programs that reach the network, or open something that does -> who may start them, and why.
PROGRAMS = {
    "brew", "chrome", "claude", "codex", "curl", "firefox", "gh", "gio", "git", "npm", "npx",
    "ollama", "open", "osascript", "pip", "pip3", "rsync", "scp", "ssh", "uv", "uvx", "wget",
    "xdg-open",
}  # fmt: skip
MAY_START = {
    ("answerers.py", "open"): "Ollama or LM Studio, on this Mac, when its button or Write notes "
    "on this Mac is pressed; refused while nothing may be sent, as they look for updates",
    ("cli.py", "open"): "Talkies.app",
    ("cli.py", "xdg-open"): "Talkies' own window page, on this computer",
    ("cli.py", "gio"): "Talkies' own window page, on this computer",
    ("cli.py", "osascript"): "talkies doctor looks whether it is there",
    ("companion.py", "open"): "open_target, whose callers are checked above, and show_file: "
    "Finder at a folder of this Mac",
    ("companion.py", "xdg-open"): "open_target, whose callers are checked above",
    ("companion.py", "gio"): "open_target, whose callers are checked above",
    ("hush.py", "osascript"): "the sound output's mute, and pausing the players on this Mac",
    ("install.py", "open"): "Talkies.app",
    ("macos.py", "open"): "System Settings",
    ("macos.py", "osascript"): "a notification, on this Mac",
    ("macos_window.py", "open"): "Talkies' own window",
    ("terminals.py", "osascript"): "picks the tab of the agent that waits, in Terminal or iTerm2 "
    "on this Mac: the scripts are fixed, and are given only the name of a terminal device",
    ("mcp_install.py", "claude"): "`claude mcp add` and `remove`, which the user typed a command "
    "or pressed a button for: they change Claude Code's own settings and carry no words",
    ("project_names.py", "git"): "lists a repository's files and branches with no protocol "
    "allowed (protocol.allow=never) and no hook run, so it can't fetch",
    ("updater.py", "open"): "the new Talkies.app",
    ("qwen.py", "uv"): "found here; run inside outbound.download (_install)",
}
# Where a cloud program is run by a path that was looked up, not by its name.
MAY_RUN_CLOUD = {
    "run_cli": "records the prompt's trip before giving it",
    "_tool_version": "--version",
    "_run_quietly": "deletes a chat's session (claude purge, codex delete); carries no words",
}

# Every host named in the source, and what it is there for.
HOSTS = {
    "api.github.com": "updater.py, inside its trip",
    "github.com": "the releases' page: outbound.open_target opens it, and the updater's downloads",
    "api.notion.com": "destinations.py, inside deliver's trip",
    "chatgpt.com": "ask_assistant opens it, inside its trip",
    "claude.ai": "ask_assistant opens it, inside its trip",
    "claude.com": "answerers.get opens it, inside its trip",
    "developers.openai.com": "answerers.get opens it, inside its trip",
    "lmstudio.ai": "answerers.get opens it, inside its trip",
    "ollama.com": "answerers.get opens it, inside its trip",
    "docs.astral.sh": "named in a message",
    "hooks.slack.com": "destinations.py checks an address against it",
    "127.0.0.1": "this computer",
    "localhost": "this computer",
}


def _in_a_trip(node: ast.With) -> bool:
    return any(
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr in {"leave", "download"}
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "outbound"
        for item in node.items
        for call in ast.walk(item.context_expr)
    )


class _Reader(ast.NodeVisitor):
    """What in one module could be a way out, as sentences."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.scope: list[str] = []
        self.trips = 0
        self.found: list[str] = []
        self.used: set[tuple[str, ...]] = set()

    def say(self, node: ast.AST, what: str) -> None:
        self.found.append(f"{self.name}:{getattr(node, 'lineno', 0)} {what}")

    def _library(self, node: ast.AST, module: str) -> None:
        parts = module.split(".")
        for size in range(len(parts), 0, -1):
            library = ".".join(parts[:size])
            if library in LIBRARIES:
                if library in MAY_IMPORT.get(self.name, {}):
                    self.used.add(("import", self.name, library))
                else:
                    self.say(node, f"imports {library}")
                return

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._library(node, alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if not node.level and node.module:
            for alias in node.names:  # "from urllib import request" is urllib.request too
                whole = f"{node.module}.{alias.name}"
                self._library(node, whole if whole in LIBRARIES else node.module)

    def _scoped(self, node: ast.AST) -> None:
        self.scope.append(node.name)  # type: ignore[attr-defined]
        trips, self.trips = self.trips, 0  # a function defined in a trip may run after it
        self.generic_visit(node)
        self.trips = trips
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scoped

    def visit_With(self, node: ast.With) -> None:
        trip = _in_a_trip(node)
        self.trips += trip
        self.generic_visit(node)
        self.trips -= trip

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        owner = getattr(func.value, "id", "") if isinstance(func, ast.Attribute) else ""
        where = (self.name, ".".join(self.scope))
        only_looks = any(
            word.arg == "local_files_only"
            and isinstance(word.value, ast.Constant)
            and word.value.value is True
            for word in node.keywords
        )
        if name in CALLS and owner not in {"self", "outbound"} and not only_looks:
            if where in MAY_CALL:
                self.used.add(("call", *where))
            elif not self.trips:
                self.say(node, f"calls {name} outside a trip")
        if owner == "subprocess" and self.name == "llm/cli.py":
            if self.scope[-1] in MAY_RUN_CLOUD:
                self.used.add(("cloud", self.scope[-1]))
            else:
                self.say(node, "runs a cloud program")
        if name in {"which", "find_cli"} and node.args:
            self._program(node, node.args[0])
        self.generic_visit(node)

    def visit_List(self, node: ast.List) -> None:
        if len(node.elts) > 1:  # a command line
            self._program(node, node.elts[0])
        self.generic_visit(node)

    def _program(self, node: ast.AST, value: ast.expr) -> None:
        if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
            return
        program = os.path.basename(value.value)
        if program not in PROGRAMS:
            return
        if (self.name, program) in MAY_START:
            self.used.add(("start", self.name, program))
        else:
            self.say(node, f"starts {program}")

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            for host in re.findall(r"\b(?:https?|wss?|claude)://([\w-]+(?:\.[\w-]+)*)", node.value):
                if host in HOSTS:
                    self.used.add(("host", host))
                else:
                    self.say(node, f"names {host}")


def ways_out(source: str, name: str = "new.py") -> list[str]:
    reader = _Reader(name)
    reader.visit(ast.parse(source))
    return reader.found


def test_no_module_reaches_the_network_but_through_outbound() -> None:
    found: list[str] = []
    used: set[tuple[str, ...]] = set()
    for path in sorted(SOURCE.rglob("*.py")):
        reader = _Reader(path.relative_to(SOURCE).as_posix())
        reader.visit(ast.parse(path.read_text(encoding="utf-8")))
        found += reader.found
        used |= reader.used
    assert not found, "go through outbound.py (see this file's docstring):\n" + "\n".join(found)
    # And nothing listed that is no longer there: an old exemption would hide a new way out.
    listed = {("import", name, library) for name in MAY_IMPORT for library in MAY_IMPORT[name]}
    listed |= {("call", *where) for where in MAY_CALL}
    listed |= {("start", *where) for where in MAY_START}
    listed |= {("cloud", name) for name in MAY_RUN_CLOUD} | {("host", host) for host in HOSTS}
    assert listed == used, f"no longer needed: {sorted(listed - used)}"


@pytest.mark.parametrize(
    "source",
    [
        "import requests",
        "import urllib.request as r",
        "from urllib import request",
        "from urllib.request import urlopen",
        "import httpx",
        "import socket",
        "def f():\n    from huggingface_hub import hf_hub_download",
        "import webbrowser",
        "client.urlopen('x')",
        "open_target(link)",
        "with outbound.leave(trip):\n    def later():\n        open_target(link)",
        "snapshot_download(repo, local_files_only=offline)",
        "subprocess.run(['curl', '-s', address])",
        "subprocess.run(['/usr/bin/open', address])",
        "subprocess.run([shutil.which('claude'), '-p'])",
        "shutil.which('xdg-open')",
        "PAGE = 'https://example.com/updates.json'",
        "WhisperModel('small')",
    ],
)
def test_a_new_way_out_is_noticed(source) -> None:
    assert ways_out(source)


@pytest.mark.parametrize(
    "source",
    [
        "with outbound.leave(trip):\n    open_target(link)",
        "with outbound.leave(trip), outbound.urlopen(request, timeout=5) as r:\n    r.read()",
        "with outbound.download('x', offline=offline):\n    hf_hub_download(repo, name)",
        "snapshot_download(repo, local_files_only=True)",
        "HOME = 'http://127.0.0.1:8765/'",
        "subprocess.run(['ffmpeg', '-i', path])",
        "from pathlib import Path",
    ],
)
def test_what_stays_here_passes(source) -> None:
    assert ways_out(source) == []


# Programs of Talkies' own that run on the system's Python for GTK, or read another app's files:
# they load no library that could connect by itself, and what they do is read above.
NO_GUARD = {
    "decode.py",  # it lets FFmpeg open files only (protocol_whitelist)
    "eds_calendar.py", "gnome_window.py", "gtk_pill.py", "importers/wispr.py", "keylayout.py",
    "linux_clipboard.py", "linux_context.py", "linux_tray.py", "wayland_helper.py", "wispr.py",
    "x11_owner.py",
}  # fmt: skip


def test_every_process_that_loads_a_model_refuses_connections_without_a_trip() -> None:
    """The guard holds in the process that sets it up, not in one that process starts."""

    programs = {
        str(path.relative_to(SOURCE)): path.read_text(encoding="utf-8")
        for path in SOURCE.rglob("*.py")
        if '__name__ == "__main__"' in path.read_text(encoding="utf-8")
    }
    guarded = {
        name
        for name, source in programs.items()
        if re.search(r"^    (outbound\.)?(guard|stay_here)\(\)", source, re.MULTILINE)
    }
    assert {"cli.py", "diarize.py", "engine_process.py", "nano_worker.py"} <= guarded
    assert set(programs) - guarded == NO_GUARD, "call outbound.guard() as it starts"


def test_only_the_cloud_runner_starts_a_cloud_program() -> None:
    assert ways_out("def chat():\n    subprocess.run(argv)", "llm/cli.py")
    assert not ways_out("def run_cli():\n    subprocess.Popen(argv)", "llm/cli.py")


def test_the_window_reaches_only_this_computer() -> None:
    """The page asks its own service and nothing else: no other address, no other way to ask."""

    web = SOURCE / "web"
    scripts = {path.name: path.read_text(encoding="utf-8") for path in web.rglob("*.js")}
    for name, text in scripts.items():
        for way in (
            "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "RTCPeerConnection",
            "window.open", "importScripts", "serviceWorker", "<iframe", "<form action",
        ):  # fmt: skip
            assert way not in text, f"{name} uses {way}"
        assert "fetch(" not in text or name in {"http.js", "audio.js"}, f"{name} calls fetch"
        # A link the page opens leaves without the record: ask the service to (open_target).
        assert not re.search(r"""(?:href|src|action)=\\?["'](?:https?:)?//""", text), name
    for call in re.findall(r"fetch\(([^,)]+)", scripts["http.js"] + scripts["audio.js"]):
        assert call in {"path", "audioUrl(item"}, call
    page = (web / "index.html").read_text(encoding="utf-8") + (web / "app.css").read_text("utf-8")
    addresses = set(re.findall(r"https?://[\w.-]+", page))
    assert addresses <= {"http://www.w3.org"}  # the name of SVG, in pictures drawn inline


def test_the_native_code_reaches_only_this_computer() -> None:
    for path in (SOURCE / "native").glob("*.swift"):
        text = path.read_text(encoding="utf-8")
        assert set(re.findall(r"https?://[\w.-]+", text)) <= {"http://127.0.0.1"}, path.name
        for way in ("NWConnection", "CFSocket", "CFStream", "Process()", "NSAppleScript"):
            assert way not in text, f"{path.name} uses {way}"
        # The window asks whether its own page is up, at 127.0.0.1 and nowhere else.
        assert text.count("URLSession(") == (path.name == "window.swift"), path.name


def test_a_playlist_among_the_files_to_transcribe_fetches_nothing(tmp_path) -> None:
    """FFmpeg's own sockets are out of the guard's sight. A playlist names addresses, and FFmpeg
    follows them when it is handed an open file, but not when it is given a path, as here."""

    from faster_whisper.audio import decode_audio

    asked: list[str] = []

    class Listener(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            asked.append(self.path)
            self.send_error(404)

        def log_message(self, *_args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Listener) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}/words.ts"
        for name in ("call.m3u8", "call.wav"):
            playlist = tmp_path / name
            playlist.write_text(f"#EXTM3U\n#EXTINF:10,\n{address}\n#EXT-X-ENDLIST\n")
            with pytest.raises(Exception):  # noqa: B017, PT011 - whatever FFmpeg calls it
                decode_audio(str(playlist))
        server.shutdown()
    assert asked == []
