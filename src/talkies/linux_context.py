"""What the window being dictated into shows, on Linux, through AT-SPI (the desktop's
accessibility bus): the Linux side of context.py, and of learning from fixes (field_watch.py).

GNOME, KDE and most toolkits (GTK, Qt, Firefox, LibreOffice; Chromium and Electron apps once
accessibility is on) describe their windows on the AT-SPI bus, under X11 and Wayland alike.
Talkies reads the active window there when a dictation starts: the text around the cursor in
the focused field, the window's title, and the text it shows (labels, headings, paragraphs),
nearest first, within a time limit. As on the Mac, only the names and terms in it are used,
for that one dictation, and nothing is stored, logged or sent. Password fields are never read.

AT-SPI comes from PyGObject (``gi``, Atspi 2.0), which Talkies' own Python usually lacks, so
this file runs as a helper under the system Python (python3-gi and gir1.2-atspi-2.0, as on
Ubuntu by default), the way linux_tray.py does: it imports only the standard library, gi,
field_watch.py and atspi_bus.py (why not libatspi itself is said there). A helper per dictation
also keeps a slow or hung app from stalling the service.

    python3 -I linux_context.py read     # prints the parts as a JSON list
    python3 -I linux_context.py watch    # stdin: {"pasted": ...}, then "stop"; prints regions
    python3 -I linux_context.py focus    # the focused window, object and selection, as JSON
    python3 -I linux_context.py around   # the text on each side of the cursor, as JSON
    python3 -I linux_context.py stay     # answers these for as long as a paste takes
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__" and not __package__:
    # As linux_tray.py: never let this folder's modules shadow the standard library, and load
    # the talkies package from here without Talkies' site-packages.
    import importlib.util

    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]
    _spec = importlib.util.spec_from_file_location(
        "talkies", os.path.join(_here, "__init__.py"), submodule_search_locations=[_here]
    )
    assert _spec and _spec.loader
    _package = importlib.util.module_from_spec(_spec)
    sys.modules["talkies"] = _package
    _spec.loader.exec_module(_package)
    from talkies.linux_context import main as _main

    sys.exit(_main(sys.argv[1:]))

import contextlib
import importlib.util
import io
import json
import logging
import select
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

SYSTEM_PYTHON = "/usr/bin/python3"
AROUND_CURSOR = 512
VALUE_LIMIT = 200_000
LABELS = 60
LABEL_CHARACTERS = 4000
AREA_CHARACTERS = 1500
NODES = 400  # elements read for labels, at most
FOCUS_NODES = 3000  # elements looked through for the focused one
DEADLINE = 0.6  # seconds of reading in the helper
READ_TIMEOUT = 3.0  # the whole helper, Python's start included

# AT-SPI role names (Atspi.Role.*.value_nick) whose name or text is what a window shows.
TEXT_ROLES = frozenset(
    {
        "text",
        "entry",
        "paragraph",
        "static",
        "label",
        "heading",
        "caption",
        "document-text",
        "list-item",
        "table-cell",
        "link",
        "page-tab",
        "terminal",
    }
)
SKIP_ROLES = frozenset({"password-text", "menu-bar", "menu", "tool-tip", "application"})


# ---- the daemon's side ------------------------------------------------------------------------


def helper_python(env: dict[str, str] | None = None) -> str | None:
    """A Python with PyGObject: this one, TALKIES_GNOME_PYTHON, or the system's; None if none."""

    env = os.environ if env is None else env
    if importlib.util.find_spec("gi") is not None:
        return sys.executable
    python = env.get("TALKIES_GNOME_PYTHON") or SYSTEM_PYTHON
    return python if os.path.exists(python) else None


def helper_command(python: str, action: str) -> list[str]:
    return [python, "-I", str(Path(__file__).resolve()), action]


class Helper:
    """A helper that stays for several questions, started with the first. A paste looks at the
    field again right before its key: a new process for that would answer with where the keyboard
    was a quarter of a second ago."""

    def __init__(self, popen: Callable[..., Any] = subprocess.Popen) -> None:
        self._popen = popen
        self._process: Any = None

    def ask(self, python: str, args: list[str], timeout: float) -> tuple[bool, str]:
        """Whether it could, and what it says; TimeoutExpired as a process of its own would."""

        if self._process is None:
            self._process = self._popen(
                helper_command(python, "stay"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        try:
            self._process.stdin.write(json.dumps(args).encode() + b"\n")
            self._process.stdin.flush()
        except OSError:  # it has ended: the next question starts another
            self.end(kill=True)
            raise
        until, said = time.monotonic() + timeout, b""
        pipe = self._process.stdout.fileno()
        while not said.endswith(b"\n"):
            ready, _, _ = select.select([pipe], [], [], max(0.0, until - time.monotonic()))
            piece = os.read(pipe, 65536) if ready else b""
            if not piece:  # an app that doesn't answer, or the helper has ended
                self.end(kill=True)
                raise subprocess.TimeoutExpired("linux_context.py stay", timeout)
            said += piece
        answer = json.loads(said)
        return answer["code"] == 0, str(answer["out"])

    def still(self, timeout: float) -> bool | None:
        """Whether the keyboard is still in the field read last; None when none was."""

        if self._process is None:
            return None
        try:
            _ok, said = self.ask("", ["still"], timeout)
            answer = json.loads(said)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            return None
        return answer if isinstance(answer, bool) else None

    def end(self, *, kill: bool = False) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if kill:
            process.kill()
        for pipe in (process.stdin, process.stdout):
            with contextlib.suppress(OSError):
                pipe.close()  # which it ends at
        _ending[:] = [one for one in (*_ending, process) if one.poll() is None]


_ending: list[Any] = []  # helpers told to end, kept until they have
_here = threading.local()  # .helper: the one staying, for the thread that pastes


@contextlib.contextmanager
def staying() -> Iterator[None]:
    """Within it, this thread's questions all go to one helper, which ends with it."""

    if getattr(_here, "helper", None) is not None:
        yield
        return
    _here.helper = helper = Helper()
    try:
        yield
    finally:
        _here.helper = None
        helper.end()


def still_there(timeout: float = READ_TIMEOUT) -> bool | None:
    """Within staying(): whether the keyboard is still in the field that focus() read last. A
    matter of milliseconds. None when it isn't known."""

    helper = getattr(_here, "helper", None)
    return helper.still(timeout) if helper is not None else None


def _ask(python: str, args: list[str], timeout: float, run: Callable[..., Any]) -> tuple[bool, str]:
    """What the helper says to ``args``, and whether it could. Raises as subprocess.run does."""

    helper = getattr(_here, "helper", None)
    if helper is not None and run is subprocess.run:
        return helper.ask(python, args, timeout)
    done = run(
        [*helper_command(python, args[0]), *args[1:]],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return done.returncode == 0, done.stdout or ""


WATCH_LIMIT = 75.0  # seconds a watch helper may live (field_watch.WATCH_SECONDS and some)


def window_pid(window: str | None, run: Callable[..., Any] = subprocess.run) -> int | None:
    """The process that owns the X11 window ``window`` (the one dictated into), or None."""

    if not window:
        return None
    try:
        done = run(
            ["xdotool", "getwindowpid", str(window)],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
        return int(done.stdout.strip()) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def read(
    window: str | None = None,
    *,
    timeout: float = READ_TIMEOUT,
    run: Callable[..., Any] = subprocess.run,
) -> list[str]:
    """The active window's text parts (see the module's description); [] when AT-SPI or the
    system Python's gi is missing, or the helper takes too long. Given the X11 window dictated
    into, the active window must be that app's (focus can move as the helper starts); without
    one (Wayland), the active window is read."""

    python = helper_python()
    if python is None:
        return []
    pid = window_pid(window, run)
    if window and pid is None:
        return []  # can't say which app it was: read none rather than the wrong one
    try:
        ok, said = _ask(python, ["read", *(["--pid", str(pid)] if pid else [])], timeout, run)
        parts = json.loads(said or "[]") if ok else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [str(part) for part in parts if part] if isinstance(parts, list) else []


def focus(
    window: str | None = None,
    *,
    pid: int | None = None,
    timeout: float = READ_TIMEOUT,
    run: Callable[..., Any] = subprocess.run,
) -> dict[str, Any] | None:
    """Where the keyboard is in the X11 window ``window`` (or, on Wayland, the app ``pid``),
    through AT-SPI: {"window", "field": keys naming them on the bus, "span": [start, length]
    of the selection, or the cursor with length 0, "label": what the field is called,
    "writable": whether it takes text}, each when it could be read; None when
    AT-SPI or the system Python's gi is missing, the app is no longer in front, or the helper
    takes too long. An edit of a selection compares two of these (injector.Destination)."""

    python = helper_python()
    if python is None:
        return None
    if window and pid is None:
        pid = window_pid(window, run)
        if pid is None:
            return None  # can't say which app it was: nothing rather than another app's
    try:
        ok, said = _ask(python, ["focus", *(["--pid", str(pid)] if pid else [])], timeout, run)
        found = json.loads(said or "null") if ok else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return found if isinstance(found, dict) and found else None


def around_cursor(
    *,
    pid: int | None,
    timeout: float = READ_TIMEOUT,
    run: Callable[..., Any] = subprocess.run,
) -> tuple[str, str] | None:
    """The text on each side of the cursor (or the selection) of the focused field of the app
    ``pid``; None when it can't be read, or is a password's."""

    python = helper_python()
    if python is None or pid is None:
        return None
    try:
        ok, said = _ask(python, ["around", "--pid", str(pid)], timeout, run)
        found = json.loads(said or "null") if ok else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(found, list) or len(found) != 2:
        return None
    return str(found[0]), str(found[1])


def focus_field(
    field: str,
    *,
    window: str | None = None,
    pid: int | None = None,
    timeout: float = READ_TIMEOUT,
    run: Callable[..., Any] = subprocess.run,
) -> bool:
    """Ask for the keyboard in ``field`` (a key from focus()) of the window in front. Whether
    the app agreed: the caller looks again with focus()."""

    python = helper_python()
    pid = pid or window_pid(window, run)
    if python is None or pid is None:
        return False
    try:
        args = ["return", "--pid", str(pid), "--field", field]
        return _ask(python, args, timeout, run)[0]
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def watch_edits(
    pasted: str,
    on_region: Callable[[str], None],
    stop: threading.Event,
    *,
    window: str | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
    limit: float = WATCH_LIMIT,
) -> str:
    """field_watch.watch on the focused AT-SPI field, in the helper: each region it reports goes to
    ``on_region``, and how it ended is returned. Setting ``stop`` makes it look once more and
    finish; a helper that doesn't within seconds of that, or of ``limit``, is killed."""

    ended = "the helper can't be run"
    python = helper_python()
    if python is None:
        return ended
    pid = window_pid(window)
    if window and pid is None:
        return ended
    try:
        process = popen(
            helper_command(python, "watch"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return ended
    try:
        process.stdin.write(json.dumps({"pasted": pasted, "pid": pid}) + "\n")
        process.stdin.flush()
    except (OSError, ValueError):
        process.kill()
        return ended

    def stopper() -> None:
        stop.wait(limit)
        # Which stops the helper. A line written to one that has ended would stay in the pipe, and
        # Python would complain of it in the log.
        with contextlib.suppress(OSError, ValueError):
            process.stdin.close()
        try:  # a helper stuck in AT-SPI ends here, and so does the loop reading it
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

    threading.Thread(target=stopper, name="talkies-edits-stop", daemon=True).start()
    try:
        for line in process.stdout:
            try:
                said = json.loads(line)
                region, ended = said.get("region"), str(said.get("ended") or ended)
            except (ValueError, AttributeError):
                continue
            if isinstance(region, str):
                on_region(region)
    finally:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        stop.set()  # lets the stopper thread end
    return ended


# ---- the helper's side (system Python, gi) ----------------------------------------------------


def _atspi() -> Any:
    from talkies import atspi_bus

    return atspi_bus.load()


def _role(element: Any) -> str:
    try:
        return element.get_role().value_nick
    except Exception:  # noqa: BLE001 - a vanished element
        return ""


def _has(element: Any, state: Any) -> bool:
    try:
        return bool(element.get_state_set().contains(state))
    except Exception:  # noqa: BLE001
        return False


def _children(element: Any) -> list[Any]:
    try:
        count = min(element.get_child_count(), 500)
        return [child for i in range(count) if (child := element.get_child_at_index(i))]
    except Exception:  # noqa: BLE001
        return []


# GNOME's window manager draws X11 title bars in a process of its own, whose frame windows
# are ACTIVE beside the app's: never the window dictated into.
FRAME_APPS = frozenset({"mutter-x11-frames"})


def active_window(Atspi: Any, pid: int | None = None) -> Any:
    """The window with the ACTIVE state (the one in front), or None; with ``pid``, only that
    process's (the app dictated into): None when focus has moved to another app. (gnome-shell
    can call a window of its own active beside the app's, so other apps are passed over.)"""

    desktop = Atspi.get_desktop(0)
    for app in _children(desktop):
        try:
            if (app.get_name() or "") in FRAME_APPS:
                continue
        except Exception:  # noqa: BLE001
            continue
        if pid is not None and _process(app) != pid:
            continue
        for window in _children(app):
            if _has(window, Atspi.StateType.ACTIVE):
                return window
    return None


def _process(app: Any) -> int | None:
    try:
        return int(app.get_process_id())
    except Exception:  # noqa: BLE001
        return None


def focused_element(Atspi: Any, window: Any, until: float) -> Any:
    """The element with the keyboard focus in ``window`` (depth first, showing ones only)."""

    stack = [window]
    seen = 0
    while stack and seen < FOCUS_NODES and time.monotonic() < until:
        element = stack.pop()
        seen += 1
        if element is not window and _has(element, Atspi.StateType.FOCUSED):
            return element
        if _role(element) in SKIP_ROLES - {"application"}:
            continue
        stack.extend(reversed([c for c in _children(element) if _has(c, Atspi.StateType.SHOWING)]))
    return None


def _text(element: Any) -> str | None:
    """All of an element's text, through its Text interface; None without one (or the part
    around the cursor of a very long one)."""

    try:
        if element.get_text_iface() is None:
            return None
        Text = _atspi().Text
        count = Text.get_character_count(element)
        if count > VALUE_LIMIT:
            caret = max(0, Text.get_caret_offset(element))
            return Text.get_text(element, max(0, caret - AROUND_CURSOR), caret + AROUND_CURSOR)
        return Text.get_text(element, 0, count)
    except Exception:  # noqa: BLE001
        return None


def _caret(element: Any) -> int | None:
    try:
        return int(_atspi().Text.get_caret_offset(element))
    except Exception:  # noqa: BLE001
        return None


def _around_cursor(element: Any) -> str:
    value = _text(element) or ""
    if len(value) <= 2 * AROUND_CURSOR:
        return value
    caret = _caret(element)
    cursor = len(value) if caret is None else max(0, min(caret, len(value)))
    return value[max(0, cursor - AROUND_CURSOR) : cursor + AROUND_CURSOR]


def _labels(Atspi: Any, window: Any, until: float, skip: Any = None) -> list[str]:
    """Text the window shows, breadth first, nearest the top of the tree first."""

    found: list[str] = []
    characters = visited = 0
    queue = [window]
    while queue and time.monotonic() < until and visited < NODES:
        element = queue.pop(0)
        visited += 1
        role = _role(element)
        if role in SKIP_ROLES:
            continue
        if role in TEXT_ROLES and element is not skip:
            piece = _text(element) if role not in {"label", "heading", "link", "page-tab"} else ""
            piece = (piece or "").strip() or (element.get_name() or "").strip()
            if piece:
                # A terminal's or editor's text: the end is what was written last.
                piece = piece[-AREA_CHARACTERS:] if role in {"text", "terminal"} else piece
                found.append(piece[:AREA_CHARACTERS])
                characters += len(found[-1])
                if len(found) >= LABELS or characters >= LABEL_CHARACTERS:
                    break
                continue  # its own text says it: its children would say it again
        queue.extend(c for c in _children(element) if _has(c, Atspi.StateType.SHOWING))
    return found


def read_here(deadline: float = DEADLINE, pid: int | None = None) -> list[str]:
    """In the helper: the active window's text near the cursor, title, then what it shows."""

    Atspi = _atspi()
    until = time.monotonic() + deadline
    window = active_window(Atspi, pid)
    if window is None:
        return []
    parts: list[str] = []
    focused = focused_element(Atspi, window, until)
    if focused is not None and _role(focused) != "password-text":
        parts.append(_around_cursor(focused))
    parts.append(window.get_name() or "")
    parts.extend(_labels(Atspi, window, until, skip=focused))
    return [part for part in parts if part]


# The window and the field focus_here found last, for the next question of a helper that stays.
_seen: dict[str, Any] = {}


def still_here() -> bool | None:
    """In a helper that stays: whether the field found last still has the keyboard, in a window
    that is still in front. None when none was found."""

    if not _seen:
        return None
    state = _atspi().StateType
    return _has(_seen["window"], state.ACTIVE) and all(
        _has(_seen["field"], one) for one in (state.FOCUSED, state.SHOWING)
    )


def _in_front(Atspi: Any, pid: int | None, until: float) -> tuple[Any, Any]:
    """The active window (of the app ``pid``) and the element with the keyboard in it."""

    if _seen.get("pid") == pid and still_here():
        return _seen["window"], _seen["field"]  # without looking through the window again
    _seen.clear()
    window = active_window(Atspi, pid)
    element = focused_element(Atspi, window, until) if window is not None else None
    if element is not None:
        _seen.update(window=window, field=element, pid=pid)
    return window, element


def _key(element: Any) -> str | None:
    """A name for the object that stays the same while it exists: its app's bus name and its
    path there (two text views of one window, or two windows of one app, have different ones)."""

    try:
        bus, path = element.app.bus_name, element.path
    except Exception:  # noqa: BLE001 - a vanished element
        return None
    return f"{bus}{path}" if bus and path else None


def _span(Atspi: Any, element: Any) -> list[int] | None:
    """The first selection as [start, length] in characters, or the cursor as [offset, 0]."""

    try:
        if Atspi.Text.get_n_selections(element) > 0:
            selected = Atspi.Text.get_selection(element, 0)
            start, end = int(selected.start_offset), int(selected.end_offset)
            return [min(start, end), abs(end - start)]
        caret = int(Atspi.Text.get_caret_offset(element))
    except Exception:  # noqa: BLE001 - no Text interface
        return None
    return [caret, 0] if caret >= 0 else None


def _label(element: Any) -> str:
    """What the field is called, for telling a renamed one ("Message #general") from itself."""

    try:
        return str(element.get_name() or element.get_description() or "")
    except Exception:  # noqa: BLE001 - a vanished element
        return ""


def focus_here(deadline: float = DEADLINE, pid: int | None = None) -> dict[str, Any]:
    """In the helper: the active window (of the app ``pid``), its focused object and selection."""

    Atspi = _atspi()
    until = time.monotonic() + deadline
    window, element = _in_front(Atspi, pid, until)
    if window is None:
        return {}
    found: dict[str, Any] = {"window": _key(window), "title": window.get_name() or ""}
    if element is not None:
        found["field"] = _key(element)
        found["label"] = _label(element)
        found["writable"] = _has(element, Atspi.StateType.EDITABLE) or _role(element) == "terminal"
        if element.get_text_iface() is not None:
            found["span"] = _span(Atspi, element)
    return {name: value for name, value in found.items() if value is not None}


def around_cursor_here(deadline: float = DEADLINE, pid: int | None = None) -> list[str] | None:
    """In the helper: the focused text field's text before and after its cursor or selection."""

    Atspi = _atspi()
    _window, element = _in_front(Atspi, pid, time.monotonic() + deadline)
    if element is None or _role(element) in {"password-text", "terminal"}:
        return None
    if not _has(element, Atspi.StateType.EDITABLE) or element.get_text_iface() is None:
        return None
    span = _span(Atspi, element)
    if span is None:
        return None
    start, end = span[0], span[0] + span[1]
    count = Atspi.Text.get_character_count(element)
    return [
        Atspi.Text.get_text(element, max(0, start - AROUND_CURSOR), start),
        Atspi.Text.get_text(element, end, min(count, end + AROUND_CURSOR)),
    ]


def focus_field_here(field: str, pid: int, deadline: float = DEADLINE) -> bool:
    """In the helper: give the keyboard to the showing element whose key is ``field``."""

    Atspi = _atspi()
    until = time.monotonic() + deadline
    window = active_window(Atspi, pid)
    stack, seen = [window] if window is not None else [], 0
    while stack and seen < FOCUS_NODES and time.monotonic() < until:
        element = stack.pop()
        seen += 1
        if _key(element) == field:
            return bool(Atspi.Component.grab_focus(element))
        stack.extend(reversed([c for c in _children(element) if _has(c, Atspi.StateType.SHOWING)]))
    return False


class AtspiField:
    """The focused AT-SPI text field (field_watch.Field) in the active window."""

    _left_out = 0  # characters before what was read, of a longer text

    def __init__(self, Atspi: Any, pid: int | None = None) -> None:
        self.Atspi = Atspi
        window = active_window(Atspi, pid)
        until = time.monotonic() + DEADLINE
        self._element = focused_element(Atspi, window, until) if window is not None else None

    def read(self) -> str | None:
        """Its text, or the end of a very long one: a terminal gives all it has scrolled past."""

        if self._element is None or _role(self._element) == "password-text":
            return None
        try:
            if self._element.get_text_iface() is None:
                return None
            count = self.Atspi.Text.get_character_count(self._element)
            self._left_out = max(0, count - VALUE_LIMIT)
            return self.Atspi.Text.get_text(self._element, self._left_out, count)
        except Exception:  # noqa: BLE001
            return None

    def cursor(self) -> int | None:
        caret = _caret(self._element) if self._element is not None else None
        return None if caret is None else max(0, caret - self._left_out)

    def focused(self) -> bool:
        return self._element is not None and _has(self._element, self.Atspi.StateType.FOCUSED)


def watch_here(stdin: Any = None, stdout: Any = None) -> int:
    """In the helper: watch the focused field for fixes to the pasted text (field_watch.watch)."""

    from talkies import field_watch

    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    try:
        request = json.loads(stdin.readline())
        pasted = str(request["pasted"])
        pid = int(request["pid"]) if request.get("pid") else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return 2
    stop = threading.Event()

    def listen() -> None:
        for line in stdin:
            if line.strip() == "stop":
                break
        stop.set()  # "stop", or the service closed the pipe

    threading.Thread(target=listen, daemon=True).start()

    def report(region: str) -> None:
        stdout.write(json.dumps({"region": region}) + "\n")
        stdout.flush()

    ended = field_watch.watch(AtspiField(_atspi(), pid), pasted, report, stop)
    stdout.write(json.dumps({"ended": ended}) + "\n")
    stdout.flush()
    return 0


def stay_here(stdin: Any = None, stdout: Any = None) -> int:
    """In the helper: answer the other questions, one a line (their arguments, as JSON), until
    the service closes the pipe."""

    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = main(json.loads(line))
        stdout.write(json.dumps({"code": code, "out": said.getvalue()}) + "\n")
        stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else "read"
    try:
        if action == "stay":
            return stay_here()
        if action == "still":
            print(json.dumps(still_here()))
            return 0
        if action == "read":
            pid = int(args[args.index("--pid") + 1]) if "--pid" in args else None
            print(json.dumps(read_here(pid=pid)))
            return 0
        if action == "watch":
            return watch_here()
        if action == "focus":
            pid = int(args[args.index("--pid") + 1]) if "--pid" in args else None
            print(json.dumps(focus_here(pid=pid)))
            return 0
        if action == "around":
            print(json.dumps(around_cursor_here(pid=int(args[args.index("--pid") + 1]))))
            return 0
        if action == "return":
            field, pid = args[args.index("--field") + 1], int(args[args.index("--pid") + 1])
            return 0 if focus_field_here(field, pid) else 1
    except Exception as exc:  # noqa: BLE001 - no context, never a crash the service sees
        print(f"talkies: no AT-SPI context: {exc}", file=sys.stderr)
        if action == "read":
            print("[]")
        if action == "focus":
            print("{}")
        return 1
    print(f"talkies: unknown action {action}", file=sys.stderr)
    return 2
