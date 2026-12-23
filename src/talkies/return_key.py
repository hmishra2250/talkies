"""Return while a dictation records without a key held (Settings, "Return finishes and sends";
[behavior] return_finishes; the Mac only).

Return ends the dictation, pastes it and presses Return, as if "press enter" had been said, with
every check that has: not when words may be missing, not over a rewrite nobody has read, not when
the place it was dictated into can't be found again, and nothing at all when there are no words.
Shift and Return ends and pastes it, and never sends, whatever was said.

The key is taken from the app in front, so only when it can mean nothing else: the option is on,
the microphone is open, no key is held, it isn't paused, and nothing has been typed in the app just
before (macos.py). Linux has no such key: on X11 and Wayland Talkies hears the keys but can't keep
one from the app, which would get the Return before the words.

It is off until chosen, and mentioned once: on the pill, after the fifth hands-free dictation into
a chat app.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .config import state_dir
from .overlay import pill_kind
from .platform import IS_MACOS
from .text import APP_CATEGORIES

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

SOURCE = "return"  # of the stop it asks for
# What the key listener calls the two, and whether each sends.
ACTIONS = {"finish_send": True, "finish_paste": False}
TURN_ON = "use_return"  # the button on the pill that mentions it

MENTION_AFTER = 5  # hands-free dictations into chat apps
AFTER_PASTED = 2.0  # seconds: "Pasted" has left the pill by then
MENTIONED = {
    "kind": "info",
    "message": "Return can finish and send",
    "action": TURN_ON,
    "auto_hide_ms": 9000,
}
TURNED_ON = {"kind": "info", "message": "Return sends, ⇧ Return only pastes", "auto_hide_ms": 5000}


def takes(service: TalkiesService) -> bool:
    """Whether Return is Talkies' now. The Mac's event tap asks: no lock, nothing slow."""

    active = service.active
    return bool(
        service.config.behavior.return_finishes
        and active is not None
        and active.mode == "dictation"
        and active.hands_free
        and active.question is None
        and active.pauses.since is None
        and (active.hearing is None or active.hearing.opened)
    )


def request(action: str) -> dict[str, Any]:
    """The stop that one of ACTIONS asks for."""

    return {"command": "stop", "source": SOURCE, "send": ACTIONS[action]}


def asked(active: ActiveRecording, spoken: bool, text: str) -> bool:
    """Whether to press Return after ``text``: the key that ended it says, else the words did.
    With no words the key sends nothing: what stands in the field wasn't dictated now."""

    if active.send is None:
        return spoken
    return active.send and (spoken or bool(text.strip()))


# ---- mentioned once ------------------------------------------------------------------------------


def _path() -> Any:
    return state_dir() / "return-key.json"


def _known() -> dict[str, Any]:
    try:
        known = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return known if isinstance(known, dict) else {}


def _keep(known: dict[str, Any]) -> bool:
    try:
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps(known))
    except OSError:
        LOG.warning("Can't note that Return was mentioned", exc_info=True)
        return False
    return True


def pasted(
    service: TalkiesService, active: ActiveRecording, publish: Callable[[dict[str, Any]], None]
) -> None:
    """A dictation was pasted: mention the key after the fifth one it would have been for."""

    app = (active.app_name or "").strip().casefold()
    if (
        not IS_MACOS
        or active.mode != "dictation"
        or not active.hands_free
        or active.question is not None
        or app not in APP_CATEGORIES["messages"]
        or service.config.behavior.return_finishes
    ):
        return
    known = _known()
    if known.get("mentioned"):
        return
    count = known.get("dictations")
    count = (count if isinstance(count, int) else 0) + 1
    if not _keep({"dictations": count}) or count < MENTION_AFTER:
        return
    timer = threading.Timer(AFTER_PASTED, _mention, (service, count, publish))
    timer.name, timer.daemon = "talkies-return-key", True
    timer.start()


def _mention(
    service: TalkiesService, count: int, publish: Callable[[dict[str, Any]], None]
) -> None:
    with service._pill_lock:
        if service.active is not None or service._finishing or pill_kind():
            return  # busy with something else: after the next one
        if _keep({"dictations": count, "mentioned": True}):  # never twice, even if it isn't seen
            publish(dict(MENTIONED))


def turn_on(service: TalkiesService, publish: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    answer = service.set_option("return_finishes", True)
    if service.active is None:
        publish(dict(TURNED_ON))
    return answer
