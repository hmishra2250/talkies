"""What macOS itself says about the keyboard, and about what Talkies may do with it.

The event tap (macos.MacHotkeyListener) is told of keys as they move, and can miss one: macOS
switches a slow tap off, or hides keys from it. RealKeys asks which keys are down now, for
held_keys.HoldWatch; SilentTap says "this tap hears nothing"; and the rest answers which
permissions Talkies has at this moment. Nothing here prompts, opens a
microphone or posts a key, except request_permission.

Three things about macOS shape it. The CGPreflight... calls keep the answer they gave when
the process began, so a permission given since shows only in what then works (measured by others
on 27.2). AXIsProcessTrusted did the same to Talkies' service on 26.5: a minute after Accessibility
was allowed it was still told no, and the next process yes at once; keyboard_allowed_since asks from
such a one. And from 27.3 the user can let an app control only chosen apps: AXIsProcessTrusted
still says yes, but an active event tap hears nothing and keys posted at the HID level are dropped.
Talkies was written on macOS 26, where neither the setting nor its constants exist, so that part
is untested.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import subprocess
import sys
from collections.abc import Callable
from typing import Any

LOG = logging.getLogger(__name__)

# NX_DEVICE*KEYMASK bits, by the flag both sides of a modifier share. While a modifier is down
# its shared flag is set, and usually its side's bit too.
_SIDES = {
    0x00100000: 0x00000008 | 0x00000010,  # command: left, right
    0x00020000: 0x00000002 | 0x00000004,  # shift
    0x00080000: 0x00000020 | 0x00000040,  # option
    0x00040000: 0x00000001 | 0x00002000,  # control
}


_TICK_SECONDS = 125 / 3 * 1e-9  # Apple silicon's own clock, 24 million a second
_LONGEST_WAIT = 30.0  # an event older than this has a stamp that means something else


def moment(stamp: int, now: float) -> float:
    """When an event's key moved, on time.monotonic()'s clock, from macOS's stamp for it.

    Apple calls the stamp roughly the nanoseconds since the Mac started; whether that is so on
    every Mac or it counts the processor's ticks isn't documented, so whichever gives a moment
    just past is taken. ``now`` when neither does (an event some program made has no stamp).
    """

    for unit in (1e-9, _TICK_SECONDS):
        if 0 <= now - stamp * unit <= _LONGEST_WAIT:
            return stamp * unit
    return now


def modifier_down(flags: int, shared: int, side: int) -> bool:
    """Whether one side's modifier is down in ``flags``: with the other side held, only the
    side's own bit tells; flags without any side's bit are believed for either."""

    if not flags & shared:
        return False
    sides = flags & _SIDES.get(shared, 0)
    return bool(sides & side) if sides else True


class RealKeys:
    """Which keys are down now, by macOS's own account of the hardware."""

    def __init__(self, quartz: Any, *, shared: dict[int, int], sides: dict[int, int]) -> None:
        self._quartz = quartz
        self._shared = shared  # keycode -> the flag its modifier sets
        self._sides = sides  # keycode -> its side's own bit

    def down(self, keycode: int) -> bool | None:
        """None when macOS doesn't say."""

        quartz = self._quartz
        state = quartz.kCGEventSourceStateHIDSystemState
        try:
            if keycode in self._shared:
                flags = int(quartz.CGEventSourceFlagsState(state))
                return modifier_down(flags, self._shared[keycode], self._sides.get(keycode, 0))
            return bool(quartz.CGEventSourceKeyState(state, keycode))
        except Exception:  # noqa: BLE001 - only a second opinion
            LOG.debug("Couldn't read the keyboard's state", exc_info=True)
            return None

    def button(self, number: int) -> bool | None:
        quartz = self._quartz
        try:
            return bool(
                quartz.CGEventSourceButtonState(quartz.kCGEventSourceStateHIDSystemState, number)
            )
        except Exception:  # noqa: BLE001
            return None

    def modifiers_moved(self) -> int | None:
        """How many times a modifier key has moved since login, on any tap or none."""

        quartz = self._quartz
        try:
            return int(
                quartz.CGEventSourceCounterForEventType(
                    quartz.kCGEventSourceStateHIDSystemState, quartz.kCGEventFlagsChanged
                )
            )
        except Exception:  # noqa: BLE001
            return None


class SilentTap:
    """Notices an event tap that macOS made and then tells nothing.

    macOS counts modifier keys as they move. Several moves with none reaching the tap mean it is
    deaf, whatever the permission call says. Modifiers, because they say nothing of what is typed.
    """

    MOVES = 4  # two presses and releases

    def __init__(self, moved: Callable[[], int | None]) -> None:
        self._moved = moved
        self._from: int | None = None
        self._heard = False

    def heard(self) -> None:
        self._heard = True

    def deaf(self, *, watching: bool = True) -> bool:
        """``watching`` False (the screen locked, another user in front): what moves now isn't
        this tap's to hear."""

        count = self._moved()
        if count is None:
            return False
        if self._heard or not watching or self._from is None:
            self._from, self._heard = count, False
            return False
        return (count - self._from) & 0xFFFFFFFF >= self.MOVES


def in_front(session: Any) -> bool:
    """Whether what is typed now is for this session's apps to hear: it has the screen, the
    screen isn't locked, and no password field has the keyboard (macOS hides those keys from
    every tap). ``session`` is CGSessionCopyCurrentDictionary's; None without a screen."""

    if not session or not session.get("kCGSSessionOnConsoleKey", True):
        return False
    return not (session.get("CGSSessionScreenIsLocked") or session.get("kCGSSessionSecureInputPID"))


# ---- permissions ---------------------------------------------------------------------------------


@functools.cache
def _every_app_option() -> tuple[Any, Any] | None:
    """The option and value that ask whether Talkies may control every app. New in macOS 27.3,
    so looked up by name; None before."""

    try:
        import objc

        library = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        names = (
            "kAXTrustedCheckOptionTargetBundleIdentifier",
            "kAXTrustedCheckTargetAllApplications",
        )
        found = [ctypes.c_void_p.in_dll(library, name).value for name in names]
        if not all(found):
            return None
        key, value = (objc.objc_object(c_void_p=pointer) for pointer in found)
        return key, value
    except (ImportError, OSError, ValueError):  # ValueError: no such symbol
        return None


def control_access(services: Any = None, every_app: Any = _every_app_option) -> str:
    """granted | limited | missing: whether Talkies may control other apps, as macOS tells this
    process. One that began without leave may be told "missing" for as long as it runs.

    "limited" is macOS 27.3's Choose Apps: the old question still says yes, while the talk key
    hears nothing and pastes made at the HID level are dropped.
    """

    if services is None:
        try:
            import ApplicationServices as services
        except ImportError:
            return "missing"
    if not services.AXIsProcessTrusted():
        return "missing"
    option = every_app()
    if option is None:
        return "granted"
    key, value = option
    return "granted" if services.AXIsProcessTrustedWithOptions({key: value}) else "limited"


_ASK_KEYBOARD_AFRESH = """
import ctypes
frameworks = "/System/Library/Frameworks/"
services = ctypes.CDLL(frameworks + "ApplicationServices.framework/ApplicationServices")
services.AXIsProcessTrusted.restype = ctypes.c_bool
print(int(services.AXIsProcessTrusted()))
quartz = ctypes.CDLL(frameworks + "CoreGraphics.framework/CoreGraphics")
quartz.CGPreflightListenEventAccess.restype = ctypes.c_bool
print(int(quartz.CGPreflightListenEventAccess()))
"""


def keyboard_allowed_since(run: Any = subprocess.run) -> tuple[bool, bool]:
    """Accessibility and Input Monitoring newly allowed, read without requesting either.

    Both questions share one fresh process. Accessibility is enough for an active listener,
    so an old Input Monitoring answer alone never calls for a restart when control is granted.
    """

    control = control_access()
    if control == "granted":
        return False, False
    listening = listening_access()
    try:
        answer = run(
            [sys.executable, "-I", "-S", "-B", "-c", _ASK_KEYBOARD_AFRESH],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False, False
    if answer.returncode != 0:
        return False, False
    values = answer.stdout.split()
    if values not in (["0", "0"], ["0", "1"], ["1", "0"], ["1", "1"]):
        return False, False
    return control == "missing" and values[0] == "1", not listening and values[1] == "1"


def can_post_keys() -> bool:
    """Whether a Command+V posted now reaches every app. False: leave the text on the clipboard
    and say so, and don't record it as pasted."""

    return control_access() == "granted"


def microphone_access() -> str:
    """granted | denied | undetermined | unknown, without opening or asking for it."""

    try:
        import objc

        objc.loadBundle(
            "AVFoundation",
            {},
            bundle_path="/System/Library/Frameworks/AVFoundation.framework",
            scan_classes=False,
        )
        device = objc.lookUpClass("AVCaptureDevice")
        status = int(device.authorizationStatusForMediaType_("soun"))
    except Exception:  # noqa: BLE001 - no AVFoundation, or it won't say
        return "unknown"
    # AVAuthorizationStatus; restricted (1) is a policy the user can't change, denied all the same.
    return {0: "undetermined", 1: "denied", 2: "denied", 3: "granted"}.get(status, "unknown")


def listening_access() -> bool:
    """Input Monitoring as macOS saw it when this process began (see permission_state)."""

    try:
        import Quartz
    except ImportError:
        return False
    return bool(Quartz.CGPreflightListenEventAccess())


def permission_state(listener: Any = None) -> dict[str, str]:
    """Each permission as it is now, for a page that watches it (no prompt; cheap to ask).

    microphone: granted | denied | undetermined | unknown. accessibility: granted | limited |
    missing. input_monitoring: granted | missing. talk_key: working | partly | off | unknown, what
    ``listener`` (the running one) really hears: "partly" hears the keys but can't keep them from
    the app in front. detail: what to do about it, one sentence, or "".
    """

    control = control_access()
    hears = getattr(listener, "tap_state", "unknown")
    # Hearing keys is proof of Input Monitoring, which macOS's own answer may lag behind.
    listening = hears in {"working", "partly"} or control == "granted" or listening_access()
    detail = ""
    if control == "limited":
        detail = (
            "Talkies may control only the apps chosen for it, so the talk key and pasting don't "
            "work. In System & App Protection Override, remove Talkies, add it again and pick "
            "Override System Protections."
        )
    elif control == "missing" and hears == "partly":
        detail = "The talk key works, but Talkies can't paste until Accessibility is allowed."
    elif hears == "off":
        detail = getattr(listener, "tap_error", None) or "macOS sends Talkies no key presses."
    return {
        "microphone": microphone_access(),
        "accessibility": control,
        "input_monitoring": "granted" if listening else "missing",
        "talk_key": hears,
        "detail": detail,
    }


def request_permission(name: str) -> None:
    """Ask macOS for one permission: its own prompt where it still shows one. On 27.3 there is
    none for accessibility, but asking lists Talkies under Recently Requested."""

    import ApplicationServices
    import Quartz

    if name == "microphone":
        import objc

        objc.loadBundle(
            "AVFoundation",
            {},
            bundle_path="/System/Library/Frameworks/AVFoundation.framework",
            scan_classes=False,
        )
        objc.registerMetaDataForSelector(
            b"AVCaptureDevice",
            b"requestAccessForMediaType:completionHandler:",
            {
                "arguments": {
                    3: {
                        "callable": {
                            "retval": {"type": b"v"},
                            "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}},
                        }
                    }
                }
            },
        )
        device = objc.lookUpClass("AVCaptureDevice")
        device.requestAccessForMediaType_completionHandler_("soun", lambda _granted: None)
    elif name == "accessibility":
        options = {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        ApplicationServices.AXIsProcessTrustedWithOptions(options)
        Quartz.CGRequestPostEventAccess()
    elif name == "input_monitoring":
        Quartz.CGRequestListenEventAccess()
    else:
        raise ValueError(f"Unknown permission: {name}")
