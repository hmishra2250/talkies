"""Setting Talkies up: what is ready, what is missing, and how far the user got.

The window's first run (web/js/setup.js) shows a list of steps that can be done in any order and
left half done. What can be looked up is never written down: whether the speech model is here,
what the desktop allows, whether the talk key is being heard. Only what can't be is kept, in
setup.json beside the history: which steps the user went through, and that setup is over.

Two things here change how Talkies behaves outside that page. A permission given after Talkies
started brings the talk key back by itself (``TalkKeyRecovery``), where before it took a restart;
and while the page's talk key step is open, the key only lights its keycap, so trying it records
nothing and pastes nothing.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from . import wayland
from .config import state_dir, write_private_file
from .media import can_play
from .mic_meter import MicMeter, open_microphone, what_failed
from .platform import IS_MACOS

LOG = logging.getLogger(__name__)

# Steps the user goes through that nothing else records: they chose or heard the microphone,
# pressed the talk key, chose what to keep, dictated into the page, dictated into another app,
# timed their typing, saw a Home tip, dismissed the update walkthrough or confirmed an
# automatic paste after the live checks. Older "elsewhere" markers alone don't prove a paste.
STEPS = (
    "microphone",
    "key",
    "keep",
    "try",
    "elsewhere",
    "pace",
    "tip",
    "updates-2026-12",
    "paste-verified",
)
STATES = ("started", "done")
# The page asks several times a second while a step needs it; this long after the last ask, the
# talk key records again.
WATCHED_SECONDS = 1.5
RECOVERY_SECONDS = 3.0
OFTEN = 200  # looks for a late permission, ten minutes of them; then one in ten


class Progress:
    """setup.json: {"state": "" | "started" | "done", "steps": [...]}, the owner's alone."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @property
    def path(self) -> Any:
        return state_dir() / "setup.json"

    def read(self) -> dict[str, Any]:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        steps = saved.get("steps") if isinstance(saved.get("steps"), list) else []
        state = saved.get("state")
        return {
            "state": state if state in STATES else "",
            "steps": [step for step in STEPS if step in steps],
        }

    def mark(self, *, step: str | None = None, state: str | None = None) -> dict[str, Any]:
        if step is not None and step not in STEPS:
            raise ValueError(f"Not a setup step: {step}")
        if state is not None and state not in STATES:
            raise ValueError(f"Setup is {' or '.join(STATES)}")
        with self._lock:
            before = self.read()
            after = {
                "state": state or before["state"],
                "steps": [s for s in STEPS if s in before["steps"] or s == step],
            }
            if after != before:
                write_private_file(self.path, json.dumps(after) + "\n")
        return after


class TalkKeyRecovery:
    """Starts listening for the talk key again once what stopped it has changed.

    macOS allows the full key listener with Accessibility and a lesser one with just Input
    Monitoring (Space reaches the app too); a Wayland session has no keyboards to
    read until the user is in the ``input`` group. Each used to need a restart. Tried once for
    each change, not again and again: with everything allowed and still no key, only a restart
    helps, and ``needs_restart`` says so.

    ``allowed_since``: Accessibility was given after Talkies began, and macOS keeps telling this
    process no. Pasting asks it, so the talk key alone isn't enough: the service starts again.
    ``listening_since`` is the equivalent stale answer for Input Monitoring. Only its own
    permission is shown as allowed while the service waits to restart.
    """

    def __init__(
        self,
        access: Callable[[], tuple[bool, ...]] | None = None,
        since: Callable[[], tuple[bool, bool]] | None = None,
    ) -> None:
        self._access = access or access_now
        self._since = since or allowed_since
        self._looks = 0
        self.allowed_since = False
        self.listening_since = False
        self._tried: tuple[bool, ...] | None = None
        self._checked = float("-inf")
        self.needs_restart = False

    def check(self, service: Any, now: float | None = None) -> bool:
        """Look again if it is time to; True when the listener was started afresh."""

        current = time.monotonic() if now is None else now
        if current - self._checked < RECOVERY_SECONDS:
            return False
        self._checked = current
        self._looks += 1
        look = (
            self.allowed_since
            or self.listening_since
            or self._looks <= OFTEN
            or self._looks % 10 == 0
        )
        if look:
            previously = self.allowed_since or self.listening_since
            self.allowed_since, self.listening_since = self._since()
            behavior = service.config.behavior
            if not behavior.hold_hotkey:
                self.listening_since = False
                self._tried = None
                if not behavior.paste:
                    self.allowed_since = False
            if (self.allowed_since or self.listening_since) and not previously:
                LOG.info("Keyboard access is allowed now, which macOS tells only a new process")
            elif previously and not (self.allowed_since or self.listening_since):
                # A restart can wait behind a recording or download. The user can revoke or
                # remove its grant meanwhile, so an earlier observation must not stay allowed.
                self.needs_restart = False
        if self.allowed_since or self.listening_since:
            self.needs_restart = True
            return False
        listen_again = getattr(service, "listen_again", None)
        if not service.config.behavior.hold_hotkey:
            self._tried, self.needs_restart = None, False
            return False
        if listen_again is None or service.active:
            return False
        if hasattr(service.hotkeys, "tap_state"):
            # Either grant supports a tap. Give the listener a full interval to pick up
            # a changed grant before offering a restart.
            access = self._access() if service.hotkeys.tap_state == "off" else ()
            self.needs_restart = any(access) and access == self._tried
            self._tried = access
            return False
        if talk_key_works(service.hotkeys):
            self._tried, self.needs_restart = None, False
            return False
        access = self._access()
        if not any(access):
            self._tried, self.needs_restart = access, False
            return False
        if self._tried is None:
            # The first look: the listener was started with this access a moment ago.
            self._tried = access
            self.needs_restart = all(access)
            return False
        if access == self._tried:
            self.needs_restart = all(access)
            return False
        LOG.info("What Talkies may do changed: listening for the talk key again")
        self._tried = access
        listen_again()
        return True


def talk_key_works(listener: Any) -> bool:
    """The talk key is heard, and kept from the app in front (macOS's lesser listener isn't)."""

    return bool(listener and listener.running and not getattr(listener, "tap_listen_only", False))


def access_now() -> tuple[bool, ...]:
    """What the talk key depends on here, each as it is now; () where it depends on nothing."""

    if IS_MACOS:
        from .macos import permissions

        return tuple(permissions().values())
    if wayland.is_wayland():
        from .evdev_keys import readable_keyboards

        return (bool(readable_keyboards()),)
    return ()


def allowed_since() -> tuple[bool, bool]:
    """Keyboard permissions macOS granted but still withholds from this process's checks."""

    if not IS_MACOS:
        return False, False
    from .mac_keys import keyboard_allowed_since

    return keyboard_allowed_since()


MAC_ACCESS = ("input_monitoring", "accessibility", "microphone")


def mac_row(key: str, now: dict[str, str]) -> dict[str, str]:
    """One permission of ``permission_state`` as the page lists it. An unknown microphone is
    shown as one macOS will ask about: only a refusal is worth sending anyone to Settings for."""

    state = now[key]
    if state == "limited":  # for some apps only: ``detail`` says how to allow them all
        return {"key": key, "state": "limited", "detail": now["detail"]}
    if key == "microphone" and state in {"undetermined", "unknown"}:
        return {"key": key, "state": "unasked"}
    return {"key": key, "state": "allowed" if state == "granted" else "needed"}


class FirstRun:
    """What the setup page asks the service for."""

    def __init__(self, service: Any) -> None:
        self._service = service
        self.progress = Progress()
        self.recovery = TalkKeyRecovery()
        self.meter = MicMeter(lambda device: open_microphone(device, service.config.audio))
        self._trying_until = float("-inf")
        self._asking_portal = threading.Lock()
        self.previewing = False

    # --- what the page shows ---------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Everything the steps show that /api/health doesn't, looked up afresh."""

        service = self._service
        progress = self.progress.read()
        if progress["state"] == "started" and service.model_ready() and not service.active:
            service.warm_model_in_background()  # so the first dictation doesn't wait for it
        return {
            "ok": True,
            **progress,
            "platform": "macos" if IS_MACOS else wayland.session_type(),
            "access": self._access_rows(),
            "talk_key": {
                "on": bool(service.config.behavior.hold_hotkey),
                "paste": bool(service.config.behavior.paste),
                "works": talk_key_works(service.hotkeys),
                "needs_restart": self.recovery.needs_restart,
            },
            **({"starting_again": True} if service.starting_again else {}),
        }

    def _access_rows(self) -> list[dict[str, Any]]:
        """What the desktop has to allow, in the order to do it: {"key", "state"}, where state is
        "allowed", "needed", "limited", or "unasked" (it asks by itself the first time)."""

        if IS_MACOS:
            from .macos import permission_state

            now = permission_state(self._service.hotkeys)  # as the running listener finds them
            if self.recovery.allowed_since:
                now["accessibility"] = "granted"
            if self.recovery.listening_since:
                now["input_monitoring"] = "granted"
            behavior = self._service.config.behavior
            keys = MAC_ACCESS
            if not behavior.hold_hotkey:
                keys = ("accessibility", "microphone") if behavior.paste else ("microphone",)
            return [mac_row(key, now) for key in keys]
        if not wayland.is_wayland():
            return []  # Xorg lets a program read the keyboard and paste without asking
        from .evdev_keys import readable_keyboards

        rows: list[dict[str, Any]] = []
        if self._service.config.behavior.hold_hotkey:
            keyboards = bool(readable_keyboards())
            group_active = wayland.in_input_group()
            login = not keyboards and wayland.listed_in_input_group() and not group_active
            rows.append(
                {
                    "key": "keyboards",
                    "state": "allowed" if keyboards else "needed",
                    "command": "" if group_active else wayland.INPUT_GROUP_COMMAND,
                    "log_in_again": login,
                    **({"detail": wayland.hold_key_advice()} if not keyboards else {}),
                }
            )
        if self._service.config.behavior.paste:
            portal = wayland.portal_status()
            state = "needed"
            if portal.get("session"):
                state = (
                    "allowed"
                    if portal.get("clipboard") or portal.get("clipboard_fallback")
                    else "limited"
                )
            rows.append(
                {
                    "key": "paste",
                    "state": state,
                    "asking": self._asking_portal.locked(),
                    **(
                        {
                            "detail": "The keyboard is shared, but the clipboard is not. "
                            "Ask again and allow Clipboard Access if your desktop offers it."
                        }
                        if state == "limited"
                        else {}
                    ),
                    **({"error": str(portal["error"])} if portal.get("error") else {}),
                }
            )
        return rows

    # --- the live parts --------------------------------------------------------------------

    def live(self, *, meter: bool, key: bool, words: bool = False) -> dict[str, Any]:
        """The talk key, and with ``meter`` the microphone's level, as they are now. ``key``: the
        talk key step is open, so pressing it is a try and records nothing. ``words``: the
        rehearsal is open, and wants to know when a dictation is recorded, written and saved."""

        service = self._service
        self._trying_until = time.monotonic() + WATCHED_SECONDS if key else float("-inf")
        machine = getattr(service.hotkeys, "machine", None)
        reply: dict[str, Any] = {
            "ok": True,
            "key_down": bool(getattr(machine, "held", False)),
            "key_presses": int(getattr(machine, "presses", 0)),
        }
        if words:
            active = service.active
            reply["recording"] = active.mode if active else ""
            reply["busy"] = not active and (service._ending or not service.idle)
            if not active and not reply["busy"]:
                newest = service.store.search(limit=1, mode="dictation")
                reply["latest"] = int(newest[0]["id"]) if newest else 0
        if not meter:
            self.meter.stop()
        elif service.active or self.previewing:
            self.meter.stop()  # one user of the microphone at a time, and the recording is it
            reply["meter"] = {"state": "busy", "level": 0.0, "heard": False, "silent": False}
        else:
            try:
                with service._capture_lock:
                    if self.previewing or service.active:
                        reply["meter"] = {"state": "busy", "level": 0.0}
                    else:
                        reply["meter"] = self.meter.read(service._recording_microphone())
            except Exception as exc:  # noqa: BLE001 - no microphone to open: the step says so
                self.meter.stop()
                reply["meter"] = {
                    "state": "failed",
                    "level": 0.0,
                    "heard": False,
                    "silent": False,
                    **what_failed(exc),
                }
        return reply

    def trying_key(self, request: dict[str, Any]) -> bool:
        """Whether this press of the talk key is only being tried on the setup page. The listener
        is told no, as for any start that is refused, and forgets this press alone: a newer one,
        made while this waited its turn, still counts."""

        if request.get("source") != "hotkey" or self._service.active:
            return False
        if request.get("command") not in {"start", "record_note", "hands_free"}:
            return False
        if time.monotonic() > self._trying_until:
            return False
        # A coding agent's question says to hold the key: then the press answers it.
        return not self._service.questions.waiting

    # --- the page's buttons ----------------------------------------------------------------

    def preview_tones(self) -> dict[str, Any]:
        """Play the two recording tones while all recording inputs are closed."""

        return self._preview_feedback(tones=True)

    def preview_prompts(self) -> dict[str, Any]:
        return self._preview_feedback(tones=False)

    def _preview_feedback(self, *, tones: bool) -> dict[str, Any]:
        """Play the start and stop tones or phrases with all recording inputs closed.

        The capture lock protects the reservation, then is released during playback. New
        recordings and checks see ``previewing`` and refuse promptly instead of waiting behind
        a spoken sample and unexpectedly opening the microphone afterwards.
        """

        service = self._service
        if not service._capture_lock.acquire(blocking=False):
            raise RuntimeError("Wait until Talkies has finished starting or stopping.")
        try:
            if self.previewing:
                raise RuntimeError("The recording prompts are already playing.")
            if service.active or service._starting:
                raise RuntimeError("Finish the recording before previewing the prompts.")
            if self.meter.in_use or service.sound_check.running:
                raise RuntimeError(
                    "Stop the microphone or sound check before previewing the prompts."
                )
            if not can_play():
                raise RuntimeError("No audio player found. Install pw-play, paplay or aplay.")
            self.previewing = True
        finally:
            service._capture_lock.release()
        try:
            if tones:
                service.speakers.preview_tones().result()
            else:
                service.speakers.meeting_prompt("starting")
                service.speakers.meeting_prompt("stopped")
            return {"ok": True}
        finally:
            self.previewing = False

    def ask_to_paste(self) -> dict[str, Any]:
        """Wayland: show GNOME's dialog again, on a thread, as it waits for the answer."""

        if IS_MACOS or not wayland.is_wayland():
            return {"ok": True}
        if not self._asking_portal.acquire(blocking=False):
            return {"ok": True, "asking": True}

        def ask() -> None:
            try:
                wayland.start_portal(ask=True)
            except wayland.HelperError as exc:
                LOG.warning("Pasting on Wayland is still off: %s", exc)
            finally:
                self._asking_portal.release()

        threading.Thread(target=ask, name="talkies-setup-portal", daemon=True).start()
        return {"ok": True, "asking": True}

    def close(self) -> None:
        self.meter.stop()
