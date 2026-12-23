from __future__ import annotations

import contextlib
import logging
import re
import shutil
import subprocess
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from . import wayland
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)


# After the clipboard changes as a selection is copied: a second change soon after (a clipboard
# manager) means what is there may not be the selection.
SETTLE_SECONDS = 0.04
# Long enough for the app to take the paste before Return arrives (chat boxes would otherwise
# send what was there before).
SUBMIT_DELAY_SECONDS = 0.15
_RETURN_KEYCODE = 36  # kVK_Return
_DELETE_KEYCODE = 51  # kVK_Delete (backspace)
_LEFT_KEYCODE = 123  # kVK_LeftArrow
_RIGHT_KEYCODE = 124  # kVK_RightArrow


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
    """Which key is Z isn't known, so nothing was pressed: the user can still undo."""

    def __init__(self, shortcut: str) -> None:
        self.shortcut = shortcut
        super().__init__(
            "Nothing was undone: Talkies couldn’t tell which key is Z in this keyboard layout. "
            f"Press {shortcut} yourself."
        )


class AccessibilityRequired(InjectionError):
    """Pasting is blocked until Talkies is allowed to control the computer (macOS)."""


class FocusChanged(InjectionError):
    """Another app came to the front, so the text was left on the clipboard, not pasted."""


FOCUS_CHANGED = (
    "Another app came to the front, so the result was not pasted there. "
    "It is on the clipboard and in History"
)
FIELD_CHANGED = (
    "The selection moved to another window, field or place, so the result was not pasted "
    "there. It is on the clipboard and in History"
)


# Mac terminals: their text is the session, not an editable field; keys there go to the shell.
TERMINAL_APPS = {"Terminal", "iTerm2", "Ghostty", "Alacritty", "kitty", "WezTerm", "Warp", "Hyper"}

TERMINAL_WINDOW_CLASSES = {
    "alacritty",
    "gnome-terminal",
    "gnome-terminal-server",
    "kitty",
    "konsole",
    "org.gnome.console",
    "terminator",
    "tilix",
    "xterm",
}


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
    title: str = ""  # the window's, for the log only: a title can change as one types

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
    return Destination(
        target=str(pid),
        window=window,
        window_number=front_window(str(pid)),
        field=focused,
        span=selected_range(focused) if focused is not None else None,
        title=str(title or ""),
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
    )


def _mac_selected_text(element: object) -> str | None:
    import ApplicationServices as AX

    from .context import _get

    value = _get(element, AX.kAXSelectedTextAttribute)
    return value if isinstance(value, str) else None


def _mac_focused_text(pid: str) -> tuple[object, str, int, int] | None:
    """The focused text control of the app: (element, its text, cursor, selection length), in
    UTF-16 units; None when it shows no text through Accessibility."""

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
    if not isinstance(value, str) or not value or span is None:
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
    from AppKit import NSPasteboardItem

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
                f"{exc}. The text is on the clipboard: paste it with Ctrl+V. Restart Talkies "
                "to be asked again."
            ) from exc
        raise InjectionError(f"Could not press {combo}: {exc}") from exc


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
    # The daemon's, on Linux: returns once a modifier held as the talk key is up, as a simulated
    # key would be pressed together with it. The Mac's simulated keys carry their own modifiers.
    wait_for_keys: Callable[[], None] = lambda: None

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
    ) -> bool:
        """Paste the text (or only copy it), then press Return if ``submit``.

        True when Return was pressed. It is not when focus left the window dictated into:
        Return there would send whatever draft that other window holds. A dictation follows
        the focus to whichever app is in front; with ``same_target`` (a command, which
        replaces a selection) a different app in front raises FocusChanged instead, with the
        text left on the clipboard. With ``destination`` (from capture_destination, where an
        edit of a selection started), the window, field and range are checked again just
        before the paste key, after the clipboard has been prepared.
        """

        if not text:
            return False
        if IS_MACOS:
            return self._inject_macos(
                text,
                paste=paste,
                target_app_id=target_window_id,
                submit=submit,
                same_target=same_target,
                destination=destination,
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
            )
        if not shutil.which("xclip"):
            raise InjectionError("xclip is required for clipboard injection")
        previous = _x11_clipboard() if self.restore_clipboard and paste else None
        if previous == wayland.UNREADABLE:
            raise InjectionError(CLIPBOARD_UNREADABLE)
        clipboard_changed = False
        pressed = False
        placed: dict | None = None
        keep = False  # the result stays on the clipboard (not pasted, or pasted elsewhere)
        try:
            result = _run(["xclip", "-selection", "clipboard", "-in"], input_text=text)
            if result.returncode != 0:
                message = (result.stderr or "").strip() or "Could not update the clipboard"
                raise InjectionError(message)
            clipboard_changed = True
            if paste:
                # What xclip offers, with the text placed: anything else (another app's copy
                # landing as it wrote) would be what Ctrl+V pastes.
                placed = _x11_state()
                if placed is None or placed["text"] != _lines(text):
                    clipboard_changed = False  # that copy stays
                    raise InjectionError(COPIED_MEANWHILE)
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
                shortcut = active_window_paste_shortcut(target)
                self.wait_for_keys()  # pressed again meanwhile
                if same_target:
                    # The last look before the key: the window, then the field and range.
                    try:
                        if active_window_id() != target:
                            raise FocusChanged(FOCUS_CHANGED)
                        self._still_there(destination)
                    except FocusChanged:
                        clipboard_changed = False
                        raise
                if _x11_state() != placed:  # copied meanwhile: Ctrl+V would paste that
                    clipboard_changed = False
                    raise InjectionError(COPIED_MEANWHILE)
                result = _run(["xdotool", "key", "--clearmodifiers", shortcut])
                if result.returncode != 0:
                    message = result.stderr.strip() or "Could not paste into the active window"
                    raise InjectionError(message)
                if same_target:
                    try:
                        self._landed(destination)
                    except InjectionError:
                        keep = True
                        raise
                if submit and moved:
                    LOG.warning("Not pressing Return: the text went to another window")
                elif submit:
                    pressed = self.press_return(target)
        finally:
            if self.restore_clipboard and clipboard_changed and paste and not keep:
                time.sleep(self.restore_delay_ms / 1000)
                # Only over the text placed here, read again just before: a copy made
                # meanwhile stays.
                if placed is None or not _x11_restore(previous, placed):
                    LOG.info("Something was copied meanwhile: the clipboard is left as it is")
        return pressed

    def press_return(self, target: str | None = None) -> bool:
        """Press Return in the focused app, once a paste has had time to land.

        With a ``target`` (from capture_target), only if that window (on macOS, that app) is
        still the one in front: otherwise False, and nothing is pressed.
        """

        time.sleep(SUBMIT_DELAY_SECONDS)
        if not IS_MACOS:
            self.wait_for_keys()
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
        "keys"). EditRefused, with the reason, when it can't be found there; nothing in the
        app has changed then (beyond a selection made and undone).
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
        elif active_window_paste_shortcut(target) != "ctrl+v":
            raise EditRefused("Not in a terminal", paste=True)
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

        if IS_MACOS:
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

    def undo(self) -> None:
        """Send the platform undo keystroke to the focused app (Command+Z or Ctrl+Z)."""

        if IS_MACOS:
            from . import macos

            if not macos.permissions()["accessibility"]:
                raise AccessibilityRequired("Undo needs Accessibility permission")
            if not macos.send_undo():
                raise UndoByHand("⌘Z")
            return
        if wayland.is_wayland():
            if _wayland_terminal(wayland.active_target()):
                raise InjectionError("Undo is not available in a terminal")
            _wayland_press("ctrl+z")
            return
        if not shutil.which("xdotool"):
            raise InjectionError("xdotool is required to undo in the active X11 window")
        target = active_window_id()
        if not target:
            raise InjectionError("Could not identify the active window")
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
    ) -> bool:
        """Wayland: the clipboard and the keys go through the desktop portal (wayland.py).

        The app in front is known when AT-SPI names it (or it is an Xwayland window); when
        it is not, the text goes to whatever has the focus, as it would by hand.
        """

        previous = _wayland_saved() if self.restore_clipboard and paste else None
        if previous == wayland.UNREADABLE:
            raise InjectionError(CLIPBOARD_UNREADABLE)
        try:
            wayland.clipboard_set(text)
        except wayland.HelperError as exc:
            raise InjectionError(f"Could not put the text on the clipboard: {exc}") from exc
        if not paste:
            return False
        pressed = False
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
            self.wait_for_keys()  # pressed again meanwhile
            if same_target:
                try:  # the last look before the key
                    if target is not None and wayland.active_target() != target:
                        raise FocusChanged(FOCUS_CHANGED)
                    self._still_there(destination)
                except FocusChanged:
                    restore = False
                    raise
            try:
                _wayland_press("ctrl+shift+v" if terminal else "ctrl+v")
            except InjectionError:
                restore = False  # nothing was pasted: the text stays on the clipboard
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
                pressed = self.press_return(current)
        finally:
            if restore:
                time.sleep(self.restore_delay_ms / 1000)
                # Only over the text placed here: a copy made meanwhile stays (every type
                # read: the same words with formatting are another copy; and the portal says
                # whether another app owns it now).
                now = _wayland_saved()
                if _holds_only(now, text) and wayland.last_owned() is not False:
                    wayland.clipboard_restore(previous, expect=now)
                else:
                    LOG.info("Something was copied meanwhile: the clipboard is left as it is")
        return pressed

    def _copy_selection_wayland(self, unmoved: Callable[[], None]) -> str | None:
        target = wayland.active_target()
        shortcut = "ctrl+shift+c" if _wayland_terminal(target) else "ctrl+c"
        previous = _wayland_saved()
        if previous == wayland.UNREADABLE:
            return None  # it couldn't be put back: not touched
        marker = f"talkies-selection-{time.monotonic_ns()}"
        try:
            wayland.clipboard_set(marker)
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

    def _inject_macos(
        self,
        text: str,
        *,
        paste: bool,
        target_app_id: str | None,
        submit: bool = False,
        same_target: bool = False,
        destination: Destination | None = None,
    ) -> bool:
        from . import macos

        if paste and not macos.permissions()["accessibility"]:
            raise AccessibilityRequired(
                "Pasting needs Accessibility permission for "
                f"{macos._permission_subject()}. The text is on the clipboard."
                if macos.write_clipboard(text)
                else "Pasting needs Accessibility permission"
            )
        board = _general_pasteboard() if paste else None
        previous: list[dict[str, object]] = []
        before = board.changeCount() if board is not None else None
        if self.restore_clipboard and paste:
            # Every item with every type (plain text, HTML, RTF, an image, a file): pbpaste
            # would see only the text, and the next paste would lose the formatting.
            before, previous = _mac_snapshot(board)
        if not macos.write_clipboard(text):
            raise InjectionError("Could not update the clipboard")
        if not paste:
            return False
        # The pasteboard counts each change: pbcopy changes it once; more means something
        # else was copied as it wrote, and Command+V could paste that instead.
        placed = board.changeCount() if board is not None else None
        if placed is not None and placed != before + 1:
            raise InjectionError(COPIED_MEANWHILE)
        current, _name = macos.frontmost_app()
        if same_target and target_app_id and current != target_app_id:
            raise FocusChanged(FOCUS_CHANGED)  # the text stays on the clipboard
        keep = False  # the result stays on the clipboard (not pasted, or pasted elsewhere)
        try:
            moved = bool(target_app_id) and current != target_app_id
            if moved:
                LOG.warning(
                    "Focus changed during transcription; pasting into the new active app instead"
                )
            self.pasted_into = current
            if placed is not None and board.changeCount() != placed:
                raise InjectionError(COPIED_MEANWHILE)  # Command+V would paste that copy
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
                    raise InjectionError(COPIED_MEANWHILE)
            macos.send_paste()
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
            # pasted into (another window of the same app can't be told apart here).
            return self.press_return(current) if submit else False
        finally:
            # An empty clipboard is left holding the dictated text rather than wiped.
            if previous and not keep:
                time.sleep(self.restore_delay_ms / 1000)
                if board.changeCount() == placed:
                    _mac_restore_pasteboard(board, previous)
                else:
                    LOG.info("Something was copied meanwhile: the clipboard is left as it is")
