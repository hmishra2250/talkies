"""Which Linux desktop session Talkies runs in, and the Wayland half of pasting.

On X11 Talkies works as it always has: xinput for the hold key, xclip and xdotool to paste.
In a Wayland session (Ubuntu's default) those tools see only Xwayland's windows, so:

- the hold key is read from the keyboards' device files (evdev_keys.py), which needs the
  ``input`` group;
- keys and the clipboard go through the desktop's RemoteDesktop portal, and the app in front
  is named through AT-SPI, both in a helper run by the system Python (wayland_helper.py),
  which this module starts and talks to.

docs/wayland.md has the design and what was tested where.
"""

from __future__ import annotations

import base64
import grp
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .config import state_dir

LOG = logging.getLogger(__name__)

X11 = "x11"
WAYLAND = "wayland"
NO_DESKTOP = "none"

SYSTEM_PYTHON = "/usr/bin/python3"
HELPER = Path(__file__).with_name("wayland_helper.py")
REQUEST_TIMEOUT = 10.0
# The first paste may wait for the user to answer GNOME's dialog.
START_TIMEOUT = 130.0
FOCUS_TIMEOUT = 2.0  # asked as a dictation starts: never hold it up for long
INPUT_GROUP_COMMAND = "sudo usermod -aG input $USER"

# Terminals as AT-SPI names them on Wayland (its process name): they paste with Ctrl+Shift+V.
WAYLAND_TERMINALS = {
    "alacritty",
    "blackbox",
    "foot",
    "ghostty",
    "gnome-terminal-server",
    "kgx",
    "kitty",
    "konsole",
    "lxterminal",
    "mate-terminal",
    "ptyxis",
    "ptyxis-agent",
    "qterminal",
    "terminator",
    "tilix",
    "wezterm-gui",
    "xfce4-terminal",
    "xterm",
}

# Those of them that never register with AT-SPI, by their processes' names: with one in front,
# no app is.
UNNAMED_TERMINALS = {"alacritty", "foot", "footclient", "kitty", "wezterm-gui"}


def session_type(env: dict[str, str] | None = None) -> str:
    """``x11``, ``wayland``, or ``none`` without a graphical session.

    XDG_SESSION_TYPE decides when it says x11 or wayland (GNOME passes it to user services);
    without it, a Wayland socket means Wayland, and a DISPLAY alone means X11.
    """

    env = os.environ if env is None else env
    declared = env.get("XDG_SESSION_TYPE", "").strip().casefold()
    if declared == X11:
        return X11 if env.get("DISPLAY") else NO_DESKTOP
    if declared == WAYLAND or env.get("WAYLAND_DISPLAY"):
        return WAYLAND
    if declared:  # tty, mir, unspecified: as before, no X11 listener for these
        return NO_DESKTOP
    if env.get("DISPLAY"):
        return X11
    return NO_DESKTOP


def is_wayland(env: dict[str, str] | None = None) -> bool:
    return session_type(env) == WAYLAND


def in_input_group() -> bool:
    """Whether this process may read the keyboards: it is in the ``input`` group now.

    A user added to the group must log out and in again before their processes are.
    """

    try:
        gid = grp.getgrnam("input").gr_gid
    except KeyError:
        return False
    return gid in os.getgroups() or os.getgid() == gid


def listed_in_input_group() -> bool:
    """Whether the user is in the ``input`` group's list, logged in again or not."""

    try:
        members = grp.getgrnam("input").gr_mem
    except KeyError:
        return False
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name in members


def hold_key_advice() -> str:
    """What to do when the keyboards can't be read on Wayland."""

    if in_input_group():
        return (
            "This process is already in the input group, but no keyboard is readable. "
            "Check that a keyboard is connected and this desktop session can read its devices. "
            "Until then, use Ctrl+Super+Space to start and stop."
        )
    if listed_in_input_group():
        return (
            "Log out and back in: you were added to the input group since this login. If you have, "
            "restart the computer: a login right after logging out can keep the old one's groups. "
            "Until then, use Ctrl+Super+Space to start and stop."
        )
    return (
        f"Run `{INPUT_GROUP_COMMAND}`, then log out and back in. Until then, use the "
        "toggle shortcut (Ctrl+Super+Space) instead of holding a key."
    )


def token_path() -> Path:
    return state_dir() / "wayland-portal-token"


NO_GI = "Pasting needs python3-gi: sudo apt install python3-gi gir1.2-atspi-2.0"


class HelperError(RuntimeError):
    def __init__(self, message: str, kind: str = "failed") -> None:
        super().__init__(message)
        self.kind = kind


class Helper:
    """The wayland_helper.py process, started on first use and again if it exits.

    Requests carry an id, and a reader thread hands each answer to its caller, so a quick
    request (the app in front) isn't held up by a slow one (GNOME's dialog, the first time).
    """

    TIMEOUTS_BEFORE_RESTART = 3

    def __init__(self, python: str | None = None, script: Path = HELPER) -> None:
        self.python = python
        self.script = script
        self.process: subprocess.Popen[str] | None = None
        self.lock = threading.Lock()
        self.counter = 0
        self.pending: dict[
            int, tuple[threading.Event, list[dict[str, Any]], subprocess.Popen[str]]
        ] = {}
        self.timeouts = 0

    def _python(self) -> str | None:
        if self.python:
            return self.python
        for candidate in (os.environ.get("TALKIES_GNOME_PYTHON"), SYSTEM_PYTHON):
            if candidate and os.path.exists(candidate):
                self.python = candidate
                return candidate
        found = shutil.which("python3")
        self.python = found
        return found

    def _spawn(self) -> subprocess.Popen[str]:
        python = self._python()
        if not python:
            raise HelperError("No system Python with PyGObject (python3-gi)", "unavailable")
        path = token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        process = subprocess.Popen(
            [python, "-I", str(self.script), "--token-file", str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        threading.Thread(
            target=self._read, args=(process,), name="talkies-wayland-replies", daemon=True
        ).start()
        return process

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                waiter = self.pending.pop(reply.get("id"), None)
            if waiter:
                waiter[1].append(reply)
                waiter[0].set()
        with self.lock:  # it exited: nobody waits for an answer that can't come
            if self.process is process:
                self.process = None
            # The replacement may already be serving requests when the old pipe closes.
            waiting = [key for key, (_, _, owner) in self.pending.items() if owner is process]
            events = [self.pending.pop(key)[0] for key in waiting]
        for event in events:
            event.set()

    def request(self, op: str, timeout: float = REQUEST_TIMEOUT, **fields: Any) -> dict[str, Any]:
        event = threading.Event()
        answer: list[dict[str, Any]] = []
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self.process = self._spawn()
            process = self.process
            self.counter += 1
            ident = self.counter
            self.pending[ident] = (event, answer, process)
            try:
                assert process.stdin is not None
                process.stdin.write(json.dumps({"op": op, "id": ident, **fields}) + "\n")
                process.stdin.flush()
            except OSError as exc:
                self.pending.pop(ident, None)
                self._kill()
                raise HelperError(f"The Wayland helper failed: {exc}", "unavailable") from exc
        if not event.wait(timeout):
            with self.lock:
                self.pending.pop(ident, None)
                self.timeouts += 1
                if self.timeouts >= self.TIMEOUTS_BEFORE_RESTART:
                    self._kill()  # stuck: the next request starts a fresh one
            raise HelperError("The Wayland helper did not answer in time")
        if not answer:
            raise HelperError(_why_it_stopped(process), "unavailable")
        self.timeouts = 0
        reply = answer[0]
        if not reply.get("ok"):
            raise HelperError(str(reply.get("error") or "failed"), str(reply.get("kind")))
        return reply

    def _kill(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.kill()
        self.process = None

    def close(self) -> None:
        with self.lock:
            process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                assert process.stdin is not None
                process.stdin.close()
                process.wait(timeout=6)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()


def _why_it_stopped(process: subprocess.Popen[str]) -> str:
    try:
        code = process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        code = None
    return NO_GI if code == 3 else "The Wayland helper stopped"  # 3: wayland_helper.main, no gi


_helper: Helper | None = None
_helper_lock = threading.Lock()


def helper() -> Helper:
    global _helper
    with _helper_lock:
        if _helper is None:
            _helper = Helper()
        return _helper


def close_helper() -> None:
    with _helper_lock:
        current = _helper
    if current is not None:
        current.close()


def start_portal(ask: bool = False) -> dict[str, Any]:
    """Open the portal session; the first time ever, GNOME asks the user."""

    return helper().request("start", timeout=START_TIMEOUT, ask=ask)


def portal_status() -> dict[str, Any]:
    try:
        return {**helper().request("status"), "clipboard_fallback": _xclip_ready()}
    except HelperError as exc:
        return {"ok": False, "error": str(exc), "kind": exc.kind}


def press(combo: str) -> None:
    helper().request("keys", timeout=START_TIMEOUT, combo=combo)


# The app in front: "wayland:<pid>:<name>" from AT-SPI, or an X window id when an Xwayland
# app without accessibility is in front.


def active_target() -> str | None:
    try:
        app = helper().request("focused", timeout=FOCUS_TIMEOUT).get("app")
    except HelperError as exc:
        LOG.debug("No focused app from AT-SPI: %s", exc)
        app = None
    if app and app.get("name"):
        return f"wayland:{int(app.get('pid') or 0)}:{app['name']}"
    if os.environ.get("DISPLAY") and shutil.which("xdotool"):
        # An Xwayland window in front is the only one xdotool can see.
        result = subprocess.run(
            ["xdotool", "getactivewindow"], capture_output=True, text=True, check=False
        )
        window = result.stdout.strip()
        if result.returncode == 0 and window:
            return window
    return None


def target_name(target: str | None) -> str | None:
    if target and target.startswith("wayland:"):
        return target.split(":", 2)[2] or None
    return None


def target_pid(target: str | None) -> int | None:
    if target and target.startswith("wayland:"):
        pid = int(target.split(":", 2)[1] or 0)
        return pid or None
    return None


def is_terminal(target: str | None) -> bool:
    name = (target_name(target) or "").casefold()
    return name in WAYLAND_TERMINALS


def unnamed_terminal_runs(proc: Path = Path("/proc")) -> bool:
    """Whether the user has a terminal open that AT-SPI can't name: when it names no app in
    front, that terminal may be it."""

    for comm in proc.glob("[0-9]*/comm"):
        try:
            if comm.stat().st_uid == os.getuid() and comm.read_text().strip() in UNNAMED_TERMINALS:
                return True
        except OSError:
            continue  # it ended meanwhile
    return False


# The clipboard: through the portal when GNOME shares it, else xclip through Xwayland.

# As injector.Saved: ("text", text), (a type, its bytes), or ("types", {type: bytes}).
Saved = tuple[str, "str | bytes | dict[str, bytes]"] | None
# The clipboard holds something and none of it could be read: it must not be replaced.
UNREADABLE: Saved = ("unreadable", b"")
_owned: bool | None = None  # whether the last clipboard_get found Talkies' own clipboard


def last_owned() -> bool | None:
    """From the last clipboard_get: whether Talkies' portal session still owned the clipboard
    (None: unknown, as through xclip)."""

    return _owned


def _xclip_ready() -> bool:
    return bool(os.environ.get("DISPLAY") and shutil.which("xclip"))


def clipboard_get(every: bool = True) -> Saved:
    """What the clipboard holds, to put back later (as the X11 path keeps it): every type, or
    with ``every`` False its text alone (one read, for checking what is there)."""

    global _owned
    _owned = None
    try:
        reply = helper().request("get_clipboard", timeout=START_TIMEOUT, all=every)
    except HelperError as exc:
        if exc.kind == "unreadable":
            return UNREADABLE
        if _xclip_ready():
            from .injector import _x11_clipboard

            return _x11_clipboard()
        # A helper that failed, stopped or didn't answer in time leaves the clipboard unknown,
        # not empty: nothing is pasted over it.
        return UNREADABLE
    if isinstance(reply.get("own"), bool):
        _owned = reply["own"]
    if reply.get("empty"):
        return None
    if "types" in reply:
        return ("types", {str(k): base64.b64decode(v) for k, v in reply["types"].items()})
    if "text" in reply:
        return ("text", str(reply["text"]))
    return (str(reply["type"]), base64.b64decode(reply["data"]))


def clipboard_set(text: str, *, temporary: bool = False, probe: bool = False) -> None:
    """Put ``text`` on the clipboard; ``temporary`` when it only passes through, for a paste:
    marked for clipboard managers to leave out of their history. (xclip can't mark it.)
    ``probe``: a marker, to see an app's copy by. Where no copy key can be pressed it would only
    take the place of what the user copied, so HelperError then."""

    mark = {"temporary": True} if temporary else {}
    try:
        helper().request("set_clipboard", timeout=START_TIMEOUT, text=text, **mark)
        return
    except HelperError as exc:
        if probe and exc.kind == "no_portal":
            raise
        # Sway and its like don't hand Xwayland's clipboard on; wl-copy sets theirs.
        if exc.kind == "no_portal" and shutil.which("wl-copy") and _wl_copy(text):
            return
        if not _xclip_ready():
            raise
        LOG.debug("Portal clipboard unavailable (%s); using xclip through Xwayland", exc)
    from .injector import _run

    if _run(["xclip", "-selection", "clipboard", "-in"], input_text=text).returncode != 0:
        raise HelperError("Could not update the clipboard")


def unasked(seconds: float) -> bool:
    """Whether no app asks for the text within ``seconds`` of the paste key: then nothing was
    pasted. False when that can't be told (as through xclip)."""

    until = time.monotonic() + seconds
    while True:
        try:
            if helper().request("asked").get("asked") is not False:
                return False
        except HelperError:
            return False
        if time.monotonic() >= until:
            return True
        time.sleep(0.1)


def _wl_copy(text: str) -> bool:
    try:  # it stays behind to hand the text out: no pipe of its own may be waited for
        return not subprocess.run(
            ["wl-copy", "--type", "text/plain;charset=utf-8"],
            input=text.encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return False


def _reply_of(saved: Saved) -> dict[str, Any]:
    """``saved`` as the helper's get_clipboard reply gives it (without "ok"): what the helper
    compares the clipboard with before it writes."""

    if saved is None:
        return {"empty": True}
    kind, data = saved
    if kind == "text":
        return {"text": str(data)}
    if kind == "types":
        return {"types": {k: base64.b64encode(bytes(v)).decode("ascii") for k, v in data.items()}}  # type: ignore[union-attr]
    return {"type": kind, "data": base64.b64encode(bytes(data)).decode("ascii")}  # type: ignore[arg-type]


def clipboard_restore(saved: Saved, expect: Saved = None) -> None:
    """Put ``saved`` back. With ``expect`` (what the caller read there: Talkies' own), only
    while the clipboard still holds exactly that, which the helper reads again just before
    it writes."""

    if saved is None or saved == UNREADABLE:
        return  # an empty clipboard stays holding the text rather than wiped
    kind, data = saved
    check = {"expect": _reply_of(expect)} if expect is not None else {}
    try:
        if kind == "text":
            helper().request("set_clipboard", timeout=START_TIMEOUT, text=str(data), **check)
        elif kind == "types":
            encoded = {k: base64.b64encode(bytes(v)).decode("ascii") for k, v in data.items()}
            helper().request("set_clipboard", timeout=START_TIMEOUT, types=encoded, **check)
        else:
            encoded = base64.b64encode(bytes(data)).decode("ascii")
            helper().request(
                "set_clipboard", timeout=START_TIMEOUT, type=kind, data=encoded, **check
            )
        return
    except HelperError as exc:
        if exc.kind == "changed" or not _xclip_ready():
            return  # copied meanwhile: that copy stays
    from .injector import _lines, _saved_text, _x11_restore, _x11_state

    if expect is None:
        _x11_restore(saved)
        return
    # Through Xwayland: only over the expected text, read again just before writing.
    wanted = _saved_text(expect)
    now = _x11_state()
    if wanted is not None and now is not None and now["text"] == _lines(wanted):
        _x11_restore(saved, now)


def desktop_can_paste() -> bool:
    """Whether the desktop has the portal that pastes (GNOME does); True when unknown."""

    return _helper_exit("--portal") != 4


def helper_loads(python: str | None = None) -> bool:
    """Whether the system Python can run the helper (python3-gi with Gio)."""

    return _helper_exit("--check", python) == 0


def _helper_exit(option: str, python: str | None = None) -> int | None:
    python = python or Helper()._python()
    if not python:
        return None
    try:
        done = subprocess.run(
            [python, "-I", str(HELPER), option],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode


def doctor_checks(hold_hotkey: bool = True) -> tuple[dict[str, bool], list[str]]:
    """The Wayland checks for ``talkies doctor``, and lines of advice.

    It does not open the portal itself: that is the running Talkies' to do (and a restore
    token is good for one session only).
    """

    from .evdev_keys import find_keyboards, readable_keyboards

    checks: dict[str, bool] = {}
    advice: list[str] = []
    # Optional, not a failed check: without it the toggle shortcut still dictates.
    if hold_hotkey and not readable_keyboards(find_keyboards()):
        advice.append("Hold key: off. " + hold_key_advice())
    loads = helper_loads()
    checks["paste: Wayland helper (python3-gi)"] = loads
    if not loads:
        advice.append(
            "Paste: install python3-gi and gir1.2-atspi-2.0 (sudo apt install python3-gi "
            "gir1.2-atspi-2.0); until then text is only copied."
        )
    elif not desktop_can_paste():
        checks["paste: the desktop's RemoteDesktop portal"] = False
        copy = "" if shutil.which("wl-copy") else " Install wl-clipboard, so that it can be."
        advice.append(
            "Paste: this desktop doesn't let apps paste (GNOME does). Text is only copied: "
            f"paste it yourself.{copy}"
        )
        return checks, advice
    # Not a check: a remembered grant can be revoked, and none is needed before the first
    # start. The running Talkies says in its log, and on each paste, if pasting is off.
    if not token_path().exists():
        advice.append(
            "Paste: when Talkies starts, GNOME asks once to allow remote interaction. "
            "Turn on Allow Remote Interaction, keep Allow Clipboard Access on, then choose "
            "Share; it is remembered after that. If you missed or refused it, talkies restart "
            "asks again."
        )
    return checks, advice
