"""Holding the X11 clipboard with a mark for clipboard managers, which xclip and GTK can't do.

A password manager marks what it copies (``x-kde-passwordManagerHint``, whose data is "secret"),
and clipboard managers that know the mark keep it out of their history. xclip offers one name at
a time, so its text has no mark; GTK 4 lists the mark but answers nothing for it, its name having
no slash, and then the mark isn't seen. This helper asks Xlib itself, through ctypes: it answers
each name with its bytes, and exits once something else is copied.

    python3 -I x11_owner.py    # stdin: {"types": {name: base64}, "expect": ...}; prints "ready"
                               # (or "changed"), then "read" each time an app asks for the text

"read" is written before the app gets its answer: what Talkies itself read is in the pipe by the
time its own read returns, and can be told from what an app reads later.

It imports only the standard library, and libX11, which is there wherever xclip runs. Small
clipboards only (MAX_BYTES): the X protocol hands over larger ones in steps, which GTK's does.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import ctypes.util
import importlib.util
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

MAX_BYTES = 128 * 1024
SELECTION_CLEAR, SELECTION_REQUEST, SELECTION_NOTIFY, PROPERTY_NOTIFY = 29, 30, 31, 28
PROPERTY_CHANGE_MASK = 1 << 22
XA_ATOM, XA_INTEGER, XA_STRING = 4, 19, 31
TEXT_NAMES = ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "TEXT")


class SelectionRequest(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("owner", ctypes.c_ulong),
        ("requestor", ctypes.c_ulong),
        ("selection", ctypes.c_ulong),
        ("target", ctypes.c_ulong),
        ("property", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
    ]


class SelectionNotify(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("requestor", ctypes.c_ulong),
        ("selection", ctypes.c_ulong),
        ("target", ctypes.c_ulong),
        ("property", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
    ]


class PropertyNotify(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("atom", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("state", ctypes.c_int),
    ]


class Event(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("request", SelectionRequest),
        ("notify", SelectionNotify),
        ("property", PropertyNotify),
        ("pad", ctypes.c_long * 24),
    ]


def offer(types: dict[str, bytes]) -> dict[str, bytes]:
    """What is answered for each name: text under every name an app may ask for it by."""

    found: dict[str, bytes] = {}
    for name, data in types.items():
        if name in TEXT_NAMES or name.casefold().startswith("text/plain"):
            found.update(dict.fromkeys(TEXT_NAMES, data))
            found["STRING"] = data.decode("utf-8", "replace").encode("latin-1", "replace")
        else:
            found[name] = data
    return found


def fits(types: dict[str, bytes]) -> bool:
    return sum(len(data) for data in types.values()) <= MAX_BYTES


def _xlib() -> Any:
    x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    display, number = ctypes.c_void_p, ctypes.c_ulong
    x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = display, [ctypes.c_char_p]
    x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = number, [display]
    x.XCreateSimpleWindow.restype = number
    x.XCreateSimpleWindow.argtypes = [display, number, *[ctypes.c_int] * 2]
    x.XCreateSimpleWindow.argtypes += [*[ctypes.c_uint] * 3, number, number]
    x.XInternAtom.restype = number
    x.XInternAtom.argtypes = [display, ctypes.c_char_p, ctypes.c_int]
    x.XSelectInput.argtypes = [display, number, ctypes.c_long]
    x.XWindowEvent.argtypes = [display, number, ctypes.c_long, ctypes.POINTER(Event)]
    x.XNextEvent.argtypes = [display, ctypes.POINTER(Event)]
    x.XSetSelectionOwner.argtypes = [display, number, number, number]
    x.XGetSelectionOwner.restype, x.XGetSelectionOwner.argtypes = number, [display, number]
    x.XChangeProperty.argtypes = [display, number, number, number, ctypes.c_int, ctypes.c_int]
    x.XChangeProperty.argtypes += [ctypes.c_void_p, ctypes.c_int]
    x.XSendEvent.argtypes = [display, number, ctypes.c_int, ctypes.c_long, ctypes.POINTER(Event)]
    x.XFlush.argtypes = [display]
    return x


def serve(types: dict[str, bytes], wanted: Any, stdout: Any) -> int:
    """Own the clipboard with ``types`` until something else is copied. ``wanted()`` is asked
    just before taking it: False, and what is there stays ("changed")."""

    x = _xlib()
    display = x.XOpenDisplay(None)
    if not display:
        return 1
    # An app that asked and has gone since is an X error, which by default ends the program.
    ignore = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda *_a: 0)
    x.XSetErrorHandler(ignore)

    def atom(name: str) -> int:
        return x.XInternAtom(display, name.encode(), 0)

    root = x.XDefaultRootWindow(display)
    window = x.XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0)
    clipboard, targets, timestamp = atom("CLIPBOARD"), atom("TARGETS"), atom("TIMESTAMP")
    utf8 = atom("UTF8_STRING")
    by_xclip = atom("XCLIP_OUT")  # where xclip has answers put: Talkies looking, not an app
    held = {atom(name): (name, data) for name, data in offer(types).items()}
    event = Event()
    # The time the clipboard is taken at has to be the server's own: a change to a property says.
    x.XSelectInput(display, window, PROPERTY_CHANGE_MASK)
    x.XChangeProperty(display, window, atom("TALKIES_TIME"), XA_INTEGER, 32, 2, None, 0)
    x.XWindowEvent(display, window, PROPERTY_CHANGE_MASK, ctypes.byref(event))
    since = event.property.time

    def answer(request: SelectionRequest) -> int:
        """The property the answer is in; 0 when there is none."""

        into = request.property or request.target  # an old client names no property
        if request.target == targets:
            names = [targets, timestamp, *held]
            data, kind, size, count = (ctypes.c_ulong * len(names))(*names), XA_ATOM, 32, len(names)
        elif request.target == timestamp:
            data, kind, size, count = (ctypes.c_ulong * 1)(since), XA_INTEGER, 32, 1
        elif request.target in held:
            name, data = held[request.target]
            if name in TEXT_NAMES or name == "STRING":
                who = b"checked\n" if into == by_xclip else b"read\n"
                with contextlib.suppress(OSError):  # Talkies has quit: nobody to tell
                    os.write(stdout.fileno(), who)
            kind = utf8 if name == "TEXT" else request.target
            size, count = 8, len(data)
        else:
            return 0
        x.XChangeProperty(display, request.requestor, into, kind, size, 0, data, count)
        return into

    if not wanted():
        print("changed", file=stdout, flush=True)
        return 0
    x.XSetSelectionOwner(display, clipboard, window, since)
    if x.XGetSelectionOwner(display, clipboard) != window:
        return 1
    print("ready", file=stdout, flush=True)
    while True:
        x.XNextEvent(display, ctypes.byref(event))
        if event.type == SELECTION_CLEAR:
            return 0  # something else was copied: nothing left to hold
        if event.type != SELECTION_REQUEST:
            continue
        request, reply = event.request, Event()
        reply.notify.type = SELECTION_NOTIFY
        reply.notify.requestor, reply.notify.selection = request.requestor, request.selection
        reply.notify.target, reply.notify.time = request.target, request.time
        reply.notify.property = answer(request) if request.selection == clipboard else 0
        x.XSendEvent(display, request.requestor, 0, 0, ctypes.byref(reply))
        x.XFlush(display)


def main() -> int:
    line = sys.stdin.readline()
    if not line:
        return 0  # a spare one, and Talkies has quit
    asked = json.loads(line)
    types = {str(name): base64.b64decode(data) for name, data in asked["types"].items()}
    expect = asked.get("expect")

    def wanted() -> bool:
        if expect is None:
            return True
        # By its path: this folder on sys.path would put its platform.py before Python's own.
        beside = Path(__file__).resolve().with_name("linux_clipboard.py")
        spec = importlib.util.spec_from_file_location("linux_clipboard", beside)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.still_expected(expect)

    return serve(types, wanted, sys.stdout)


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    sys.exit(main())
