from __future__ import annotations

import contextlib
import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass

from . import wayland
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)


# Long enough for the app to take the paste before Return arrives (chat boxes would otherwise
# send what was there before).
SUBMIT_DELAY_SECONDS = 0.15
_RETURN_KEYCODE = 36  # kVK_Return
_C_KEYCODE = 8  # kVK_ANSI_C


def _press_mac_key(keycode: int) -> None:
    """Post a key with no modifiers: a still-held hold key must not turn Return into fn+Return."""

    import Quartz

    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, keycode, down)
        Quartz.CGEventSetFlags(event, 0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.01)


class InjectionError(RuntimeError):
    pass


class AccessibilityRequired(InjectionError):
    """Pasting is blocked until Talkies is allowed to control the computer (macOS)."""


class FocusChanged(InjectionError):
    """Another app came to the front, so the text was left on the clipboard, not pasted."""


FOCUS_CHANGED = (
    "Another app came to the front, so the result was not pasted there. "
    "It is on the clipboard and in History"
)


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
    return subprocess.run(
        command,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


def _run_bytes(command: list[str], *, data: bytes | None = None) -> bytes | None:
    """Run a clipboard tool on raw bytes (an image); its output, or None when it failed."""

    if data is not None:
        # As in _run: xclip's selection-owning child must not hold a captured pipe.
        result = subprocess.run(
            command, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
        )
        return b"" if result.returncode == 0 else None
    result = subprocess.run(command, capture_output=True, check=False)
    return result.stdout if result.returncode == 0 else None


_X11_CLIPBOARD = ["xclip", "-selection", "clipboard"]


def _x11_clipboard() -> tuple[str, str | bytes] | None:
    """What the X11 clipboard holds, to put back later: ("text", its text), or (a MIME type,
    its bytes) when it holds no text (a copied image); None when it is empty."""

    text = _run([*_X11_CLIPBOARD, "-o"])
    if text.returncode == 0:
        return ("text", text.stdout)
    targets = _run([*_X11_CLIPBOARD, "-t", "TARGETS", "-o"])
    if targets.returncode != 0:
        return None
    for target in targets.stdout.split():
        if "/" not in target:
            continue  # TARGETS, TIMESTAMP, MULTIPLE: about the selection, not data
        data = _run_bytes([*_X11_CLIPBOARD, "-t", target, "-o"])
        if data:
            return (target, data)
    return None


def _x11_restore(saved: tuple[str, str | bytes] | None) -> None:
    if saved is not None and saved[0] != "text":
        _run_bytes([*_X11_CLIPBOARD, "-t", saved[0], "-in"], data=bytes(saved[1]))
        return
    _run([*_X11_CLIPBOARD, "-in"], input_text=str(saved[1]) if saved else "")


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
    import Quartz

    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, _C_KEYCODE, down)
        # Command alone: a modifier still held for the shortcut must not join in.
        Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.01)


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


def _wayland_saved() -> tuple[str, str | bytes] | None:
    try:
        return wayland.clipboard_get()
    except wayland.HelperError:
        return None


@dataclass(slots=True)
class TextInjector:
    restore_clipboard: bool = True
    restore_delay_ms: int = 350

    def capture_target(self) -> str | None:
        if IS_MACOS:
            from .macos import frontmost_app

            return frontmost_app()[0]
        if wayland.is_wayland():
            return wayland.active_target()
        return active_window_id() if shutil.which("xdotool") else None

    def inject(
        self,
        text: str,
        *,
        paste: bool = True,
        target_window_id: str | None = None,
        submit: bool = False,
        same_target: bool = False,
    ) -> bool:
        """Paste the text (or only copy it), then press Return if ``submit``.

        True when Return was pressed. It is not when focus left the window dictated into:
        Return there would send whatever draft that other window holds. A dictation follows
        the focus to whichever app is in front; with ``same_target`` (a command, which
        replaces a selection) a different app in front raises FocusChanged instead, with the
        text left on the clipboard.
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
            )
        if wayland.is_wayland():
            return self._inject_wayland(
                text,
                paste=paste,
                target=target_window_id,
                submit=submit,
                same_target=same_target,
            )
        if not shutil.which("xclip"):
            raise InjectionError("xclip is required for clipboard injection")
        previous = _x11_clipboard() if self.restore_clipboard else None
        clipboard_changed = False
        pressed = False
        try:
            result = _run(["xclip", "-selection", "clipboard", "-in"], input_text=text)
            if result.returncode != 0:
                message = (result.stderr or "").strip() or "Could not update the clipboard"
                raise InjectionError(message)
            clipboard_changed = True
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
                result = _run(
                    [
                        "xdotool",
                        "key",
                        "--clearmodifiers",
                        active_window_paste_shortcut(target),
                    ]
                )
                if result.returncode != 0:
                    message = result.stderr.strip() or "Could not paste into the active window"
                    raise InjectionError(message)
                if submit and moved:
                    LOG.warning("Not pressing Return: the text went to another window")
                elif submit:
                    pressed = self.press_return(target)
        finally:
            if self.restore_clipboard and clipboard_changed and paste:
                time.sleep(self.restore_delay_ms / 1000)
                _x11_restore(previous)
        return pressed

    def press_return(self, target: str | None = None) -> bool:
        """Press Return in the focused app, once a paste has had time to land.

        With a ``target`` (from capture_target), only if that window (on macOS, that app) is
        still the one in front: otherwise False, and nothing is pressed.
        """

        time.sleep(SUBMIT_DELAY_SECONDS)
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

    def copy_selection(self) -> str | None:
        """The text selected in the focused app, or None; the clipboard is left as it was.

        Sends the copy shortcut and watches the clipboard: on macOS its change count moves
        only if something was copied; on Linux a marker put there first is replaced.
        """

        if IS_MACOS:
            return self._copy_selection_macos()
        if wayland.is_wayland():
            return self._copy_selection_wayland()
        if not shutil.which("xclip") or not shutil.which("xdotool"):
            return None
        target = active_window_id()
        shortcut = "ctrl+shift+c" if active_window_paste_shortcut(target) != "ctrl+v" else "ctrl+c"
        # Text or not (a copied image): what is there is put back afterwards.
        previous = _x11_clipboard()
        marker = f"talkies-selection-{time.monotonic_ns()}"
        if _run(["xclip", "-selection", "clipboard", "-in"], input_text=marker).returncode != 0:
            return None
        try:
            _run(["xdotool", "key", "--clearmodifiers", shortcut])
            for _ in range(15):
                time.sleep(0.02)
                copied = _run(["xclip", "-selection", "clipboard", "-o"])
                if copied.returncode == 0 and copied.stdout != marker:
                    return copied.stdout or None
            return None
        finally:
            _x11_restore(previous)

    def _copy_selection_macos(self) -> str | None:
        from AppKit import NSPasteboard, NSPasteboardTypeString

        from . import macos

        if not macos.permissions()["accessibility"]:
            raise AccessibilityRequired("Reading the selection needs Accessibility permission")
        board = NSPasteboard.generalPasteboard()
        before = board.changeCount()
        # Every type, not only text: a copied screenshot must survive reading the selection.
        previous = _mac_pasteboard_items(board)
        _post_mac_copy()
        for _ in range(15):
            time.sleep(0.02)
            if board.changeCount() != before:
                text = board.stringForType_(NSPasteboardTypeString)
                _mac_restore_pasteboard(board, previous)
                return str(text) if text else None
        return None  # nothing selected: the clipboard never changed

    def undo(self) -> None:
        """Send the platform undo keystroke to the focused app (Command+Z or Ctrl+Z)."""

        if IS_MACOS:
            from . import macos

            if not macos.permissions()["accessibility"]:
                raise AccessibilityRequired("Undo needs Accessibility permission")
            macos.send_undo()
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
    ) -> bool:
        """Wayland: the clipboard and the keys go through the desktop portal (wayland.py).

        The app in front is known when AT-SPI names it (or it is an Xwayland window); when
        it is not, the text goes to whatever has the focus, as it would by hand.
        """

        previous = _wayland_saved() if self.restore_clipboard and paste else None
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
            try:
                _wayland_press("ctrl+shift+v" if terminal else "ctrl+v")
            except InjectionError:
                restore = False  # nothing was pasted: the text stays on the clipboard
                raise
            if submit and moved:
                LOG.warning("Not pressing Return: the text went to another window")
            elif submit:
                pressed = self.press_return(current)
        finally:
            if restore:
                time.sleep(self.restore_delay_ms / 1000)
                wayland.clipboard_restore(previous)
        return pressed

    def _copy_selection_wayland(self) -> str | None:
        target = wayland.active_target()
        shortcut = "ctrl+shift+c" if _wayland_terminal(target) else "ctrl+c"
        previous = _wayland_saved()
        marker = f"talkies-selection-{time.monotonic_ns()}"
        try:
            wayland.clipboard_set(marker)
        except wayland.HelperError:
            return None
        try:
            try:
                _wayland_press(shortcut)
            except InjectionError:
                return None
            for _ in range(15):
                time.sleep(0.02)
                held = _wayland_saved()
                if held and held[0] == "text" and held[1] != marker:
                    return str(held[1]) or None
            return None
        finally:
            wayland.clipboard_restore(previous)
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
    ) -> bool:
        from . import macos

        if paste and not macos.permissions()["accessibility"]:
            raise AccessibilityRequired(
                "Pasting needs Accessibility permission for "
                f"{macos._permission_subject()}. The text is on the clipboard."
                if macos.write_clipboard(text)
                else "Pasting needs Accessibility permission"
            )
        previous = macos.read_clipboard() if self.restore_clipboard else None
        board = image = None
        if self.restore_clipboard and not previous:
            # pbpaste sees only text; a copied image is read whole from the pasteboard instead.
            from AppKit import NSPasteboard

            board = NSPasteboard.generalPasteboard()
            image = _mac_pasteboard_items(board)
        if not macos.write_clipboard(text):
            raise InjectionError("Could not update the clipboard")
        if not paste:
            return False
        current, _name = macos.frontmost_app()
        if same_target and target_app_id and current != target_app_id:
            raise FocusChanged(FOCUS_CHANGED)  # the text stays on the clipboard
        try:
            moved = bool(target_app_id) and current != target_app_id
            if moved:
                LOG.warning(
                    "Focus changed during transcription; pasting into the new active app instead"
                )
            macos.send_paste()
            if submit and moved:
                LOG.warning("Not pressing Return: the text went to another app")
                return False
            # macOS posts Return to whatever is in front, so the app must still be the one
            # pasted into (another window of the same app can't be told apart here).
            return self.press_return(current) if submit else False
        finally:
            # An empty clipboard is left holding the dictated text rather than wiped.
            if previous:
                time.sleep(self.restore_delay_ms / 1000)
                macos.write_clipboard(previous)
            elif image:
                time.sleep(self.restore_delay_ms / 1000)
                _mac_restore_pasteboard(board, image)
