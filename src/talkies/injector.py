from __future__ import annotations

import contextlib
import logging
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace

from . import apps, linux_clipboard, macos_pasteboard, place, terminal_paste, wayland
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)


# After the clipboard changes as a selection is copied: a second change soon after (a clipboard
# manager) means what is there may not be the selection.
SETTLE_SECONDS = 0.04
# Long enough for the app to take the paste before Return arrives (chat boxes would otherwise
# send what was there before).
SUBMIT_DELAY_SECONDS = 0.15
AIMS = 5  # windows that may come forward one after another before a paste gives up
# Where the field's text can be read, Return waits to see the words in it instead: this long at
# most, looking this often, and a moment more for the app to act on them.
ARRIVAL_SECONDS = 1.5
ARRIVAL_POLL_SECONDS = 0.03
ARRIVED_SECONDS = 0.05
# An undo on Wayland waits this long for the keys of the shortcut that asked for it to be let go
# of, and where the keyboards can't be read, as long as letting go usually takes.
LET_GO_SECONDS = 1.0
UNSEEN_KEYS_SECONDS = 0.4
TAKEN_SECONDS = 1.5  # past the usual delay, for a slow app to ask for the text (X11)
_RETURN_KEYCODE = 36  # kVK_Return
_DELETE_KEYCODE = 51  # kVK_Delete (backspace)
_LEFT_KEYCODE = 123  # kVK_LeftArrow
_RIGHT_KEYCODE = 124  # kVK_RightArrow


def _looking() -> contextlib.AbstractContextManager[None]:
    """For as long as it takes to paste, the fields are read by one helper (Linux), which says in
    milliseconds whether the keyboard is still where it was."""

    if IS_MACOS:
        return contextlib.nullcontext()
    from . import linux_context

    return linux_context.staying()


def _left_the_field() -> bool:
    """Whether the keyboard is seen to have left the field read last, just now (Linux; on macOS
    the field itself is read again that fast)."""

    if IS_MACOS:
        return False
    from . import linux_context

    return linux_context.still_there() is False


def _mac_screen_away() -> bool:
    """Whether the screen is locked, or another user's: keys go to the lock screen then."""

    import Quartz

    session = Quartz.CGSessionCopyCurrentDictionary()
    if not session:
        return False  # can't be told
    on_screen = session.get("kCGSSessionOnConsoleKey", True)
    return bool(session.get("CGSSessionScreenIsLocked")) or not on_screen


def _press_mac_key(keycode: int) -> None:
    """Post a key with no modifiers: a still-held hold key must not turn Return into fn+Return."""

    import Quartz

    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, keycode, down)
        Quartz.CGEventSetFlags(event, 0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.01)


def _press_mac_arrow(keycode: int, *, shift: bool = False, times: int = 1) -> None:
    """Post an arrow key, with Shift or nothing else, flagged as the arrow keys are."""

    import Quartz

    flags = Quartz.kCGEventFlagMaskNumericPad | Quartz.kCGEventFlagMaskSecondaryFn
    if shift:
        flags |= Quartz.kCGEventFlagMaskShift
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for _ in range(times):
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(source, keycode, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            time.sleep(0.002)


class InjectionError(RuntimeError):
    pass


class EditRefused(InjectionError):
    """A spoken edit not made: what Talkies pasted is not just before the cursor any more (or
    can't be checked there). Raised before anything in the app has changed.

    ``paste``: the cursor is known to be a plain cursor in the app in front, with nothing
    selected, so the words said may go in there as an ordinary dictation. Otherwise (text
    selected, another app or field, no way to tell) nothing may be pasted at all.
    """

    def __init__(self, message: str, *, paste: bool = False) -> None:
        super().__init__(message)
        self.paste = paste


class UndoByHand(InjectionError):
    """Nothing was pressed, as when it isn't known which key is Z: the user can still undo."""

    def __init__(self, shortcut: str, why: str = "") -> None:
        self.shortcut = shortcut
        super().__init__(
            why
            or "Nothing was undone: Talkies couldn’t tell which key is Z in this keyboard layout. "
            f"Press {shortcut} yourself."
        )


class AccessibilityRequired(InjectionError):
    """Pasting is blocked until Talkies is allowed to control the computer (macOS)."""


class FocusChanged(InjectionError):
    """Another app came to the front, so the text was left on the clipboard, not pasted."""


class NotWhereStarted(FocusChanged):
    """With "Only paste where I started": the field is not the one the dictation started in
    (``verdict`` place.MOVED), or that couldn't be checked (place.UNKNOWN). Nothing was pasted
    and the clipboard is as it was: the caller keeps the words and asks."""

    def __init__(self, verdict: str) -> None:
        super().__init__(MOVED_AWAY if verdict == place.MOVED else FIELD_UNKNOWN)
        self.verdict = verdict


class NewerBeganThere(NotWhereStarted):
    """A dictation begun after this one is for the app in front (``not_into`` says so): the
    words would be taken for its own. Nothing was pasted and the clipboard is as it was."""

    def __init__(self) -> None:
        super().__init__(place.MOVED)


class CopiedMeanwhile(InjectionError):
    """Something else was copied as Talkies pasted. That copy stays on the clipboard."""

    def __init__(self) -> None:
        super().__init__(COPIED_MEANWHILE)


class _Aside(Exception):
    """Another window or app came forward just before the paste key: aim again (inject)."""


class PartlyPasted(InjectionError):
    """A long dictation goes into a terminal in pieces, and it had to stop after the first."""


FOCUS_CHANGED = (
    "Another app came to the front, so the result was not pasted there. "
    "It is on the clipboard and in History"
)
NOT_IN_FRONT = "The app that received the paste is not in front"
FIELD_CHANGED = (
    "The selection moved to another window, field or place, so the result was not pasted "
    "there. It is on the clipboard and in History"
)

MOVED_AWAY = "You moved to another field, so nothing was pasted. The text is in History"
FIELD_UNKNOWN = "Couldn’t check the field, so nothing was pasted. The text is in History"
PARTLY_PASTED = (
    "Only the first part was pasted, because the keyboard moved. All of it is on the clipboard "
    "and in History"
)
PARTLY_COPIED = (
    "Only the first part was pasted, because something else was copied. All of it is in History"
)
COPY_KEPT = "Something was copied meanwhile: the clipboard is left as it is"  # for the log
ONLY_LINE_BREAKS = "A line break alone could be Return in this terminal, so it was not pasted"


# Mac terminals: their text is the session, not an editable field; keys there go to the shell.
TERMINAL_APPS = {"Terminal", "iTerm2", "Ghostty", "Alacritty", "kitty", "WezTerm", "Warp", "Hyper"}

# In what a window says it is under X11 (WM_CLASS). wayland.WAYLAND_TERMINALS is the same by the
# names of their programs: one that is new belongs in both.
TERMINAL_WINDOW_CLASSES = {
    "alacritty",
    "blackbox",
    "ghostty",
    "gnome-terminal",
    "gnome-terminal-server",
    "kgx",
    "kitty",
    "konsole",
    "lxterminal",
    "mate-terminal",
    "org.gnome.console",
    "ptyxis",
    "qterminal",
    "terminator",
    "tilix",
    "wezterm",
    "xfce4-terminal",
    "xterm",
}


def _mac_raise(window: object) -> None:
    import ApplicationServices as AX

    AX.AXUIElementPerformAction(window, "AXRaise")
    AX.AXUIElementSetAttributeValue(window, "AXMain", True)


def _mac_focus(element: object) -> None:
    import ApplicationServices as AX

    AX.AXUIElementSetAttributeValue(element, "AXFocused", True)


def _ends_with(before: str, text: str) -> bool:
    """Whether the text before the cursor ends with ``text``'s last words, as an app may have
    set them (curly quotes, a space or line break of its own, a full stop kept outside)."""

    said = "".join(re.findall(r"\w", text.casefold()))[-40:]
    if not said:
        return before.rstrip().endswith(text.strip())
    return "".join(re.findall(r"\w", before.casefold())).endswith(said)


def _utf16_length(text: str) -> int:
    """Length as Accessibility counts it (UTF-16 code units: an emoji is two)."""

    return len(text.encode("utf-16-le")) // 2


def _keystrokes(text: str) -> int:
    """How many Left presses step back over ``text``: one per character as an editor sees it,
    so accents, emoji modifiers and joined emoji count with the character they belong to."""

    count = 0
    joined = False
    previous_flag = False
    for character in text:
        code = ord(character)
        if joined:  # the character after a zero-width joiner is part of the one before
            joined = False
            continue
        if character == "\u200d":
            joined = True
            continue
        if (
            unicodedata.combining(character)
            or 0xFE00 <= code <= 0xFE0F
            or 0x1F3FB <= code <= 0x1F3FF
        ):
            continue
        flag = 0x1F1E6 <= code <= 0x1F1FF  # a flag is two regional indicators
        if flag and previous_flag:
            previous_flag = False
            continue
        previous_flag = flag
        count += 1
    return count


def _same_text(copied: str | None, expected: str) -> bool:
    """Exactly the text, but for how the app writes line breaks."""

    if copied is None:
        return False
    return copied.replace("\r\n", "\n").replace("\r", "\n") == expected


def _same_element(first: object, second: object) -> bool:
    from CoreFoundation import CFEqual

    return first is not None and second is not None and bool(CFEqual(first, second))


def _mac_focused_element(pid: str) -> object | None:
    """The control with the keyboard focus in the app, to tell later whether it still has it."""

    import ApplicationServices as AX

    from .context import _get

    app = AX.AXUIElementCreateApplication(int(pid))
    AX.AXUIElementSetMessagingTimeout(app, 0.25)
    return _get(app, AX.kAXFocusedUIElementAttribute)


@dataclass(frozen=True, slots=True)
class Destination:
    """Where an edit of a selection started, to paste its result only there: the app or window
    (``target``, from capture_target), and what the platform shows of the rest. On macOS, the
    focused control's window (an Accessibility element and the window server's number for it),
    the control, and its selected range; on Linux, through AT-SPI, the window and the focused
    object (keys naming them on the bus) and the selection. None where it couldn't be read."""

    target: str | None
    window: object | None = None
    window_number: int | None = None
    field: object | None = None
    span: tuple[int, int] | None = None
    title: str = ""  # the window's; a title can change as one types
    # From capture_place, for place.compare: what the field is called, whether it takes text,
    # and for a terminal, what is inside it (terminal_paste.inside) and whether its window
    # holds only one.
    label: str = ""
    writable: bool = False
    terminal: bool = False
    single: bool = False
    inside: frozenset[str] | None = None

    @property
    def known(self) -> bool:
        """Whether anything beyond the app was read."""

        parts = (self.window, self.window_number, self.field, self.span)
        return any(part is not None for part in parts)

    @property
    def verifiable(self) -> bool:
        """Whether the field and the place in it were both read: only then can the same words
        selected in another field, or further on in this one, be told apart."""

        return self.field is not None and self.span is not None

    @property
    def bare_cursor(self) -> bool:
        """Whether nothing was selected, only the cursor placed: some apps (VS Code) copy the
        whole line then, which is not a selection."""

        return self.span is not None and int(self.span[1]) == 0


AROUND_CURSOR = 512  # characters read on each side of the cursor, to fit a dictation in

# Accessibility's roles for a control one writes in (a page's editable areas included).
WRITABLE_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}


def _mac_destination(pid: str) -> Destination:
    """The focused control of the app ``pid``: its window, the control and its selection."""

    import ApplicationServices as AX

    from .context import _get, front_window, selected_range

    app = AX.AXUIElementCreateApplication(int(pid))
    AX.AXUIElementSetMessagingTimeout(app, 0.25)
    focused = _get(app, AX.kAXFocusedUIElementAttribute)
    window = None
    if focused is not None:
        window = _get(focused, AX.kAXWindowAttribute)
    if window is None:
        window = _get(app, AX.kAXFocusedWindowAttribute)
    title = _get(window, AX.kAXTitleAttribute) if window is not None else None
    role = str(_get(focused, AX.kAXRoleAttribute) or "") if focused is not None else ""
    called = [
        _get(focused, name) if role in WRITABLE_ROLES else None
        for name in (AX.kAXTitleAttribute, "AXDescription", "AXPlaceholderValue")
    ]
    return Destination(
        target=str(pid),
        window=window,
        window_number=front_window(str(pid)),
        field=focused,
        span=selected_range(focused) if focused is not None else None,
        title=str(title or ""),
        label=" ".join(str(name) for name in called if name),
        writable=role in WRITABLE_ROLES,
    )


def _linux_destination(target: str | None) -> Destination:
    """The focused AT-SPI object of the window ``target`` (X11) or app (Wayland)."""

    from . import linux_context

    if target and target.startswith("wayland:"):
        found = linux_context.focus(pid=wayland.target_pid(target))
    else:
        found = linux_context.focus(target)
    if not isinstance(found, dict):
        return Destination(target=target)
    span = found.get("span")
    return Destination(
        target=target,
        window=found.get("window") or None,
        field=found.get("field") or None,
        span=(int(span[0]), int(span[1])) if isinstance(span, list) and len(span) == 2 else None,
        title=str(found.get("title") or ""),
        label=str(found.get("label") or ""),
        writable=bool(found.get("writable")),
    )


def _mac_selected_text(element: object) -> str | None:
    import ApplicationServices as AX

    from .context import _get

    value = _get(element, AX.kAXSelectedTextAttribute)
    return value if isinstance(value, str) else None


def _mac_focused_text(pid: str, *, empty: bool = False) -> tuple[object, str, int, int] | None:
    """The focused text control of the app: (element, its text, cursor, selection length), in
    UTF-16 units; None when it shows no text through Accessibility, or holds none (unless
    ``empty``)."""

    import ApplicationServices as AX

    from .context import _get, _secure, selected_range

    app = AX.AXUIElementCreateApplication(int(pid))
    AX.AXUIElementSetMessagingTimeout(app, 0.25)
    focused = _get(app, AX.kAXFocusedUIElementAttribute)
    if focused is None:
        return None
    if _secure(focused):
        raise EditRefused("Not in a password field")
    value = _get(focused, AX.kAXValueAttribute)
    span = selected_range(focused)
    if not isinstance(value, str) or not (value or empty) or span is None:
        return None
    return focused, value, span[0], span[1]


def _mac_select(element: object, location: int, length: int) -> bool:
    import ApplicationServices as AX

    span = AX.AXValueCreate(AX.kAXValueCFRangeType, (location, length))
    error = AX.AXUIElementSetAttributeValue(element, AX.kAXSelectedTextRangeAttribute, span)
    return error == AX.kAXErrorSuccess


def _run(command: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    if input_text is not None:
        # xclip forks a selection-owning child. Never give that child captured pipes:
        # subprocess.run would wait forever for the inherited pipe to close.
        return subprocess.run(
            command,
            input=input_text,
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    # An app that never answers for its clipboard must not hold up a paste (or its finish).
    timeout = CLIPBOARD_READ_SECONDS if command[:1] == ["xclip"] else None
    try:
        return subprocess.run(
            command,
            input=input_text,
            text=True,
            # An image (or other bytes) on the clipboard read as text must not raise: the check that
            # follows only compares, so undecodable bytes are replaced.
            errors="replace",
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, TIMED_OUT, stdout="", stderr="timed out")


def _run_bytes(command: list[str], *, data: bytes | None = None) -> bytes | None:
    """Run a clipboard tool on raw bytes (an image); its output, or None when it failed."""

    if data is not None:
        # As in _run: xclip's selection-owning child must not hold a captured pipe.
        result = subprocess.run(
            command, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
        return b"" if result.returncode == 0 else None
    try:  # an app that never hands its clipboard over must not hold up a paste
        result = subprocess.run(
            command, capture_output=True, check=False, timeout=CLIPBOARD_READ_SECONDS
        )
    except subprocess.TimeoutExpired:
        return None
    return result.stdout if result.returncode == 0 else None


_X11_CLIPBOARD = ["xclip", "-selection", "clipboard"]
CLIPBOARD_READ_SECONDS = 3.0
TIMED_OUT = 124  # _run's return code for an xclip that didn't finish in time
CLIPBOARD_UNREADABLE = (
    "The clipboard couldn't be read, so nothing was pasted and it was left as it was. "
    "The text is in History"
)
PASTE_UNCERTAIN = (
    "The keyboard moved as Talkies pasted, so the result may have gone elsewhere. It is on "
    "the clipboard and in History"
)
COPIED_MEANWHILE = (
    "Something else was copied as Talkies pasted, so nothing was pasted. The text is in History"
)


# What a Linux clipboard held, to put back: ("text", its text); (a MIME type, its bytes) for
# one other type (a copied image); ("types", {MIME type: bytes}) for several, the text under
# linux_clipboard.TEXT (text with HTML from a browser, a file list); None when empty.
Saved = tuple[str, "str | bytes | dict[str, bytes]"] | None


def _saved(text: str | None, others: dict[str, bytes]) -> Saved:
    from .linux_clipboard import TEXT

    if not others:
        return ("text", text) if text is not None else None
    if text is None and len(others) == 1:
        return next(iter(others.items()))
    if text is not None:
        others = {TEXT: text.encode("utf-8"), **others}
    return ("types", others)


def _saved_text(saved: Saved) -> str | None:
    """The text of what a clipboard held, or None when it held none."""

    from .linux_clipboard import TEXT

    if saved is None:
        return None
    kind, data = saved
    if kind == "text":
        return str(data)
    if kind == "types" and isinstance(data, dict) and TEXT in data:
        return bytes(data[TEXT]).decode("utf-8", errors="replace")
    return None


def _x11_text() -> str | None:
    text = _run([*_X11_CLIPBOARD, "-o"])
    return text.stdout if text.returncode == 0 else None


def _lines(text: str | None) -> str | None:
    return None if text is None else text.replace("\r\n", "\n").replace("\r", "\n")


def _holds_only(saved: Saved, text: str) -> bool:
    """Whether a clipboard (as read now) holds just ``text``, as Talkies placed it: the same
    text, and nothing besides (another copy of the same words with formatting is not it)."""

    if saved is not None and saved[0] == "types" and isinstance(saved[1], dict):
        from .linux_clipboard import HINT_TYPES, TEXT

        # The mark of a text that only passes through (wayland.clipboard_set) is Talkies' own.
        if TEXT in saved[1] and set(saved[1]) == {TEXT, *HINT_TYPES}:
            saved = ("text", _saved_text(saved) or "")
    return saved is not None and saved[0] == "text" and _lines(str(saved[1])) == _lines(text)


def _x11_targets() -> list[str] | None:
    targets = _run([*_X11_CLIPBOARD, "-t", "TARGETS", "-o"])
    return sorted(targets.stdout.split()) if targets.returncode == 0 else None


def _x11_reading() -> dict | None:
    """What the X11 clipboard offers now ({"targets": sorted names, "text": its text or None
    when it has none}), to tell one clipboard from the next; None when it couldn't be read."""

    from .linux_clipboard import decode_text

    names = _x11_targets()
    if names is None:
        return None
    read = _run([*_X11_CLIPBOARD, "-o"])
    if read.returncode == TIMED_OUT:
        return None
    text = read.stdout if read.returncode == 0 else None
    if text is None:
        plain = next((name for name in names if name.casefold().startswith("text/plain")), None)
        if plain is not None:
            data = _run_bytes([*_X11_CLIPBOARD, "-t", plain, "-o"])
            if data is None:
                return None
            text = decode_text(plain, data)
    return {"targets": names, "text": _lines(text)}


def _x11_state() -> dict | None:
    """The X11 clipboard as an expectation to restore against ({"targets", "text"}): only
    when it holds text. Anything else (nothing, an image, a failed read) can't be told apart
    from a later copy of the same kind, so it is never taken as Talkies' own."""

    reading = _x11_reading()
    return reading if reading is not None and reading["text"] is not None else None


def _x11_clipboard() -> Saved:
    """What the X11 clipboard holds, to put back later (Saved): its text and every other type
    it offers (linux_clipboard.keep_types), not only the text."""

    from .linux_clipboard import decode_text, is_data, is_text, read_types

    targets = _run([*_X11_CLIPBOARD, "-t", "TARGETS", "-o"])
    names = targets.stdout.split() if targets.returncode == 0 else []
    read = _run([*_X11_CLIPBOARD, "-o"])
    if TIMED_OUT in (targets.returncode, read.returncode):
        return wayland.UNREADABLE  # an owner that didn't answer: not "empty"
    text = read.stdout if read.returncode == 0 else None
    if text is None:
        # An owner offering its text only as text/plain (no UTF8_STRING, xclip's default).
        plain = next((name for name in names if name.casefold().startswith("text/plain")), None)
        data = _run_bytes([*_X11_CLIPBOARD, "-t", plain, "-o"]) if plain else None
        text = decode_text(plain, data) if plain and data is not None else None
    if text is None and any(is_text(name) for name in names):
        return wayland.UNREADABLE  # its text is offered and didn't come: not safe to replace
    others = read_types(names, lambda kind: _run_bytes([*_X11_CLIPBOARD, "-t", kind, "-o"]))
    saved = _saved(text, others)
    if saved is None and any(is_data(name) for name in names):
        return wayland.UNREADABLE  # something there, none of it read: not "empty"
    return saved


def _own_clipboard(types: dict[str, bytes], expect: dict | None = None) -> bool | str:
    from . import linux_clipboard

    return linux_clipboard.own(types, expect=expect)


def _x11_restore(saved: Saved, expect: dict | None = None) -> bool:
    """Put ``saved`` back; whether it was. With ``expect`` (an _x11_state: what Talkies left
    there), only while the clipboard still holds exactly that, read again immediately before
    writing (by the GTK helper, when it does the writing)."""

    if saved == wayland.UNREADABLE:
        return False
    if saved is not None and saved[0] == "types":
        types = dict(saved[1])  # type: ignore[arg-type]
        owned = _own_clipboard(types, expect)
        if owned == "changed":
            return False  # copied while the helper started: that copy stays
        if owned:
            return True
        # No GTK 4 helper: the text alone (or the first type) goes back, through xclip.
        text = _saved_text(saved)
        saved = ("text", text) if text is not None else next(iter(types.items()))
    if expect is not None and _x11_state() != expect:
        return False  # something else was copied: it stays
    if saved is not None and saved[0] != "text":
        _run_bytes([*_X11_CLIPBOARD, "-t", saved[0], "-in"], data=bytes(saved[1]))  # type: ignore[arg-type]
        return True
    _run([*_X11_CLIPBOARD, "-in"], input_text=str(saved[1]) if saved else "")
    return True


def _general_pasteboard():
    from AppKit import NSPasteboard

    return NSPasteboard.generalPasteboard()


def _mac_pasteboard_items(board) -> list[dict[str, object]]:
    """Every item on the pasteboard with the data of each of its types (text, an image, a
    file), so it can be put back exactly; pbpaste would see only the text."""

    saved = []
    for item in board.pasteboardItems() or ():
        kinds = {}
        for kind in item.types() or ():
            data = item.dataForType_(kind)
            if data is not None:
                kinds[str(kind)] = data
        if kinds:
            saved.append(kinds)
    return saved


def _mac_snapshot(board) -> tuple[int, list[dict[str, object]]]:
    """The change count and every item, read with nothing copied in between: a copy made while
    the items are read would leave them half one clipboard, half the next."""

    for _ in range(3):
        before = board.changeCount()
        items = _mac_pasteboard_items(board)
        if board.changeCount() == before:
            return before, items
    return before, []  # changing as it is read: nothing reliable to put back


def _mac_restore_pasteboard(board, saved: list[dict[str, object]]) -> None:
    with macos_pasteboard.own():
        _mac_put_back(board, saved)


def _mac_put_back(board, saved: list[dict[str, object]]) -> None:
    from AppKit import NSPasteboardItem

    if any(macos_pasteboard.CONCEALED in kinds for kinds in saved):
        # A password manager's copy. Whether it was for this Mac alone can't be read back, so
        # it isn't offered to the user's other devices as it goes back.
        from AppKit import NSPasteboardContentsCurrentHostOnly

        board.prepareForNewContentsWithOptions_(NSPasteboardContentsCurrentHostOnly)
    else:
        board.clearContents()
    items = []
    for kinds in saved:
        item = NSPasteboardItem.alloc().init()
        for kind, data in kinds.items():
            item.setData_forType_(data, kind)
        items.append(item)
    if items:
        board.writeObjects_(items)


def _post_mac_copy() -> None:
    from .macos import send_copy

    send_copy()


def active_window_id() -> str | None:
    result = _run(["xdotool", "getactivewindow"])
    window_id = result.stdout.strip()
    return window_id if result.returncode == 0 and window_id else None


def window_app_name(window_id: str | None) -> str | None:
    if IS_MACOS:
        from .macos import frontmost_app

        pid, name = frontmost_app()
        return name if pid == window_id else None
    if wayland.target_name(window_id):
        return wayland.target_name(window_id)
    if not window_id or not shutil.which("xprop"):
        return None
    result = _run(["xprop", "-id", window_id, "WM_CLASS"])
    if result.returncode != 0:
        return None
    names = re.findall(r'"([^"]+)"', result.stdout)
    if names and names[-1].startswith("dev.talkies"):
        return "Talkies"  # its own window, whose class is its app id
    return names[-1] if names else None


def active_window_paste_shortcut(window_id: str | None = None) -> str:
    window_id = window_id or active_window_id()
    if not window_id:
        return "ctrl+v"
    if shutil.which("xprop"):
        result = _run(["xprop", "-id", window_id, "WM_CLASS"])
    else:
        result = _run(["xdotool", "getwindowname", window_id])
    window_class = result.stdout.strip().casefold()
    if any(name in window_class for name in TERMINAL_WINDOW_CLASSES):
        return "ctrl+shift+v"
    return "ctrl+v"


class PasteNotAllowed(InjectionError):
    """Wayland: GNOME's remote interaction was refused or stopped, so text is only copied."""


def _wayland_press(combo: str) -> None:
    try:
        wayland.press(combo)
    except wayland.HelperError as exc:
        if exc.kind == "no_key":
            raise UndoByHand("Ctrl+Z") from exc
        if exc.kind == "refused":
            raise PasteNotAllowed(
                f"{exc}. The text is on the clipboard: paste it with Ctrl+V. To be asked again, "
                "run talkies restart in a terminal."
            ) from exc
        if exc.kind == "no_portal":
            raise PasteNotAllowed(
                f"{exc}. The text is on the clipboard: paste it with Ctrl+V, or Ctrl+Shift+V in "
                "a terminal."
            ) from exc
        raise InjectionError(f"Could not press {combo}: {exc}") from exc


def _shortcut_let_go() -> None:
    """Wait for the modifiers of the desktop shortcut that runs ``talkies undo-paste``: with Shift
    still down, Ctrl+Z would be Redo. (On X11 xdotool lets go of them itself.)"""

    from . import evdev_keys

    up = evdev_keys.modifiers_up(LET_GO_SECONDS)
    if up is None:
        time.sleep(UNSEEN_KEYS_SECONDS)
    elif not up:
        raise UndoByHand(
            "Ctrl+Z",
            "Nothing was undone: Ctrl, Shift, Alt or Super was still held. Let go of the "
            "shortcut's keys and try again, or press Ctrl+Z yourself.",
        )


def _wayland_terminal(target: str | None) -> bool:
    """A terminal by AT-SPI's name for it, or an Xwayland window of a terminal's class."""

    if target is None:
        return False
    if target.startswith("wayland:"):
        return wayland.is_terminal(target)
    return active_window_paste_shortcut(target) != "ctrl+v"


def _wayland_saved(every: bool = True) -> Saved:
    """The clipboard: every type (to put back), or its text alone (``every`` False)."""

    try:
        return wayland.clipboard_get(every=every)
    except wayland.HelperError:
        return None


@dataclass(slots=True)
class TextInjector:
    restore_clipboard: bool = True
    restore_delay_ms: int = 350
    # The app (macOS) or window the last paste was sent to, taken as it was sent.
    pasted_into: str | None = None
    # Long dictations go into a terminal in pieces short enough for a coding agent to show
    # (terminal_paste).
    readable_terminals: bool = False
    # The user's clipboard goes back on a thread of its own, once the app has had time to take
    # the text: the pill needn't wait for it. settle() waits.
    restores_later: bool = False
    # X11: a dictation passing through is marked for clipboard managers, and the helper that
    # holds it says when an app has taken it (linux_clipboard.Passing).
    marks_passing: bool = False
    # Called when no app asked for the text of a paste, which then wasn't pasted: with the time
    # (monotonic) of its key, and whether the text is on the clipboard (nothing newer was copied).
    on_unasked: Callable[[float, bool], None] | None = None
    # The daemon's, on Linux: returns once a modifier held as the talk key is up, as a simulated
    # key would be pressed together with it. The Mac's simulated keys carry their own modifiers.
    wait_for_keys: Callable[[], None] = lambda: None
    _restoring: threading.Thread | None = None

    def settle(self) -> None:
        """Wait until the user's clipboard is back after the last paste: before anything else
        uses the clipboard, and before Talkies quits."""

        restoring, self._restoring = self._restoring, None
        if restoring is not None and restoring is not threading.current_thread():
            restoring.join()

    def _none_newer(self, not_into: Callable[[str | None], bool], target: str | None) -> None:
        """Raise when a newer dictation began in ``target``. Asking waits for one just starting,
        whose key is then down: that is waited for too, and what began meanwhile asked about."""

        for _ in range(2):
            if not_into(target):
                raise NewerBeganThere
            self.wait_for_keys()

    def _put_back(
        self,
        restore: Callable[[], None],
        *,
        sent: bool,
        unasked: Callable[[float], bool] | None = None,
        leave: Callable[[], bool] = lambda: False,
    ) -> None:
        """Put the user's clipboard back with ``restore``: when the paste key was ``sent``, not
        before the app has had time to read what is there now. Where it is known whether any app
        has (``unasked``), a slow one gets longer: it would paste the old clipboard instead. When
        none has, the text wasn't pasted: ``leave`` it there, unless something else has been
        copied, and say so (``on_unasked``, told whether it is there)."""

        at = time.monotonic()

        def later() -> None:
            if sent:
                time.sleep(self.restore_delay_ms / 1000)
                if unasked is not None and unasked(TAKEN_SECONDS):
                    there = leave()
                    LOG.info("No app asked for the text pasted (still on the clipboard: %s)", there)
                    if self.on_unasked is not None:
                        self.on_unasked(at, there)
                    return
            restore()

        if not (sent and self.restores_later):
            later()
            return

        def on_its_own() -> None:
            try:
                later()
            except Exception:  # noqa: BLE001 - a thread's end: said in the log, not raised
                LOG.exception("The clipboard could not be put back")

        # Not a daemon thread: Talkies doesn't exit with its own text left on the clipboard.
        self._restoring = threading.Thread(target=on_its_own, name="talkies-clipboard")
        self._restoring.start()

    def _arrival(
        self,
        target: str | None,
        text: str,
        into: Destination | None,
        taken: Callable[[float], bool] | None = None,
    ) -> Callable[[], bool | None]:
        """Called before the paste key: what it returns then waits to see ``text`` in the field.
        True once it is there, False when the field was read all along and it never came, None
        where the field can't be read (after the time a paste is usually given). ``into`` is
        the field: when it wasn't read, its text isn't asked for, as an app that doesn't answer
        would hold the paste up a second time."""

        before = self.around_cursor(target) if into and into.field is not None else None

        def arrived() -> bool | None:
            if before is None and taken is not None:
                # Not to be seen in the field, but known to have been asked for by an app.
                if not taken(ARRIVAL_SECONDS):
                    return False
                time.sleep(SUBMIT_DELAY_SECONDS)
                return True
            limit = SUBMIT_DELAY_SECONDS if before is None else ARRIVAL_SECONDS
            until = time.monotonic() + limit
            while True:
                now = self.around_cursor(target) if before is not None else None
                if now is not None and now != before and _ends_with(now[0], text):
                    time.sleep(ARRIVED_SECONDS)
                    return True
                if (left := until - time.monotonic()) <= 0:
                    return None if before is None else False
                time.sleep(min(ARRIVAL_POLL_SECONDS, left))

        return arrived

    def capture_target(self) -> str | None:
        if IS_MACOS:
            from . import keylayout
            from .macos import frontmost_app

            # The paste, copy or undo that may follow presses this layout's V, C or Z.
            keylayout.current.prepare()
            return frontmost_app()[0]
        if wayland.is_wayland():
            return wayland.active_target()
        return active_window_id() if shutil.which("xdotool") else None

    def capture_destination(self, target: str | None) -> Destination:
        """Where the keyboard is in ``target`` (from capture_target), as far as can be told:
        taken as an edit of the selection starts, and checked with confirm_destination before
        its result replaces the selection."""

        if not target:
            return Destination(target=target)
        try:
            if IS_MACOS:
                return _mac_destination(target)
            return _linux_destination(target)
        except Exception:  # noqa: BLE001 - nothing more known; confirm_destination says so
            LOG.debug("Could not read the focused field", exc_info=True)
            return Destination(target=target)

    def confirm_destination(self, start: Destination | None, *, span: bool = True) -> bool | None:
        """Whether the keyboard is still where ``start`` was taken: the same app or window in
        front, and the same window, control and selected range in it, each that could be read
        then. False when any of them differs or can't be read now. True only when the control
        and its range were both read and are the same; None when they weren't both read at the
        start, so the same words selected elsewhere in the window can't be told apart (what
        was read still matches: the caller decides, and says it wasn't verified)."""

        if start is None:
            return None
        if self.capture_target() != start.target:
            return False
        if not start.known:
            return None
        now = self.capture_destination(start.target)
        if IS_MACOS:
            same = _same_element
        else:

            def same(first: object, second: object) -> bool:
                return first is not None and first == second

        for before, after, equal in (
            (start.window, now.window, same),
            (start.field, now.field, same),
            (start.window_number, now.window_number, None),
            (start.span if span else None, now.span, None),
        ):
            if before is None:
                continue
            if after is None or not (equal(before, after) if equal else before == after):
                return False
        if self.capture_target() != start.target:
            return False  # moved while the field was read: what was read may be another app's
        return True if start.verifiable else None

    def capture_place(self, target: str | None) -> Destination:
        """capture_destination, with what place.compare needs to tell one place of a terminal
        from another."""

        found = self.capture_destination(target)
        if not target or not self._terminal(target):
            return found
        window_class = "" if IS_MACOS else (window_app_name(target) or "")
        return replace(
            found,
            terminal=True,
            single=window_class.casefold() in place.ONE_TERMINAL,
            inside=terminal_paste.inside(self._pid(target)),
        )

    def whereabouts(self, start: Destination | None) -> str:
        """Whether the keyboard is in the field a dictation started in: place.SAME, MOVED or
        UNKNOWN."""

        if start is None or not start.target:
            return place.UNKNOWN
        current = self.capture_target()
        if current != start.target:
            return place.MOVED if current else place.UNKNOWN
        now = self.capture_place(start.target)
        verdict = self.same_place(start, now)
        if verdict == place.UNKNOWN and self.same_place(start, start) == place.SAME:
            # It could be read when the dictation started: a busy app is asked once more.
            verdict = self.same_place(start, self.capture_place(start.target))
        if self.capture_target() != start.target:
            return place.MOVED  # moved while the field was read
        return verdict

    def same_place(self, start: Destination, now: Destination) -> str:
        """place.compare, with the platform's own way of telling two controls apart."""

        return place.compare(start, now, _same_element if IS_MACOS else None)

    def around_cursor(self, target: str | None) -> tuple[str, str] | None:
        """The text just before and just after the cursor (or the selection) in the field in
        front, in ``target``; None when it can't be read, in a terminal and in a password
        field."""

        try:
            if not target or self._terminal(target):
                return None
            if not IS_MACOS:
                from . import linux_context

                return linux_context.around_cursor(pid=self._pid(target))
            found = _mac_focused_text(target, empty=True)
        except Exception:  # noqa: BLE001 - not read: the text goes in as it is
            LOG.debug("The text around the cursor could not be read", exc_info=True)
            return None
        if found is None:
            return None
        _element, value, cursor, selected = found
        units = value.encode("utf-16-le")
        before = units[max(0, 2 * (cursor - AROUND_CURSOR)) : 2 * cursor]
        after = units[2 * (cursor + selected) : 2 * (cursor + selected + AROUND_CURSOR)]
        # A cut through an emoji leaves half of it at the far end, which is dropped.
        return before.decode("utf-16-le", "ignore"), after.decode("utf-16-le", "ignore")

    def go_back(self, start: Destination | None) -> str:
        """Bring the app a dictation started in to the front, and the keyboard to its field;
        then whereabouts(). Only place.SAME is a verified return: a tab that was changed, or a
        field that has gone, stays MOVED or UNKNOWN."""

        if start is None or not start.target or not apps.available():
            return place.UNKNOWN
        with contextlib.suppress(Exception):  # whereabouts says how far it got
            if IS_MACOS and start.window is not None:
                _mac_raise(start.window)
        if not apps.bring_forward(start.target, self.capture_target):
            return place.MOVED
        found = self.whereabouts(start)
        if found == place.SAME or start.field is None:
            return found
        try:
            if IS_MACOS:
                _mac_focus(start.field)
            else:
                from . import linux_context

                linux_context.focus_field(str(start.field), window=start.target)
        except Exception:  # noqa: BLE001 - as above
            LOG.debug("Could not put the keyboard back in the field", exc_info=True)
        for _ in range(5):
            time.sleep(0.05)
            found = self.whereabouts(start)
            if found == place.SAME:
                break
        return found

    def _terminal(self, target: str) -> bool:
        if IS_MACOS:
            return window_app_name(target) in TERMINAL_APPS
        if wayland.is_wayland():
            return _wayland_terminal(target)
        return active_window_paste_shortcut(target) != "ctrl+v"

    def _pid(self, target: str) -> int | None:
        """The process of the app or window ``target``."""

        if IS_MACOS:
            return int(target) if target.isdigit() else None
        if target.startswith("wayland:"):
            return wayland.target_pid(target)
        from . import linux_context

        return linux_context.window_pid(target)

    def _parts(self, text: str, target: str | None) -> list[str]:
        """The pastes that put ``text`` into the terminal ``target``: readable there, and with
        no line break it could take as Return."""

        breaks = bool(target and re.search(r"[\r\n]", text)) and (
            terminal_paste.holds_line_breaks(self._pid(str(target)))
        )
        parts = terminal_paste.plan(text, line_breaks=breaks, readable=self.readable_terminals)
        if not parts:
            raise InjectionError(ONLY_LINE_BREAKS)
        return parts

    def _send(
        self,
        text: str,
        parts: list[str],
        *,
        put: Callable[[str], None],
        still: Callable[[], bool],
        press: Callable[[], None],
    ) -> None:
        """Paste ``parts`` one after another. ``put`` places one on the clipboard, which holds
        ``text`` as this starts; ``press`` checks that it is still there and presses the paste
        keys; ``still`` says whether the keyboard is where the first one went.

        Each waits for the app to have taken the one before, as putting the user's clipboard
        back does. If the keyboard moves, or something is copied, nothing more is pasted:
        PartlyPasted, with all of ``text`` on the clipboard unless a newer copy is there.
        """

        for index, part in enumerate(parts):
            try:
                if index:
                    time.sleep(self.restore_delay_ms / 1000)
                if index or part != text:
                    put(part)
                if index and not still():
                    raise FocusChanged(FOCUS_CHANGED)
                press()
            except InjectionError as exc:
                if not index:
                    if part != text:
                        with contextlib.suppress(InjectionError):
                            put(text)  # all of it, where it is left for the user
                    raise
                if isinstance(exc, CopiedMeanwhile):
                    raise PartlyPasted(PARTLY_COPIED) from exc
                with contextlib.suppress(InjectionError):
                    put(text)
                raise PartlyPasted(PARTLY_PASTED) from exc
        if len(parts) > 1 and not self.restore_clipboard:

            def whole() -> None:  # what stays there is the dictation, not its last piece
                with contextlib.suppress(InjectionError):  # copied meanwhile: that stays
                    put(text)

            self._put_back(whole, sent=True)

    def _only_there(self, start: Destination | None) -> None:
        """The last look before the paste key with "Only paste where I started"."""

        if start is not None and (verdict := self.whereabouts(start)) != place.SAME:
            raise NotWhereStarted(verdict)

    def _went_there(self, start: Destination | None) -> None:
        """Right after the paste key with "Only paste where I started": InjectionError when
        another app or field has the keyboard already, as either may have had the key."""

        if start is None:
            return
        if _left_the_field() or self.capture_target() != start.target:
            raise InjectionError(PASTE_UNCERTAIN)

    def _still_there(self, destination: Destination | None) -> None:
        """Just before the paste key of an edit of a selection: FocusChanged (the result left on
        the clipboard) when the keyboard has moved from where the edit started."""

        if destination is not None and self.confirm_destination(destination) is False:
            raise FocusChanged(FIELD_CHANGED)

    def _landed(self, destination: Destination | None) -> None:
        """Right after the paste key of an edit: InjectionError when the keyboard is no longer
        in the window and field it started in (the paste may have gone there). The range is
        not compared: the paste itself moves it."""

        if destination is not None and self.confirm_destination(destination, span=False) is False:
            raise InjectionError(PASTE_UNCERTAIN)

    def inject(
        self,
        text: str,
        *,
        paste: bool = True,
        target_window_id: str | None = None,
        submit: bool = False,
        same_target: bool = False,
        destination: Destination | None = None,
        only_in: Destination | None = None,
        not_into: Callable[[str | None], bool] | None = None,
    ) -> bool:
        """Paste the text (or only copy it), then press Return if ``submit``.

        True when Return was pressed. It is not when focus left the window dictated into:
        Return there would send whatever draft that other window holds. A dictation follows
        the focus to whichever app is in front; with ``same_target`` (a command, which
        replaces a selection) a different app in front raises FocusChanged instead, with the
        text left on the clipboard. With ``destination`` (from capture_destination, where an
        edit of a selection started), the window, field and range are checked again just
        before the paste key, after the clipboard has been prepared. With ``only_in`` (from
        capture_place, where a dictation started), it is pasted only while the keyboard is in
        that field: otherwise NotWhereStarted, and the clipboard is as it was. ``not_into`` is
        asked about the window (on macOS, the app) in front right before the paste key: True, and
        it is NewerBeganThere.

        In a terminal the text can go in as several pastes, and a line break is a space unless
        the program there is known to hold one (terminal_paste).
        """

        if not text:
            return False
        with _looking():
            return self._inject(
                text,
                paste=paste,
                target_window_id=target_window_id,
                submit=submit,
                same_target=same_target,
                destination=destination,
                only_in=only_in,
                not_into=not_into,
            )

    def _inject(
        self,
        text: str,
        *,
        paste: bool,
        target_window_id: str | None,
        submit: bool,
        same_target: bool,
        destination: Destination | None,
        only_in: Destination | None,
        not_into: Callable[[str | None], bool] | None,
    ) -> bool:
        if paste and IS_MACOS:
            self._mac_allowed(text)
        if paste:
            self._only_there(only_in)  # already elsewhere: the clipboard isn't touched
        self.settle()
        if IS_MACOS:
            return self._inject_macos(
                text,
                paste=paste,
                target_app_id=target_window_id,
                submit=submit,
                same_target=same_target,
                destination=destination,
                only_in=only_in,
                not_into=not_into,
            )
        if paste:
            self.wait_for_keys()  # before the clipboard is taken, which can be a long sentence
        if wayland.is_wayland():
            return self._inject_wayland(
                text,
                paste=paste,
                target=target_window_id,
                submit=submit,
                same_target=same_target,
                destination=destination,
                only_in=only_in,
                not_into=not_into,
            )
        if not shutil.which("xclip"):
            raise InjectionError("xclip is required for clipboard injection")
        previous = _x11_clipboard() if self.restore_clipboard and paste else None
        if previous == wayland.UNREADABLE:
            raise InjectionError(CLIPBOARD_UNREADABLE)
        clipboard_changed = False
        pressed = sent = False
        placed: dict | None = None
        keep = False  # the result stays on the clipboard (not pasted, or pasted elsewhere)
        marked = self.marks_passing and self.restore_clipboard and paste
        passing: linux_clipboard.Passing | None = None

        def write(part: str) -> None:
            nonlocal passing
            passing = linux_clipboard.pass_through(part) if marked else None
            if passing is None:
                result = _run([*_X11_CLIPBOARD, "-in"], input_text=part)
                if result.returncode != 0:
                    message = (result.stderr or "").strip() or "Could not update the clipboard"
                    raise InjectionError(message)

        try:
            write(text)
            clipboard_changed = True

            def check(part: str) -> None:
                # What xclip offers, with the text placed: anything else (another app's copy
                # landing as it wrote) would be what Ctrl+V pastes.
                nonlocal placed, clipboard_changed
                now = _x11_state()
                ours = now is not None and now["text"] == _lines(part)
                placed = now if ours else None  # never taken for Talkies' own: that copy stays
                if not ours:
                    clipboard_changed = False
                    raise CopiedMeanwhile

            def put(part: str) -> None:
                nonlocal clipboard_changed
                if placed is None or _x11_state() != placed:
                    clipboard_changed = False
                    raise CopiedMeanwhile
                write(part)
                check(part)

            if paste:
                check(text)
            if paste:
                if not shutil.which("xdotool"):
                    raise InjectionError(
                        "xdotool is required for pasting into the active X11 window"
                    )
                target = target_window_id if target_window_id is not None else active_window_id()
                if not target:
                    raise InjectionError("Could not identify the target window")
                current = active_window_id()
                if current != target and same_target:
                    clipboard_changed = False  # the text stays there for the user to paste
                    raise FocusChanged(FOCUS_CHANGED)
                moved = current != target
                if moved:
                    LOG.warning(
                        "Focus changed during transcription; pasting into the new active "
                        "window instead"
                    )
                    target = current
                    if not target:
                        raise InjectionError("Could not identify the target window")
                self.pasted_into = target
                into = self.capture_place(target) if submit and not moved else None
                if same_target:
                    # The last look before the key: the window, then the field and range.
                    try:
                        if active_window_id() != target:
                            raise FocusChanged(FOCUS_CHANGED)
                        self._still_there(destination)
                    except FocusChanged:
                        clipboard_changed = False
                        raise

                arrived = None
                if submit and not moved:
                    taken = (lambda seconds: passing.taken(seconds)) if passing else None
                    arrived = self._arrival(target, text, into, taken)

                def press() -> None:
                    nonlocal clipboard_changed, sent, keep
                    self.wait_for_keys()  # pressed again meanwhile
                    self._only_there(only_in)
                    if not_into and not sent:
                        self._none_newer(not_into, target)
                    if _x11_state() != placed:  # copied meanwhile: Ctrl+V would paste that
                        clipboard_changed = False
                        raise CopiedMeanwhile
                    # Reading the field and the clipboard took a moment: the window once more,
                    # with nothing between this and the key.
                    if active_window_id() != target:
                        if only_in is not None:
                            raise NotWhereStarted(place.MOVED)
                        # Aimed again only while nothing is pasted: never the text twice.
                        raise FocusChanged(FOCUS_CHANGED) if sent else _Aside
                    if only_in is not None and _left_the_field():  # for another of this window's
                        raise NotWhereStarted(place.MOVED)
                    sent = True
                    if passing is not None:
                        passing.forget()  # those were the checks: from here on it is the app
                    result = _run(["xdotool", "key", "--clearmodifiers", shortcut])
                    if result.returncode != 0:
                        message = result.stderr.strip() or "Could not paste into the active window"
                        raise InjectionError(message)
                    if (only_in is not None and _left_the_field()) or active_window_id() != target:
                        keep = True  # either place may have had the key: said, not guessed
                        raise InjectionError(PASTE_UNCERTAIN)

                for _ in range(AIMS):
                    shortcut = active_window_paste_shortcut(target)
                    if placed is not None and placed["text"] != _lines(text):
                        put(text)  # a first piece, for the terminal that was in front before
                    try:
                        self._send(
                            text,
                            [text] if shortcut == "ctrl+v" else self._parts(text, target),
                            put=put,
                            still=lambda at=target: active_window_id() == at,
                            press=press,
                        )
                        break
                    except PartlyPasted:
                        keep = True
                        raise
                    except _Aside:
                        if same_target:
                            clipboard_changed = False  # the text stays there to paste
                            raise FocusChanged(FOCUS_CHANGED) from None
                        moved = True
                        target = self.pasted_into = active_window_id() or target
                else:
                    keep = True
                    raise InjectionError(FOCUS_CHANGED)
                if same_target:
                    try:
                        self._landed(destination)
                    except InjectionError:
                        keep = True
                        raise
                if submit and moved:
                    LOG.warning("Not pressing Return: the text went to another window")
                elif submit:
                    pressed = self.press_return(
                        target, field=only_in or into, strict=only_in is not None, arrived=arrived
                    )
        finally:

            def leave() -> bool:
                # The text stays for the user to paste: from now on a copy like any other.
                there = passing is not None and placed is not None and _x11_state() == placed
                return there and not _run([*_X11_CLIPBOARD, "-in"], input_text=text).returncode

            if self.restore_clipboard and clipboard_changed and paste and not keep:

                def restore() -> None:
                    # Only over the text placed here, read again just before: a copy made
                    # meanwhile stays.
                    if placed is None or not _x11_restore(previous, placed):
                        LOG.info(COPY_KEPT)

                asks = passing.unasked if passing is not None else None
                self._put_back(restore, sent=sent, unasked=asks, leave=leave)
            elif marked:
                leave()
        return pressed

    def press_return(
        self,
        target: str | None = None,
        *,
        field: Destination | None = None,
        strict: bool = False,
        arrived: Callable[[], bool | None] | None = None,
    ) -> bool:
        """Press Return in the focused app, once a paste has landed: seen in the field
        (``arrived``, from _arrival), or where that can't be read, given time to.

        With a ``target`` (from capture_target), only if that window (on macOS, that app) is
        still the one in front, and with ``field`` (from capture_place, as it was pasted) only
        if the keyboard hasn't gone to another field of it: otherwise False, and nothing is
        pressed. ``strict`` wants the field seen to be the same, not only not seen to differ.
        """

        if arrived is None:
            time.sleep(SUBMIT_DELAY_SECONDS)
        elif arrived() is False:
            LOG.warning("Not pressing Return: the text was not seen in the field")
            return False
        if not IS_MACOS:
            self.wait_for_keys()
        verdict = self.whereabouts(field) if field is not None else place.SAME
        if verdict == place.MOVED or (strict and verdict != place.SAME):
            LOG.warning("Not pressing Return: the field is %s", verdict)
            return False
        if target is not None and self.capture_target() != target:
            LOG.warning("Not pressing Return: focus moved to another window")
            return False
        if IS_MACOS:
            from . import macos

            if not macos.permissions()["accessibility"]:
                raise AccessibilityRequired("Pressing Return needs Accessibility permission")
            _press_mac_key(_RETURN_KEYCODE)
            return True
        if wayland.is_wayland():
            _wayland_press("return")
            return True
        if not shutil.which("xdotool"):
            raise InjectionError("xdotool is required to press Return")
        result = _run(["xdotool", "key", "--clearmodifiers", "Return"])
        if result.returncode != 0:
            raise InjectionError(result.stderr.strip() or "Could not press Return")
        return True

    def focused_field(self, target: str | None) -> object | None:
        """The control the keyboard is in, in the app ``target`` (macOS: an Accessibility
        element, for replace_typed to know it again); None where that can't be told."""

        if not IS_MACOS or not target:
            return None
        try:
            return _mac_focused_element(target)
        except Exception:  # noqa: BLE001 - only narrows a later check
            return None

    def _check_mac(self, old: str, target: str, field: object | None) -> tuple[object, int] | None:
        """macOS: (the element, the cursor) when ``old`` is just before a plain cursor in the
        focused control, None when it shows no text through Accessibility; EditRefused when
        it is elsewhere or something is selected."""

        if field is not None and not _same_element(field, _mac_focused_element(target)):
            raise EditRefused("The cursor is in another field")
        found = _mac_focused_text(target)
        if found is None:
            return None
        element, value, cursor, selected = found
        if selected:
            raise EditRefused("Text is selected")
        if not value.encode("utf-16-le")[: 2 * cursor].endswith(old.encode("utf-16-le")):
            raise EditRefused("The text has changed", paste=True)
        return element, cursor

    def typed_in_place(
        self, old: str, *, target: str | None, field: object | None = None
    ) -> bool | None:
        """Check, without touching the app, that ``old`` is still just before a plain cursor
        in the app in front: True on macOS where the control shows its text, None where that
        can't be told without keys; EditRefused (as replace_typed) when it isn't."""

        if not old:
            raise EditRefused("Nothing to edit")
        if not target or self.capture_target() != target:
            raise EditRefused("Another app is in front")
        if not IS_MACOS:
            return None
        return True if self._check_mac(old, target, field) is not None else None

    def replace_typed(
        self, old: str, new: str, *, target: str | None, field: object | None = None
    ) -> str:
        """Put ``new`` in place of ``old``, the text Talkies pasted, which must be just before
        a plain cursor in the app in front (``target``, from capture_target; on macOS also in
        ``field``, from focused_field at the paste): selected, then the new text pasted over
        it, or deleted when ``new`` is empty.

        Checked first: on macOS through Accessibility, the field's text before the cursor; where
        that shows no text (some apps, and Linux), by first making sure nothing is selected,
        then selecting back over it with Shift+Left and reading what was selected, put back
        as it was with Right if it differs. Returns how it was checked ("accessibility" or
        "keys"). EditRefused, with the reason, when it can't be found there, and in an app on
        Wayland, which those keys don't reach; nothing in the app has changed then (beyond a
        selection made and undone).
        """

        if not old:
            raise EditRefused("Nothing to edit")
        if not IS_MACOS:
            self.wait_for_keys()
        current = self.capture_target()
        if not target or current != target:
            raise EditRefused("Another app is in front")
        if IS_MACOS:
            from . import macos

            if not macos.permissions()["accessibility"]:
                raise AccessibilityRequired("Editing needs Accessibility permission")
            if macos.frontmost_app()[1] in TERMINAL_APPS:
                raise EditRefused("Not in a terminal", paste=True)
            checked = self._check_mac(old, target, field)
            if checked is not None:
                element, cursor = checked
                start, length = cursor - _utf16_length(old), _utf16_length(old)
                if not _mac_select(element, start, length):
                    raise EditRefused("Couldn’t select the text")
                # The same control, with exactly that text selected, or nothing happens.
                again = _mac_focused_text(target)
                if (
                    again is None
                    or not _same_element(again[0], element)
                    or again[2:] != (start, length)
                    or _mac_selected_text(element) not in (old, None)
                ):
                    _mac_select(element, cursor, 0)
                    raise EditRefused("Couldn’t select the text")
                # Pasted (or deleted) only while that control still has that range selected.
                where = Destination(target, field=element, span=(start, length))
                self._replace_selection(new, target, where)
                return "accessibility"
        elif self._terminal(target):
            raise EditRefused("Not in a terminal", paste=True)
        elif target.startswith("wayland:"):
            # xdotool's keys don't reach a Wayland app: nothing would be selected, and the
            # command would be taken for a dictation. X apps, through Xwayland, hear them.
            raise EditRefused("Not on Wayland yet")
        # No text to read: select back over it with the keyboard, then read the selection.
        if "\n" in old:
            raise EditRefused("Can’t check text on several lines here")
        start = self.capture_destination(target)
        if self._copy_at(start) is not None:
            # Shift+Left would only shrink a selection already there: never start from one.
            raise EditRefused("Text is selected")
        self._shift_left(_keystrokes(old))
        # Still the field it started in (the range moved: Shift+Left made it), then the words.
        where = self.capture_destination(target)
        if start.known and self.confirm_destination(start, span=False) is False:
            raise FocusChanged(FIELD_CHANGED)
        if not _same_text(self._copy_at(where), old):
            self._collapse_right()
            raise EditRefused("The text has changed", paste=True)
        self._replace_selection(new, target, where if where.known else None)
        return "keys"

    def _copy_at(self, where: Destination) -> str | None:
        """copy_selection, bracketed by ``where`` when anything of it could be read."""

        return self.copy_selection(where) if where.known else self.copy_selection()

    def _replace_selection(self, new: str, target: str, where: Destination | None = None) -> None:
        if new:
            extra = {"destination": where} if where is not None else {}
            self.inject(new, target_window_id=target, same_target=True, **extra)
            return
        # Delete goes to whatever is in front: still the app checked, or nothing is pressed.
        if self.capture_target() != target:
            raise FocusChanged("Another app came to the front, so nothing was deleted")
        self._still_there(where)  # and the field and range selected, if they are known
        if IS_MACOS:
            _press_mac_key(_DELETE_KEYCODE)
            return
        result = _run(["xdotool", "key", "--clearmodifiers", "BackSpace"])
        if result.returncode != 0:
            raise InjectionError(result.stderr.strip() or "Could not delete the text")

    def _shift_left(self, times: int) -> None:
        if IS_MACOS:
            _press_mac_arrow(_LEFT_KEYCODE, shift=True, times=times)
            return
        if not shutil.which("xdotool"):
            raise EditRefused("xdotool is required to select the text")
        result = _run(
            [
                "xdotool",
                "key",
                "--clearmodifiers",
                "--delay",
                "2",
                "--repeat",
                str(times),
                "shift+Left",
            ]
        )
        if result.returncode != 0:
            raise EditRefused(result.stderr.strip() or "Couldn’t select the text")

    def _collapse_right(self) -> None:
        """Right with a selection ends it where it ends: the cursor is back where it was."""

        if IS_MACOS:
            _press_mac_arrow(_RIGHT_KEYCODE)
        else:
            _run(["xdotool", "key", "--clearmodifiers", "Right"])

    def copy_selection(self, destination: Destination | None = None) -> str | None:
        """The text selected in the focused app, or None; the clipboard is left as it was.

        Sends the copy shortcut and watches the clipboard: on macOS its change count moves
        only if something was copied; on Linux a marker put there first is replaced. With
        ``destination`` (where an edit started), the keyboard is checked to be there right
        before the copy key and again right after the copy: FocusChanged when it isn't (what
        was copied may be another field's, and is not returned).
        """

        def unmoved() -> None:
            if destination is not None and self.confirm_destination(destination) is False:
                raise FocusChanged(FIELD_CHANGED)

        self.settle()
        if IS_MACOS:
            with macos_pasteboard.own():  # the app's copy, but asked for by Talkies
                return self._copy_selection_macos(unmoved)
        if wayland.is_wayland():
            return self._copy_selection_wayland(unmoved)
        return self._copy_selection_x11(unmoved)

    def _copy_selection_x11(self, unmoved: Callable[[], None]) -> str | None:
        if not shutil.which("xclip") or not shutil.which("xdotool"):
            return None
        target = active_window_id()
        shortcut = "ctrl+shift+c" if active_window_paste_shortcut(target) != "ctrl+v" else "ctrl+c"
        # Text or not (a copied image): what is there is put back afterwards.
        previous = _x11_clipboard()
        if previous == wayland.UNREADABLE:
            return None  # it couldn't be put back: not touched
        marker = f"talkies-selection-{time.monotonic_ns()}"
        if _run(["xclip", "-selection", "clipboard", "-in"], input_text=marker).returncode != 0:
            return None
        # What is put back is only ever put back over this, or over the text the copy left.
        expect = _x11_state()
        try:
            unmoved()  # the last look before the key
            _run(["xdotool", "key", "--clearmodifiers", shortcut])
            for _ in range(15):
                time.sleep(0.02)
                now = _x11_reading()
                if now is None or now == expect:
                    continue
                # Changed: the copy, if it settles. Only text can be told from a later copy;
                # an image (or a screenshot taken meanwhile) is left as it is.
                expect = now if now["text"] is not None else None
                unmoved()  # right after the copy, before anything is used
                time.sleep(SETTLE_SECONDS)
                if _x11_reading() != now:
                    expect = None  # changed again (a clipboard manager): not ours
                    return None
                return now["text"] or None
            return None
        finally:
            if expect is not None:
                _x11_restore(previous, expect)

    def _copy_selection_macos(self, unmoved: Callable[[], None]) -> str | None:
        from AppKit import NSPasteboardTypeString

        from . import macos

        if not macos.permissions()["accessibility"]:
            raise AccessibilityRequired("Reading the selection needs Accessibility permission")
        board = _general_pasteboard()
        # Every type, not only text: a copied screenshot must survive reading the selection.
        before, previous = _mac_snapshot(board)
        unmoved()  # the last look before the key
        _post_mac_copy()
        for _ in range(15):
            time.sleep(0.02)
            count = board.changeCount()
            if count == before:
                continue
            # The app's copy changes it once. More (a clipboard manager writing too) means
            # what is there is not known to be the selection: not used, and not replaced.
            if count != before + 1:
                return None
            text = board.stringForType_(NSPasteboardTypeString)
            time.sleep(SETTLE_SECONDS)
            if board.changeCount() != count:
                return None
            if text is None:
                # Not text (an image), which can't be told from a screenshot copied meanwhile:
                # left as it is, as on Linux.
                return None
            try:
                unmoved()  # right after the copy, before anything is used
            finally:
                if board.changeCount() == count:  # still the copy: a newer one stays
                    _mac_restore_pasteboard(board, previous)
            return str(text) or None
        return None  # nothing selected: the clipboard never changed

    def undo(self, into: str | None = None) -> None:
        """Send the platform undo keystroke to the focused app (Command+Z or Ctrl+Z). On Linux,
        where keys are waited for first, only while ``into`` is in front, when it is known."""

        if IS_MACOS:
            from . import macos

            if not macos.permissions()["accessibility"]:
                raise AccessibilityRequired("Undo needs Accessibility permission")
            if not macos.send_undo():
                raise UndoByHand("⌘Z")
            return
        self.wait_for_keys()  # the talk key, held for the next dictation
        if wayland.is_wayland():
            _shortcut_let_go()
            target = wayland.active_target()
            if into and target != into:
                raise FocusChanged(NOT_IN_FRONT)
            if _wayland_terminal(target):
                raise InjectionError("Undo is not available in a terminal")
            if target is None and wayland.unnamed_terminal_runs():
                # In one of those it would suspend the program that got the words.
                raise UndoByHand(
                    "Ctrl+Z",
                    "Nothing was undone: this may be a terminal, where Ctrl+Z suspends the "
                    "program. In any other app, press Ctrl+Z yourself.",
                )
            _wayland_press("ctrl+z")
            return
        if not shutil.which("xdotool"):
            raise InjectionError("xdotool is required to undo in the active X11 window")
        target = active_window_id()
        if not target:
            raise InjectionError("Could not identify the active window")
        if into and target != into:
            raise FocusChanged(NOT_IN_FRONT)
        if active_window_paste_shortcut(target) != "ctrl+v":
            # Ctrl+Z in a terminal suspends the running program instead of undoing.
            raise InjectionError("Undo is not available in a terminal")
        result = _run(["xdotool", "key", "--clearmodifiers", "ctrl+z"])
        if result.returncode != 0:
            raise InjectionError(result.stderr.strip() or "Could not undo in the active window")

    def _inject_wayland(
        self,
        text: str,
        *,
        paste: bool,
        target: str | None,
        submit: bool = False,
        same_target: bool = False,
        destination: Destination | None = None,
        only_in: Destination | None = None,
        not_into: Callable[[str | None], bool] | None = None,
    ) -> bool:
        """Wayland: the clipboard and the keys go through the desktop portal (wayland.py).

        The app in front is known when AT-SPI names it (or it is an Xwayland window); when
        it is not, the text goes to whatever has the focus, as it would by hand.
        """

        previous = _wayland_saved() if self.restore_clipboard and paste else None
        if previous == wayland.UNREADABLE:
            raise InjectionError(CLIPBOARD_UNREADABLE)
        temporary = self.restore_clipboard and paste
        try:
            wayland.clipboard_set(text, temporary=temporary)
        except wayland.HelperError as exc:
            raise InjectionError(f"Could not put the text on the clipboard: {exc}") from exc
        if not paste:
            return False
        pressed = sent = False
        placed = text
        restore = self.restore_clipboard
        try:
            current = wayland.active_target()
            # An app that was known and can't be named now counts as another app: a command
            # or a Return must not land somewhere unverified.
            moved = target is not None and current != target
            if same_target and moved:
                restore = False  # the text stays there for the user to paste
                raise FocusChanged(FOCUS_CHANGED)
            if moved:
                LOG.warning(
                    "Focus changed during transcription; pasting into the new active window instead"
                )
            terminal = _wayland_terminal(current)
            # No app named: it may be a terminal that can't be. Browsers and Electron's apps,
            # which aren't named either, paste with its keys too.
            shifted = current is None and wayland.unnamed_terminal_runs()
            self.wait_for_keys()  # pressed again meanwhile
            into = self.capture_place(current) if submit and not moved else None
            if same_target:
                try:  # the last look before the key
                    if target is not None and wayland.active_target() != target:
                        raise FocusChanged(FOCUS_CHANGED)
                    self._still_there(destination)
                except FocusChanged:
                    restore = False
                    raise

            def put(part: str) -> None:
                nonlocal placed
                if not _holds_only(_wayland_saved(), placed) or wayland.last_owned() is False:
                    raise CopiedMeanwhile
                try:
                    wayland.clipboard_set(part, temporary=temporary)
                except wayland.HelperError as exc:
                    raise InjectionError(f"Could not update the clipboard: {exc}") from exc
                placed = part

            arrived = None
            if submit and not moved:  # Return only once an app has asked for the text
                arrived = self._arrival(
                    current, text, into, lambda seconds: not wayland.unasked(seconds)
                )

            def press() -> None:
                nonlocal sent
                self._only_there(only_in)
                if not_into and not sent:
                    self._none_newer(not_into, current)
                    # That can take seconds: the clipboard and the app once more.
                    now = _wayland_saved(every=False)
                    if wayland.last_owned() is False and not _holds_only(now, placed):
                        raise CopiedMeanwhile  # a clipboard manager's copy of the words is fine
                    if wayland.active_target() != current:
                        raise _Aside
                if only_in is not None and _left_the_field():
                    raise NotWhereStarted(place.MOVED)
                sent = True
                _wayland_press("ctrl+shift+v" if terminal or shifted else "ctrl+v")
                self._went_there(only_in)

            try:
                for _ in range(AIMS):
                    parts = self._parts(text, current) if terminal else [text]
                    try:
                        self._send(
                            text,
                            parts,
                            put=put,
                            still=lambda at=current: wayland.active_target() == at,
                            press=press,
                        )
                        break
                    except _Aside:
                        if parts[0] != text:
                            put(text)  # all of it, for an app that takes it in one
                        moved = True
                        current = wayland.active_target()
                        terminal = _wayland_terminal(current)
                        shifted = current is None and wayland.unnamed_terminal_runs()
                else:
                    raise InjectionError(FOCUS_CHANGED)
            except NotWhereStarted:
                raise  # the caller keeps the words: the user's clipboard goes back
            except InjectionError:
                restore = False  # not (all) pasted: the text stays on the clipboard
                raise
            if same_target:
                try:
                    self._landed(destination)
                except InjectionError:
                    restore = False
                    raise
            if submit and moved:
                LOG.warning("Not pressing Return: the text went to another window")
            elif submit:
                pressed = self.press_return(
                    current, field=only_in or into, strict=only_in is not None, arrived=arrived
                )
        finally:

            def leave() -> bool:
                """The text stays for the user to paste: from now on a copy like any other."""

                if not _holds_only(_wayland_saved(), placed) or wayland.last_owned() is False:
                    return False
                with contextlib.suppress(wayland.HelperError):
                    wayland.clipboard_set(text)
                return True

            if restore:

                def put_back() -> None:
                    # Only over the text placed here: a copy made meanwhile stays (every type
                    # read: the same words with formatting are another copy; and the portal says
                    # whether another app owns it now).
                    now = _wayland_saved()
                    if _holds_only(now, placed) and wayland.last_owned() is not False:
                        wayland.clipboard_restore(previous, expect=now)
                    else:
                        LOG.info(COPY_KEPT)

                self._put_back(put_back, sent=sent, unasked=wayland.unasked, leave=leave)
            elif temporary:
                leave()
        return pressed

    def _copy_selection_wayland(self, unmoved: Callable[[], None]) -> str | None:
        target = wayland.active_target()
        shortcut = "ctrl+shift+c" if _wayland_terminal(target) else "ctrl+c"
        if target is None and wayland.unnamed_terminal_runs():
            # Copies in browsers, editors and GTK's and Qt's apps too, and doesn't interrupt the
            # program when it is one of those terminals after all.
            shortcut = "ctrl+insert"
        previous = _wayland_saved()
        if previous == wayland.UNREADABLE:
            return None  # it couldn't be put back: not touched
        marker = f"talkies-selection-{time.monotonic_ns()}"
        try:
            wayland.clipboard_set(marker, probe=True)
        except wayland.HelperError:
            return None
        # What is put back is only ever put back over the marker, or over the text the copy
        # left: every type read, as the restore of a paste does.
        expect: Saved = ("text", marker)
        try:
            unmoved()  # the last look before the key
            try:
                _wayland_press(shortcut)
            except InjectionError:
                return None
            for _ in range(15):
                time.sleep(0.02)
                now = _wayland_saved()
                if now is None or now == wayland.UNREADABLE or now == expect:
                    continue
                held = _saved_text(now)
                expect = now if held is not None else None  # not text: left as it is
                unmoved()  # right after the copy, before anything is used
                time.sleep(SETTLE_SECONDS)
                if _wayland_saved() != now:
                    expect = None  # changed again (a clipboard manager): not ours
                    return None
                return held or None
            return None
        finally:
            if expect is not None and _wayland_saved() == expect:
                wayland.clipboard_restore(previous, expect=expect)
                if previous is None:
                    with contextlib.suppress(wayland.HelperError):
                        wayland.clipboard_set("")

    def _mac_allowed(self, text: str) -> None:
        """Raise when macOS would drop Command+V, before the field is asked for: without the
        permission that can't be read either, and it isn't the user who moved."""

        from . import macos

        if not macos.permissions()["accessibility"]:
            raise AccessibilityRequired(
                "Pasting needs Accessibility permission for "
                f"{macos._permission_subject()}. The text is on the clipboard."
                if macos.write_clipboard(text)
                else "Pasting needs Accessibility permission"
            )
        if _mac_screen_away():
            raise InjectionError("The screen is locked")

    def _inject_macos(
        self,
        text: str,
        *,
        paste: bool,
        target_app_id: str | None,
        submit: bool = False,
        same_target: bool = False,
        destination: Destination | None = None,
        only_in: Destination | None = None,
        not_into: Callable[[str | None], bool] | None = None,
    ) -> bool:
        from . import macos

        board = _general_pasteboard() if paste else None
        previous: list[dict[str, object]] = []
        before = board.changeCount() if board is not None else None
        if self.restore_clipboard and paste:
            # Every item with every type (plain text, HTML, RTF, an image, a file): pbpaste
            # would see only the text, and the next paste would lose the formatting.
            before, previous = _mac_snapshot(board)
        # Only passing through when the user's clipboard goes back after it.
        temporary = self.restore_clipboard and paste
        if not macos.write_clipboard(text, temporary=temporary):
            raise InjectionError("Could not update the clipboard")
        if not paste:
            return False
        # The pasteboard counts each change: pbcopy changes it once; more means something
        # else was copied as it wrote, and Command+V could paste that instead.
        placed = board.changeCount() if board is not None else None
        if placed is not None and placed != before + 1:
            raise CopiedMeanwhile

        def leave() -> None:
            """The text stays for the user to paste: from now on a copy like any other."""

            if temporary and placed is not None and board.changeCount() == placed:
                macos.write_clipboard(text)

        current, name = macos.frontmost_app()
        if same_target and target_app_id and current != target_app_id:
            leave()
            raise FocusChanged(FOCUS_CHANGED)
        keep = False  # the result stays on the clipboard (not pasted, or pasted elsewhere)
        sent = False
        try:
            moved = bool(target_app_id) and current != target_app_id
            if moved:
                LOG.warning(
                    "Focus changed during transcription; pasting into the new active app instead"
                )
            self.pasted_into = current
            into = self.capture_place(current) if submit and not moved else None
            if placed is not None and board.changeCount() != placed:
                raise CopiedMeanwhile  # Command+V would paste that copy
            if same_target:
                # The last look before Command+V, after the clipboard's: the app, then the
                # window, field and range.
                try:
                    if target_app_id and macos.frontmost_app()[0] != target_app_id:
                        raise FocusChanged(FOCUS_CHANGED)
                    self._still_there(destination)
                except FocusChanged:
                    keep = True
                    raise
                if placed is not None and board.changeCount() != placed:
                    keep = True  # copied during the field check: that copy stays
                    raise CopiedMeanwhile

            def put(part: str) -> None:
                nonlocal placed
                if board.changeCount() != placed:
                    raise CopiedMeanwhile
                if not macos.write_clipboard(part, temporary=temporary):
                    raise InjectionError("Could not update the clipboard")
                before, placed = placed, board.changeCount()
                if placed != before + 1:
                    placed = None  # another copy landed as it wrote: that one stays
                    raise CopiedMeanwhile

            arrived = self._arrival(current, text, into) if submit and not moved else None

            def press() -> None:
                nonlocal sent, keep
                self._only_there(only_in)
                if not_into and not sent and not_into(current):
                    raise NewerBeganThere
                if placed is not None and board.changeCount() != placed:
                    raise CopiedMeanwhile
                # ``not_into`` waits for a recording just starting, up to seconds: the app once
                # more, with nothing between this and the key.
                if not_into and not sent and macos.frontmost_app()[0] != current:
                    raise _Aside
                sent = True
                macos.send_paste()
                try:
                    self._went_there(only_in)
                except InjectionError:
                    keep = True  # either app may have had the key: said, not guessed
                    raise

            for _ in range(AIMS):
                parts = self._parts(text, current) if name in TERMINAL_APPS else [text]
                try:
                    self._send(
                        text,
                        parts,
                        put=put,
                        still=lambda at=current: macos.frontmost_app()[0] == at,
                        press=press,
                    )
                    break
                except PartlyPasted:
                    keep = True
                    raise
                except _Aside:
                    if parts[0] != text:
                        put(text)  # all of it, for an app that takes it in one
                    moved = True
                    current, name = macos.frontmost_app()
                    self.pasted_into = current
            else:
                keep = True
                raise InjectionError(FOCUS_CHANGED)
            if same_target:
                try:
                    self._landed(destination)
                except InjectionError:
                    keep = True
                    raise
            if submit and moved:
                LOG.warning("Not pressing Return: the text went to another app")
                return False
            # macOS posts Return to whatever is in front, so the app must still be the one
            # pasted into, and the keyboard not seen in another window or field of it.
            if not submit:
                return False
            return self.press_return(
                current, field=only_in or into, strict=only_in is not None, arrived=arrived
            )
        finally:
            if keep:
                leave()
            # An empty clipboard is left holding the dictated text rather than wiped.
            elif previous:

                def restore() -> None:
                    if board.changeCount() == placed:
                        _mac_restore_pasteboard(board, previous)
                    else:
                        LOG.info(COPY_KEPT)

                self._put_back(restore, sent=sent)
