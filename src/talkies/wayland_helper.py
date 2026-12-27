"""Talkies' helper in a GNOME Wayland session: paste through the desktop portal, and name the
app in front through AT-SPI.

Wayland gives an ordinary program no way to press keys in another app, to own the clipboard
without a focused window, or to ask which window is in front. GNOME offers each through a
service on the session bus instead:

- **Keys:** the RemoteDesktop portal (``org.freedesktop.portal.RemoteDesktop``) with only the
  keyboard. GNOME asks once ("Allow remote interaction"); the portal then hands back a restore
  token, kept in the token file, and later sessions start without asking until the user
  revokes it (``persist_mode`` 2).
- **Clipboard:** the same session's Clipboard portal (``org.freedesktop.portal.Clipboard``):
  the helper offers the text, and writes it to each app that pastes it.
- **The app in front:** AT-SPI, the accessibility bus every GTK and Qt app (and Firefox and
  Chrome with accessibility on) registers with: the app whose window is active.

Gio and Atspi come from PyGObject, which Talkies' own Python lacks, so this file runs under
the system Python (python3-gi), like the window (gnome_window.py) and the top-bar icon
(linux_tray.py). It imports only the standard library and gi. It speaks JSON lines: one
request a line on stdin, one answer a line on stdout. Text passes through and is never logged.

    python3 -I wayland_helper.py --token-file PATH
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import queue
import select
import sys
import threading
import time
from typing import Any

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
REMOTE_DESKTOP = "org.freedesktop.portal.RemoteDesktop"
CLIPBOARD = "org.freedesktop.portal.Clipboard"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"
KEYBOARD = 1
PERSIST_UNTIL_REVOKED = 2
CALL_TIMEOUT_MS = 5000
# Long enough to read the dialog and choose; a paste waiting on it waits this long at most.
GRANT_TIMEOUT_SECONDS = 120.0
PIPE_TIMEOUT_SECONDS = 2.0
SETTLE_SECONDS = 0.3
KEY_GAP_SECONDS = 0.02
SERVE_SECONDS = 0.3

# X keysyms: the portal turns each into a key of the current layout, so Ctrl+V is Ctrl+V in
# Dvorak or AZERTY too. A layout without the letter is another matter: see letter_keycode.
KEYSYMS = {
    "ctrl": 0xFFE3,
    "shift": 0xFFE1,
    "alt": 0xFFE9,
    "super": 0xFFEB,
    "return": 0xFF0D,
    "insert": 0xFF63,
    "a": 0x61,
    "c": 0x63,
    "v": 0x76,
    "z": 0x7A,
}

# The kernel's key codes of the letters above on a US keyboard.
US_KEYCODES = {"a": 30, "c": 46, "v": 47, "z": 44}
X_KEYCODE_OFFSET = 8  # xkbcommon numbers a key 8 above the kernel's code
INPUT_SOURCES = "org.gnome.desktop.input-sources"

TEXT_TYPES = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT")


class PortalError(RuntimeError):
    pass


class Refused(PortalError):
    """The user said no (or closed the dialog)."""


class Unreadable(PortalError):
    """The clipboard holds something, and none of it could be read: it must not be replaced."""


class NoPortal(PortalError):
    """This desktop has no RemoteDesktop portal (Sway, Hyprland): nothing can be pressed."""


class NoKey(PortalError):
    """Which key an undo is can't be told, so none was pressed."""


def key_names(combo: str) -> list[str]:
    """``ctrl+shift+v`` as its keys' names, in press order."""

    names = [part.strip().casefold() for part in combo.split("+") if part.strip()]
    if not names or any(name not in KEYSYMS for name in names):
        raise ValueError(f"Unknown key combination: {combo}")
    return names


def keysyms(combo: str) -> list[int]:
    return [KEYSYMS[name] for name in key_names(combo)]


def letter_keycode(letter: str, layouts: list[str], find: Any) -> int | None:
    """The key to press for ``letter`` when the layout in use (the first of ``layouts``) can't
    type it, else None: press it by its keysym.

    GNOME looks a keysym up in the layout in use only, and drops one that isn't there (Mutter's
    "No keycode found for keyval"): with a Russian, Greek or Arabic layout on, a paste did
    nothing. Typing Ctrl+V by hand works there because apps read the key as another of the
    user's layouts has it, so the same key is pressed: V's in their next layout, else a US one.
    ``find(layout, keysym)`` gives a letter's key code in a layout, or None.
    """

    if not layouts or find(layouts[0], KEYSYMS[letter]) is not None:
        return None
    others = (find(layout, KEYSYMS[letter]) for layout in layouts[1:])
    return next((code for code in others if code is not None), US_KEYCODES[letter])


def layouts_in_order(recent: list[tuple[str, str]], sources: list[tuple[str, str]]) -> list[str]:
    """GNOME's keyboard layouts ("us", "fr+bepo"), the one in use first; none when that is an
    input method, which has a layout of its own that types Latin letters."""

    order = list(dict.fromkeys([*recent, *sources]))
    if not order or order[0][0] != "xkb":
        return []
    return [name for kind, name in order if kind == "xkb"]


def _gnome_layouts() -> list[str]:
    from gi.repository import Gio

    schemas = Gio.SettingsSchemaSource.get_default()
    if schemas is None or schemas.lookup(INPUT_SOURCES, True) is None:
        return []  # asking for a schema that isn't installed ends the process
    settings = Gio.Settings.new(INPUT_SOURCES)
    recent, sources = (settings.get_value(key).unpack() for key in ("mru-sources", "sources"))
    return layouts_in_order(recent, sources)


class XkbLayouts:
    """Where a layout has a letter, asked of libxkbcommon, which GNOME itself uses."""

    def __init__(self) -> None:
        import ctypes

        class Names(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_char_p)
                for name in ("rules", "model", "layout", "variant", "options")
            ]

        self.ctypes, self.Names = ctypes, Names
        xkb = ctypes.CDLL("libxkbcommon.so.0")
        xkb.xkb_context_new.restype = ctypes.c_void_p
        xkb.xkb_keymap_new_from_names.restype = ctypes.c_void_p
        xkb.xkb_keymap_new_from_names.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(Names),
            ctypes.c_int,
        ]
        xkb.xkb_keymap_key_get_syms_by_level.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_uint32)),
        ]  # fmt: skip
        self.xkb, self.context = xkb, xkb.xkb_context_new(0)
        self.keymaps: dict[str, Any] = {}

    def _keymap(self, layout: str) -> Any:
        if layout not in self.keymaps:
            name, _plus, variant = layout.partition("+")
            names = self.Names(b"evdev", b"pc105", name.encode(), variant.encode(), b"")
            keymap = self.xkb.xkb_keymap_new_from_names(self.context, self.ctypes.byref(names), 0)
            if not keymap:
                raise ValueError(f"Unknown keyboard layout: {layout}")
            self.keymaps[layout] = keymap
        return self.keymaps[layout]

    def find(self, layout: str, keysym: int) -> int | None:
        """The kernel's code of the key that types ``keysym`` on its own, or None."""

        keymap = self._keymap(layout)
        typed = self.ctypes.POINTER(self.ctypes.c_uint32)()
        for code in range(X_KEYCODE_OFFSET + 1, 128):
            count = self.xkb.xkb_keymap_key_get_syms_by_level(
                keymap, code, 0, 0, self.ctypes.byref(typed)
            )
            if count == 1 and typed[0] == keysym:
                return code - X_KEYCODE_OFFSET
        return None


def text_offer(text: str) -> dict[str, bytes]:
    data = text.encode("utf-8")
    return dict.fromkeys(TEXT_TYPES, data)


def mime_types(value: Any) -> list[str]:
    """The types in SelectionOwnerChanged: GNOME 46 sends them as a tuple holding the list."""

    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [kind for item in value for kind in mime_types(item)]
    return []


def pick_type(types: list[str]) -> str | None:
    """The type to read the clipboard as: its text, else its first real type (an image)."""

    for kind in TEXT_TYPES:
        if kind in types:
            return kind
    for kind in types:
        if is_text(kind) or "/" in kind:
            return kind
    return None


MAX_TYPES = 12  # as linux_clipboard.py: what is put back of a clipboard besides its text
MAX_BYTES = 32 * 1024 * 1024
HINT_TYPES = ("x-kde-passwordManagerHint",)  # as linux_clipboard.HINT_TYPES


def is_text(kind: str) -> bool:
    return kind in TEXT_TYPES or kind.casefold().startswith("text/plain")


def decode_text(kind: str, data: bytes) -> str:
    """As linux_clipboard.decode_text: in the charset ``kind`` declares, else UTF-8."""

    charset = "utf-8"
    for part in kind.split(";")[1:]:
        name, _, value = part.strip().partition("=")
        if name.strip().casefold() == "charset" and value.strip():
            charset = value.strip().strip('"')
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


HINT_SECRET = b"secret"


def keep_types(names: list[str]) -> list[str]:
    """As linux_clipboard.keep_types (this helper imports nothing of Talkies): MIME types
    besides the text, one image (PNG first), at most MAX_TYPES."""

    kept: list[str] = []
    image = False
    for name in sorted(names, key=lambda kind: kind != "image/png"):
        if name in HINT_TYPES:
            pass
        elif "/" not in name or is_text(name):
            continue
        if name.startswith("image/"):
            if image:
                continue
            image = True
        if name not in kept:
            kept.append(name)
        if len(kept) >= MAX_TYPES:
            break
    return kept


def held_reply(held: dict[str, bytes] | None) -> dict[str, Any]:
    """get_clipboard's answer for every type: the text alone as text, else each type."""

    if not held:
        return {"ok": True, "empty": True}
    kind = next((kind for kind in TEXT_TYPES if kind in held), None)
    if kind is None:
        kind = next((kind for kind in held if is_text(kind)), None)
    text = decode_text(kind, held[kind]) if kind is not None else None
    others = {kind: data for kind, data in held.items() if not is_text(kind)}
    if not others and text is not None:
        return {"ok": True, "text": text}
    if text is not None:
        others = {TEXT_TYPES[0]: text.encode("utf-8"), **others}
    return {
        "ok": True,
        "types": {k: base64.b64encode(v).decode("ascii") for k, v in others.items()},
    }


class Portal:
    """One RemoteDesktop session with the keyboard and, when GNOME allows it, the clipboard."""

    def __init__(self, token_file: str | None) -> None:
        from gi.repository import Gio

        self.token_file = token_file
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.sender = self.bus.get_unique_name()[1:].replace(".", "_")
        self.session: str | None = None
        self.clipboard = False
        # Set when the user said no, or stopped the session from the top bar: nothing asks
        # again until Talkies restarts or the user asks (start with ask=True).
        self.stopped: str | None = None
        self.lock = threading.Lock()
        self.counter = 0
        self.pending: dict[str, tuple[threading.Event, list[Any]]] = {}
        self.offer: dict[str, bytes] = {}
        self.generation = 0  # one more for each SetSelection
        self.served = threading.Event()
        self.owner: str | None = None  # the portal's bus name when the session started
        self.owned_types: list[str] = []  # what the clipboard holds now, as the portal said
        self.own = False
        self.asked = 0  # one more each time an app asks for what is offered here
        self.asked_at_offer = 0  # that count as the last text was offered
        # And as the last paste key was pressed. None when an app had asked before it already.
        self.asked_at_paste: int | None = None
        self.xkb: XkbLayouts | None = None  # loaded at the first letter pressed
        self.bus.signal_subscribe(
            PORTAL, REQUEST, "Response", None, None, 0, self._on_response, None
        )
        self.bus.signal_subscribe(
            PORTAL, CLIPBOARD, "SelectionTransfer", PORTAL_PATH, None, 0, self._on_transfer, None
        )
        self.bus.signal_subscribe(
            PORTAL, CLIPBOARD, "SelectionOwnerChanged", PORTAL_PATH, None, 0, self._on_owner, None
        )
        self.bus.signal_subscribe(PORTAL, SESSION, "Closed", None, None, 0, self._on_closed, None)

    # Signals arrive on the main loop (main thread); requests run on the worker thread.

    def _on_response(self, _bus, _sender, path, _iface, _signal, params, _data) -> None:
        waiter = self.pending.pop(path, None)
        if waiter:
            waiter[1].extend(params.unpack())
            waiter[0].set()

    def _on_closed(self, _bus, _sender, path, _iface, _signal, _params, _data) -> None:
        if path == self.session:
            self.session = None
            self.clipboard = False
            self.stopped = "Pasting was stopped from the top bar"

    def _on_owner(self, _bus, _sender, _path, _iface, _signal, params, _data) -> None:
        session, options = params.unpack()
        if os.environ.get("TALKIES_WAYLAND_DEBUG"):
            print(f"SelectionOwnerChanged {options}", file=sys.stderr)
        if session != self.session:
            return
        self.owned_types = mime_types(options.get("mime_types"))
        self.own = bool(options.get("session_is_owner", False))

    def _on_transfer(self, _bus, _sender, _path, _iface, _signal, params, _data) -> None:
        session, kind, serial = params.unpack()
        if session != self.session:
            return
        self.asked += 1
        data = self.offer.get(kind)
        generation = self.generation
        threading.Thread(
            target=self._write, args=(session, serial, data, generation), daemon=True
        ).start()

    def _write(self, session: str, serial: int, data: bytes | None, generation: int) -> None:
        from gi.repository import GLib

        ok = False
        try:
            # GNOME reads each new selection at once, to keep it after its owner quits. A
            # request for a selection already replaced must not be written: the portal
            # (1.18) crashed on the error that comes back.
            if data is not None and generation == self.generation:
                fd = self._fd_call("SelectionWrite", GLib.Variant("(ou)", (session, serial)))
                ok = _write_all(fd, data)
        except (OSError, PortalError, GLib.Error):
            ok = False
        with contextlib.suppress(PortalError):
            self._call(CLIPBOARD, "SelectionWriteDone", ("(oub)", (session, serial, ok)))
        if generation == self.generation:
            self.served.set()

    def _call(self, iface: str, method: str, args: tuple[str, tuple] | None) -> Any:
        from gi.repository import Gio, GLib

        try:
            result = self.bus.call_sync(
                PORTAL,
                PORTAL_PATH,
                iface,
                method,
                GLib.Variant(*args) if args else None,
                None,
                Gio.DBusCallFlags.NONE,
                CALL_TIMEOUT_MS,
                None,
            )
        except GLib.Error as exc:
            raise PortalError(exc.message) from exc
        return result.unpack() if result is not None else None

    def _fd_call(self, method: str, args) -> int:
        from gi.repository import Gio, GLib

        try:
            result, fds = self.bus.call_with_unix_fd_list_sync(
                PORTAL,
                PORTAL_PATH,
                CLIPBOARD,
                method,
                args,
                GLib.VariantType("(h)"),
                Gio.DBusCallFlags.NONE,
                CALL_TIMEOUT_MS,
                None,
                None,
            )
        except GLib.Error as exc:
            raise PortalError(exc.message) from exc
        return fds.get(result.unpack()[0])

    def _token(self) -> str:
        self.counter += 1
        return f"talkies{os.getpid()}_{self.counter}"

    def _request(
        self, method: str, signature: str, args: tuple, options: dict, timeout: float
    ) -> dict:
        """Call a portal method that answers with a Request, and wait for its Response."""

        from gi.repository import GLib

        token = self._token()
        path = f"/org/freedesktop/portal/desktop/request/{self.sender}/{token}"
        event = threading.Event()
        answer: list[Any] = []
        self.pending[path] = (event, answer)
        options = {"handle_token": GLib.Variant("s", token), **options}
        try:
            self._call(REMOTE_DESKTOP, method, (signature, (*args, options)))
        except PortalError:
            self.pending.pop(path, None)
            raise
        if not event.wait(timeout):
            self.pending.pop(path, None)
            raise PortalError(f"No answer from the desktop portal to {method}")
        code, results = answer
        if code == 1:
            raise Refused("Remote interaction was not allowed")
        if code != 0:
            raise PortalError(f"The desktop portal could not {method} ({code})")
        return results

    def _read_token(self) -> str | None:
        if not self.token_file:
            return None
        try:
            with open(self.token_file, encoding="utf-8") as handle:
                return handle.read().strip() or None
        except OSError:
            return None

    def _save_token(self, token: str | None) -> None:
        if not self.token_file or not token:
            return
        folder = os.path.dirname(self.token_file)
        if folder:
            os.makedirs(folder, mode=0o700, exist_ok=True)
        temporary = f"{self.token_file}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token)
        os.replace(temporary, self.token_file)

    def start(self, ask: bool = False) -> dict[str, Any]:

        with self.lock:
            if self.session:
                if not ask or self.clipboard:
                    return self.status()
                # Clipboard access can only be requested on a new session. Renew a partial
                # grant only after an explicit request, without restoring that same grant.
                self.close()
            if self.stopped and not ask:
                raise Refused(self.stopped)
            self.stopped = None
            try:
                return self._start(restore=not ask)
            except Refused as exc:
                self.stopped = str(exc)
                raise

    def _start(self, *, restore: bool = True) -> dict[str, Any]:
        from gi.repository import GLib

        for attempt in range(2):
            try:
                results = self._request(
                    "CreateSession",
                    "(a{sv})",
                    (),
                    {"session_handle_token": GLib.Variant("s", self._token())},
                    CALL_TIMEOUT_MS / 1000,
                )
                break
            except Refused:
                raise
            except PortalError as exc:
                if "DBus.Error.UnknownMethod" in str(exc):
                    raise NoPortal("This desktop doesn't let apps paste") from exc
                if attempt:
                    raise
                time.sleep(1)  # GNOME's half of the portal may still be starting
        session = str(results["session_handle"])
        self.session = session  # from now on, close() ends it if anything below fails
        try:
            return self._finish_start(session, restore=restore)
        except BaseException:
            self.close()
            raise

    def _finish_start(self, session: str, *, restore: bool = True) -> dict[str, Any]:
        from gi.repository import GLib

        # Before SelectDevices: the portal takes it only on a new session.
        try:
            self._call(CLIPBOARD, "RequestClipboard", ("(oa{sv})", (session, {})))
            asked_clipboard = True
        except PortalError as exc:
            asked_clipboard = False  # an older portal: keys only
            if os.environ.get("TALKIES_WAYLAND_DEBUG"):
                print(f"RequestClipboard: {exc}", file=sys.stderr)
        options = {
            "types": GLib.Variant("u", KEYBOARD),
            "persist_mode": GLib.Variant("u", PERSIST_UNTIL_REVOKED),
        }
        token = self._read_token() if restore else None
        if token:
            options["restore_token"] = GLib.Variant("s", token)
        self._request("SelectDevices", "(oa{sv})", (session,), options, CALL_TIMEOUT_MS / 1000)
        self.owner = self._portal_owner()
        results = self._request("Start", "(osa{sv})", (session, ""), {}, GRANT_TIMEOUT_SECONDS)
        if os.environ.get("TALKIES_WAYLAND_DEBUG"):
            shown = {k: v for k, v in results.items() if k != "restore_token"}
            print(f"Start: asked clipboard {asked_clipboard}, {shown}", file=sys.stderr)
        self.clipboard = asked_clipboard and bool(results.get("clipboard_enabled", False))
        self._save_token(results.get("restore_token"))
        if not int(results.get("devices", 0)) & KEYBOARD:
            raise Refused("The keyboard was not shared")
        # GNOME adds the session's keyboard a moment after Start answers: a key sent
        # sooner can be lost (tested: the Ctrl of the first Ctrl+A went missing).
        # The first key of a new session sometimes loses its modifier anyway (1 in 15
        # in a test): a tap of Ctrl, which does nothing alone, takes that place (0 in 45).
        time.sleep(SETTLE_SECONDS)
        self._send(KEYSYMS["ctrl"], 1)
        self._send(KEYSYMS["ctrl"], 0)
        time.sleep(SETTLE_SECONDS)
        return self.status()

    def _send(self, key: int, state: int, how: str = "Keysym") -> None:
        self._call(
            REMOTE_DESKTOP,
            f"NotifyKeyboard{how}",
            ("(oa{sv}iu)", (self.session, {}, key, state)),
        )

    def _keycode(self, name: str) -> int | None:
        """The key code to press for ``name``, None to press it by keysym (the usual way)."""

        if name not in US_KEYCODES:
            return None
        try:
            self.xkb = self.xkb or XkbLayouts()
            return letter_keycode(name, _gnome_layouts(), self.xkb.find)
        except Exception as exc:  # noqa: BLE001 - the keysym is right for most layouts
            print(f"Could not read the keyboard layout: {exc}", file=sys.stderr)
            return None

    def status(self) -> dict[str, Any]:
        return {"session": bool(self.session), "clipboard": self.clipboard, "stopped": self.stopped}

    def close(self) -> None:
        from gi.repository import Gio

        session, self.session = self.session, None
        self.clipboard = False
        if session:
            with contextlib.suppress(Exception):  # it may be gone already
                self.bus.call_sync(
                    PORTAL,
                    session,
                    SESSION,
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    CALL_TIMEOUT_MS,
                    None,
                )

    def _portal_owner(self) -> str | None:
        from gi.repository import Gio, GLib

        try:
            reply = self.bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetNameOwner",
                GLib.Variant("(s)", (PORTAL,)),
                None,
                Gio.DBusCallFlags.NONE,
                CALL_TIMEOUT_MS,
                None,
            )
        except GLib.Error:
            return None
        return reply.unpack()[0]

    def _again(self, work):
        """Run ``work`` in the session; if the portal restarted meanwhile (its session went
        with it), start a new one (the restore token: no dialog) and run it once more."""

        self.start()
        try:
            return work()
        except (Refused, Unreadable):
            raise
        except PortalError:
            if self._portal_owner() == self.owner:
                raise
            self.session = None
            self.clipboard = False
            self.start()
            return work()

    def keys(self, combo: str) -> None:
        presses: list[tuple[int, str]] = []
        for name, keysym in zip(key_names(combo), keysyms(combo), strict=True):
            code = self._keycode(name)
            if name == "z" and code not in (None, US_KEYCODES["z"]):
                # The layout in use has no Z, and the next one has it elsewhere: on W's key, if
                # it is a French one. Apps differ in which of the two they go by, and an undo
                # that arrives as Ctrl+W closes the tab.
                raise NoKey("The keyboard layout in use has no Z")
            presses.append((keysym, "Keysym") if code is None else (code, "Keycode"))

        def press() -> None:
            if key_names(combo)[-1] == "v":
                # GNOME asks once itself, at once. A program that does too (a virtual machine's
                # shared clipboard) may paste what it has, and ask for nothing more.
                early = self.asked - self.asked_at_offer > 1
                self.asked_at_paste = None if early or not self.own else self.asked
            pressed: list[tuple[int, str]] = []
            try:
                for key, how in presses:
                    self._send(key, 1, how)
                    pressed.append((key, how))
                    time.sleep(KEY_GAP_SECONDS)
            finally:
                for key, how in reversed(pressed):
                    self._send(key, 0, how)

        self._again(press)

    def paste_asked(self) -> bool | None:
        """Whether an app has asked for the text since the last paste key: one that pastes
        does. None where that can't be told: the text wasn't offered here, or something else read
        it before the key. Once something else is copied, nobody asks here any more."""

        if not (self.session and self.clipboard) or self.asked_at_paste is None:
            return None
        return self.asked > self.asked_at_paste

    def set_clipboard(self, offer: dict[str, bytes]) -> None:
        def offer_it() -> None:
            if not self.clipboard:
                raise PortalError("The desktop portal did not share the clipboard")
            self.offer = dict(offer)
            self.generation += 1
            self.served.clear()
            self.asked_at_offer = self.asked
            self._call(
                CLIPBOARD,
                "SetSelection",
                ("(oa{sv})", (self.session, {"mime_types": _string_list(list(offer))})),
            )
            self.own = True
            # Let GNOME take its copy before anything replaces it.
            self.served.wait(SERVE_SECONDS)

        self._again(offer_it)

    def get_clipboard(self) -> tuple[str, bytes] | None:
        """What the clipboard holds: (its type, its bytes), or None when empty or unknown."""

        def read() -> tuple[str, bytes] | None:
            if not self.clipboard:
                raise PortalError("The desktop portal did not share the clipboard")
            if self.own:
                kind = pick_type(list(self.offer))
                return (kind, self.offer[kind]) if kind else None
            kind = pick_type(self.owned_types)
            if not kind:
                return None
            from gi.repository import GLib

            fd = self._fd_call("SelectionRead", GLib.Variant("(os)", (self.session, kind)))
            data = _read_all(fd)
            if data is None:
                raise PortalError("The app that owns the clipboard did not hand it over")
            return (kind, data)

        return self._again(read)

    def get_clipboard_all(self) -> dict[str, bytes] | None:
        """Every type the clipboard holds worth putting back (keep_types, and the text)."""

        def read() -> dict[str, bytes] | None:
            if not self.clipboard:
                raise PortalError("The desktop portal did not share the clipboard")
            if self.own:
                return dict(self.offer) or None
            from gi.repository import GLib

            def fetch(kind: str) -> bytes | None:
                fd = self._fd_call("SelectionRead", GLib.Variant("(os)", (self.session, kind)))
                return _read_all(fd)

            held: dict[str, bytes] = {}
            text = next((kind for kind in TEXT_TYPES if kind in self.owned_types), None)
            if text is None:  # text/plain;charset=UTF-8 and the like
                text = next((kind for kind in self.owned_types if is_text(kind)), None)
            if text is not None:
                try:
                    data = fetch(text)
                except (PortalError, GLib.Error):
                    data = None
                if data is None:
                    # Putting back the rest without it would lose the plain text.
                    raise Unreadable("The app that owns the clipboard did not hand it over")
                held[text] = data  # under its own name: held_reply reads its charset
            total = 0
            for kind in keep_types(self.owned_types):
                try:
                    data = fetch(kind)
                except (PortalError, GLib.Error):
                    data = None  # this type is left out; the others still come back
                if not data:
                    continue
                total += len(data)
                if held and total > MAX_BYTES:
                    break
                held[kind] = data
            if not held and any("/" in kind or is_text(kind) for kind in self.owned_types):
                # Something is there and none of it came: replacing it would lose it.
                raise Unreadable("The app that owns the clipboard did not hand it over")
            return held or None

        return self._again(read)


def _string_list(values: list[str]):
    from gi.repository import GLib

    return GLib.Variant("as", values)


def _read_all(fd: int) -> bytes | None:
    """Read until the writer closes; None for an app that never finishes (a part of an image
    must not be put back as if it were the whole)."""

    chunks = []
    deadline = time.monotonic() + PIPE_TIMEOUT_SECONDS
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                return None
            chunk = os.read(fd, 65536)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> bool:
    """Write to an app that pastes; give up on one that stops reading."""

    deadline = time.monotonic() + PIPE_TIMEOUT_SECONDS
    view = memoryview(data)
    try:
        os.set_blocking(fd, False)
        while view:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            _, ready, _ = select.select([], [fd], [], left)
            if not ready:
                return False
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                continue
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


class Focus:
    """The app in front, through AT-SPI."""

    def __init__(self) -> None:
        self.atspi = None
        self.last: Any = None  # the app that was in front last time: checked first

    def _load(self):
        if self.atspi is None:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            Atspi.init()
            Atspi.set_timeout(250, 2000)  # a hung app must not hang a dictation
            self.atspi = Atspi
        return self.atspi

    def _active(self, app) -> bool:
        atspi = self.atspi
        for index in range(min(app.get_child_count(), 50)):
            window = app.get_child_at_index(index)
            if window is not None and window.get_state_set().contains(atspi.StateType.ACTIVE):
                return True
        return False

    def focused(self) -> dict[str, Any] | None:
        atspi = self._load()
        desktop = atspi.get_desktop(0)
        apps = []
        if self.last is not None:
            apps.append(self.last)
        apps.extend(desktop.get_child_at_index(i) for i in range(desktop.get_child_count()))
        for app in apps:
            try:
                if app is None or not self._active(app):
                    continue
                name = app.get_name() or ""
                if name == "gnome-shell":
                    continue  # the top bar or overview, not an app to type into
                self.last = app
                return {"pid": int(app.get_process_id()), "name": name}
            except Exception:  # noqa: BLE001 - an app quit or did not answer
                continue
        self.last = None
        return None


def handle(portal: Portal | None, focus: Focus, request: dict[str, Any]) -> dict[str, Any]:
    op = request.get("op")
    if op == "ping":
        return {"ok": True}
    if op == "focused":
        return {"ok": True, "app": focus.focused()}
    if portal is None:
        return {"ok": False, "error": "No session bus", "kind": "unavailable"}
    try:
        if op == "start":
            return {"ok": True, **portal.start(ask=bool(request.get("ask")))}
        if op == "status":
            return {"ok": True, **portal.status()}
        if op == "keys":
            portal.keys(str(request["combo"]))
            return {"ok": True}
        if op == "asked":
            return {"ok": True, "asked": portal.paste_asked()}
        if op == "set_clipboard":
            if "expect" in request:
                # Only over what the caller saw there: read again right before writing.
                now = held_reply(portal.get_clipboard_all())
                now.pop("ok", None)
                if now != request["expect"]:
                    return {"ok": False, "error": "The clipboard changed", "kind": "changed"}
            if "text" in request:
                offer = text_offer(str(request["text"]))
                if request.get("temporary"):
                    # A clipboard manager that knows the mark keeps this out of its history.
                    try:
                        portal.set_clipboard({**offer, HINT_TYPES[0]: HINT_SECRET})
                        return {"ok": True}
                    except PortalError:
                        pass  # a desktop that won't take the mark: the text without it
            elif "types" in request:
                offer = {}
                for kind, encoded in dict(request["types"]).items():
                    data = base64.b64decode(encoded)
                    if is_text(kind):
                        offer.update(text_offer(decode_text(kind, data)))
                    else:
                        offer[str(kind)] = data
            else:
                offer = {str(request["type"]): base64.b64decode(request["data"])}
            portal.set_clipboard(offer)
            return {"ok": True}
        if op == "get_clipboard":
            # "own": whether this session still owns the clipboard (another app copying the
            # same words as Talkies pasted is not Talkies' text).
            before = getattr(portal, "own", None)

            def owner() -> dict[str, bool]:
                # Read before and after the data: a change of owner between makes it False.
                after = getattr(portal, "own", None)
                if not isinstance(before, bool) or not isinstance(after, bool):
                    return {}
                return {"own": before and after}

            if request.get("all"):
                return {**held_reply(portal.get_clipboard_all()), **owner()}
            held = portal.get_clipboard()
            if held is None:
                return {"ok": True, "empty": True, **owner()}
            kind, data = held
            if is_text(kind):
                return {"ok": True, "text": decode_text(kind, data), **owner()}
            encoded = base64.b64encode(data).decode("ascii")
            return {"ok": True, "type": kind, "data": encoded, **owner()}
        if op == "close":
            portal.close()
            return {"ok": True}
    except Refused as exc:
        return {"ok": False, "error": str(exc), "kind": "refused"}
    except NoPortal as exc:
        return {"ok": False, "error": str(exc), "kind": "no_portal"}
    except NoKey as exc:
        return {"ok": False, "error": str(exc), "kind": "no_key"}
    except Unreadable as exc:
        return {"ok": False, "error": str(exc), "kind": "unreadable"}
    except (PortalError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc), "kind": "failed"}
    return {"ok": False, "error": f"Unknown request: {op}", "kind": "failed"}


def has_remote_desktop() -> bool:
    """Whether this desktop has the portal that pastes; True when that can't be told."""

    from gi.repository import Gio, GLib

    try:
        Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            PORTAL,
            PORTAL_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (REMOTE_DESKTOP, "version")),
            None,
            Gio.DBusCallFlags.NONE,
            CALL_TIMEOUT_MS,
            None,
        )
    except GLib.Error as exc:
        missing = ("InvalidArgs", "UnknownInterface", "UnknownMethod", "ServiceUnknown")
        return not any(f"DBus.Error.{name}" in exc.message for name in missing)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--token-file")
    parser.add_argument("--check", action="store_true", help="exit 0 when gi and Gio load")
    parser.add_argument("--portal", action="store_true", help="exit 0 when the desktop can paste")
    args = parser.parse_args(argv)
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import GLib
    except (ImportError, ValueError):
        return 3
    if args.check:
        return 0
    if args.portal:
        return 0 if has_remote_desktop() else 4
    try:
        portal: Portal | None = Portal(args.token_file)
    except GLib.Error:
        portal = None
    focus = Focus()
    loop = GLib.MainLoop()
    out_lock = threading.Lock()

    def answer(reply: dict[str, Any]) -> None:
        with out_lock, contextlib.suppress(OSError, ValueError):  # Talkies has gone
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()

    def work(jobs: queue.Queue) -> None:
        while (request := jobs.get()) is not None:
            try:
                reply = handle(portal, focus, request)
            except Exception as exc:  # noqa: BLE001 - one bad request must not end the helper
                reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "kind": "failed"}
            reply["id"] = request.get("id")
            answer(reply)

    # Two queues: asking for the app in front must not wait behind a paste, nor behind GNOME's
    # dialog the first time (each queue is served by one thread: AT-SPI is not thread-safe).
    portal_jobs: queue.Queue = queue.Queue()
    focus_jobs: queue.Queue = queue.Queue()
    workers = [
        threading.Thread(target=work, args=(jobs,), daemon=True)
        for jobs in (portal_jobs, focus_jobs)
    ]
    for worker in workers:
        worker.start()

    def serve() -> None:
        for line in sys.stdin:
            try:
                request = json.loads(line)
            except ValueError:
                answer({"ok": False, "error": "Not JSON", "kind": "failed"})
                continue
            jobs = focus_jobs if request.get("op") in ("focused", "ping") else portal_jobs
            jobs.put(request)
        for jobs in (portal_jobs, focus_jobs):
            jobs.put(None)
        for worker in workers:
            worker.join(timeout=5)
        GLib.idle_add(loop.quit)

    threading.Thread(target=serve, name="talkies-wayland-requests", daemon=True).start()
    with contextlib.suppress(KeyboardInterrupt):
        loop.run()
    if portal is not None:
        portal.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
