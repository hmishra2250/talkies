"""What the X11 listener asks the X server itself, beside the key events xinput prints.

Which keys are down now: an app that grabs the keyboard, for a menu or a screen lock, hides a
key's release from everyone else. And a mouse's side button, taken with a passive grab, so holding
it to talk doesn't also send the browser back.

libX11 through ctypes: Xlib's own library, which every X11 desktop has.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import logging
import threading
from typing import Any

from .hotkeys import KEY_PRESS, KEY_RELEASE

LOG = logging.getLogger(__name__)

# The X button numbers of a mouse's side buttons.
BUTTON_NUMBERS = {"Mouse_Back": 8, "Mouse_Forward": 9}

_ANY_MODIFIER = 1 << 15
_BUTTON_MASKS = (1 << 2) | (1 << 3)  # ButtonPressMask, ButtonReleaseMask
_ASYNC = 1  # GrabModeAsync
_BUTTON_PRESS, _BUTTON_RELEASE = 4, 5


class _ButtonEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("button", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _Event(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("button", _ButtonEvent), ("pad", ctypes.c_long * 24)]


_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_EXIT_HANDLER = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
_ERRORS = threading.Lock()  # Xlib has one error handler for the whole process


@_EXIT_HANDLER
def _stay(_display: Any, _data: Any) -> None:
    """The X server went away. Xlib would end the whole process; the calls just fail instead."""


def _library() -> Any:
    lib = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    display, window = ctypes.c_void_p, ctypes.c_ulong
    lib.XOpenDisplay.argtypes, lib.XOpenDisplay.restype = [ctypes.c_char_p], display
    lib.XCloseDisplay.argtypes = [display]
    lib.XDefaultRootWindow.argtypes, lib.XDefaultRootWindow.restype = [display], window
    lib.XConnectionNumber.argtypes = [display]
    lib.XQueryKeymap.argtypes = [display, ctypes.c_char * 32]
    lib.XPending.argtypes = [display]
    lib.XNextEvent.argtypes = [display, ctypes.POINTER(_Event)]
    lib.XSync.argtypes = [display, ctypes.c_int]
    lib.XGrabButton.argtypes = [
        *(display, ctypes.c_uint, ctypes.c_uint, window, ctypes.c_int),
        *(ctypes.c_uint, ctypes.c_int, ctypes.c_int, window, ctypes.c_ulong),
    ]
    lib.XUngrabButton.argtypes = [display, ctypes.c_uint, ctypes.c_uint, window]
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    lib.XSetIOErrorExitHandler.argtypes = [display, _EXIT_HANDLER, ctypes.c_void_p]
    return lib


class XKeys:
    """One connection to the X server, used by the listener's thread alone."""

    def __init__(self, lib: Any, display: int) -> None:
        self._lib, self._display = lib, display
        self._root = lib.XDefaultRootWindow(display)
        self._grabbed = 0

    @classmethod
    def open(cls) -> XKeys | None:
        """None without an X server, or with a libX11 (before 1.7.1) that would end Talkies along
        with the server."""

        try:
            lib = _library()
            display = lib.XOpenDisplay(None)
        except (OSError, AttributeError) as exc:
            LOG.info("Not asking X11 which keys are held: %s", exc)
            return None
        if not display:
            return None
        lib.XSetIOErrorExitHandler(display, _stay, None)
        return cls(lib, display)

    def fileno(self) -> int:
        return self._lib.XConnectionNumber(self._display)

    def down(self, keycode: int) -> bool | None:
        keys = (ctypes.c_char * 32)()
        if not self._lib.XQueryKeymap(self._display, keys) or not 0 < keycode < 256:
            return None
        return bool(keys.raw[keycode // 8] >> (keycode % 8) & 1)

    def take_button(self, number: int) -> bool:
        """Keep this mouse button for Talkies (0: none). False when another program has it."""

        if self._grabbed:
            self._lib.XUngrabButton(self._display, self._grabbed, _ANY_MODIFIER, self._root)
            self._lib.XSync(self._display, 0)
            self._grabbed = 0
        if not number:
            return True
        refused: list[bool] = []

        @_ERROR_HANDLER
        def note(_display: Any, _error: Any) -> int:  # BadAccess; Xlib's own ends the process
            refused.append(True)
            return 0

        with _ERRORS:
            before = self._lib.XSetErrorHandler(ctypes.cast(note, ctypes.c_void_p))
            try:
                self._lib.XGrabButton(
                    *(self._display, number, _ANY_MODIFIER, self._root, 0),
                    *(_BUTTON_MASKS, _ASYNC, _ASYNC, 0, 0),
                )
                self._lib.XSync(self._display, 0)
            finally:
                self._lib.XSetErrorHandler(before)
        self._grabbed = 0 if refused else number
        return not refused

    def button_moves(self) -> list[tuple[str, int]]:
        """(KEY_PRESS or KEY_RELEASE, button) for what the taken button has done since."""

        moves = []
        event = _Event()
        while self._lib.XPending(self._display) > 0:
            self._lib.XNextEvent(self._display, ctypes.byref(event))
            if event.type in (_BUTTON_PRESS, _BUTTON_RELEASE):
                kind = KEY_PRESS if event.type == _BUTTON_PRESS else KEY_RELEASE
                moves.append((kind, int(event.button.button)))
        return moves

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._lib.XCloseDisplay(self._display)
