"""What the user is told between a recording's start and its first sound, and the last word.

A recorder that has started isn't hearing yet: a Bluetooth headset can take seconds to switch its
microphone on. Until sound arrives (edges.Opening) the pill says that the microphone is being
opened. "Listening", the start sound and the muted speakers come with the first sound. When that
takes long, the pill names the microphone and offers the computer's own, for this recording only.
When the microphone fails instead, the system's takes its place if it isn't connected; if it is, the
pill says that it didn't open. No microphone is held open beforehand to save the wait.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from . import edges, hush
from .audio import DEFAULT_MICROPHONE, AudioError, builtin_microphone, input_devices

if TYPE_CHECKING:
    from .daemon import TalkiesService
    from .recording import ActiveRecording

LOG = logging.getLogger(__name__)

NOT_OPEN = "The microphone hadn’t opened yet"


def growing_wav(active: ActiveRecording) -> edges.GrowingWav:
    """The recording's file, to read what is new in it."""

    channels = 2 if active.mode == "meeting" else active.channels
    return edges.GrowingWav(active.path, sample_rate=active.sample_rate, channels=channels)


class Hearing:
    """One recording's wait for its microphone. ``began`` is when its recorder was asked to
    start, and ``asked`` when the key was pressed (time.monotonic(), like all of these)."""

    def __init__(
        self,
        service: TalkiesService,
        active: ActiveRecording,
        microphone: str,
        said: tuple[str, str],
        *,
        began: float,
        asked: float | None,
        publish: Callable[[dict[str, Any]], None],
        notify: Callable[..., None],
    ) -> None:
        self._service, self._active = service, active
        self._microphone = microphone
        self._said = said  # the notification once it listens
        self._publish, self._notify = publish, notify
        self._asked = began if asked is None else asked
        self._ready = time.monotonic()  # when the recorder had started
        self._began = began
        self._name = ""  # the microphone's, once it is slow
        self._instead: dict[str, Any] | None = None  # the one offered in its place
        self._failed = False  # it won't open
        # After a pause: the file to go on listening to, which has a part of the recording in it
        # and so mustn't begin again; whether the start was told; the inputs that had ended.
        self._kept: edges.GrowingWav | None = None
        self._told = False
        self._ended_before = 0
        self._opening = self._watch(began)

    def _watch(self, began: float) -> edges.Opening:
        return edges.Opening(
            self._kept or growing_wav(self._active),
            heard=self._heard,
            slow=self._slow,
            ended=self._ended,
            began=began,
        )

    @property
    def opened(self) -> bool:
        """Whether anything has been heard, looking once more if not."""

        return self._kept is not None or self._opening.sounding()

    @property
    def waiting(self) -> bool:
        return self._opening.took is None

    def begin(self) -> None:
        if not self._opening.sounding():
            self._publish(self.pill())
        self._opening.start()

    def stop(self) -> None:
        """The recording ends: nothing more is said or played from here."""

        self._opening.stop()

    def pause(self, *, kept: bool) -> None:
        """Nothing is captured for a while (pauses.py), so no sound is waited for. ``kept``: some
        was recorded. Called once the recorder has let go."""

        self._opening.stop()
        self._told = self._told or self._opening.told
        self._ended_before = len(self._service._input_endings())
        if kept:
            self._kept = growing_wav(self._active)
            self._kept.new(last=0.01)  # all of it counts as read
        # Other sound is quiet for the recording, not for this. Last: the pause is to be shown,
        # and what was said kept, whatever comes of it.
        if self._told and self._active.mode != "meeting":
            with contextlib.suppress(RuntimeError):  # no thread to be had: see stop_capture
                self._service.speakers.restore()

    def resume(self, microphone: str) -> None:
        """Capturing goes on, and the wait for sound begins again: a headset may take seconds."""

        self._microphone, self._name = microphone, ""
        self._instead, self._failed = None, False
        self._asked = self._began = self._ready = time.monotonic()
        self._opening = self._watch(self._began)
        self.begin()

    def pill(self, warning: str | None = None) -> dict[str, Any]:
        action = "use_builtin_mic" if self._instead else ""
        if self._failed:
            message = "Microphone didn’t open"  # and stays there until the key is let go
            return {"kind": "error", "message": message, "action": action, "auto_hide_ms": 0}
        # Beside the button there is room for the name only; the dots say that it is opening.
        name = self._name if self._name and self._instead else ""
        message = warning or name or f"Opening {self._name or 'the microphone'}"
        return {"kind": "work", "message": message, "action": action}

    def _heard(self, took: float) -> None:
        service, active = self._service, self._active
        now = time.monotonic()
        # Where the wait went, when somebody says Talkies was slow to start: a busy computer
        # takes long over the first two, a headset over the last.
        LOG.info(
            "First sound id=%s %.2f s after it was asked for (%.2f s until it was begun, "
            "%.2f s to start the recorder, %.2f s for the microphone)",
            active.capture_id,
            now - self._asked,
            self._began - self._asked,
            self._ready - self._began,
            max(0.0, now - self._ready),
        )
        behavior = service.config.behavior
        if self._told:  # going on after a pause
            self._hush()
            self._publish(service._recording_state())
            return
        if active.mode != "meeting" and (
            behavior.sound_cues or (behavior.spoken_cues and not active.spoken_prompt)
        ):
            # In order on one thread: the cue is heard before the speakers go quiet.
            service.speakers.play("start")
        self._hush()
        self._publish(service._recording_state())
        self._notify(*self._said, urgency="low")

    def _hush(self) -> None:
        """Quiet other sound, as the user chose. Never for a meeting: the call is that sound."""

        chosen = self._service.config.behavior.other_sound
        if self._active.mode != "meeting" and chosen != hush.LEAVE:
            self._service.speakers.hush(chosen)

    def _slow(self) -> None:
        # Listing the microphones takes a moment, and the first sound mustn't wait for it.
        threading.Thread(target=self._name_it, name="talkies-slow-microphone", daemon=True).start()

    def _name_it(self) -> None:
        try:
            devices = input_devices()
        except Exception:  # noqa: BLE001 - without a list it is "the microphone"
            LOG.debug("Listing the microphones failed", exc_info=True)
            return
        # Not for a meeting: its recorder also has the call, which mustn't be cut. Nor with a part
        # recorded already: the file begins again with another microphone.
        change = self._active.mode != "meeting" and self._kept is None
        other = builtin_microphone(devices) if change else None

        def say() -> None:
            self._name = _label(devices, self._microphone)
            if other is not None and other["value"] != self._microphone:
                self._instead = other
            LOG.info("The microphone is slow to open id=%s", self._active.capture_id)
            self._publish(self.pill(self._active.warning))

        self._opening.unless_heard(say)

    def _ended(self) -> bool:
        """Whether the microphone has failed before anything was heard, which can show only once
        the recording has started. A meeting still has its call to listen to."""

        endings = self._service._input_endings()[self._ended_before :]
        failed = any(ending.get("input") == "microphone" for ending in endings)
        if not failed or self._active.mode == "meeting":
            return False
        threading.Thread(
            target=self._go_on_without, name="talkies-microphone-gone", daemon=True
        ).start()
        return True

    def _go_on_without(self) -> None:
        """As when it fails at once (daemon._start): the system's microphone takes the place of one
        that isn't connected. Otherwise the user is told, before saying more to nobody."""

        service, active, opening = self._service, self._active, self._opening
        refused = getattr(service.recorder, "refusal", None)  # no other would be allowed either
        gone = not refused and service._microphone_gone(self._microphone)
        with service._capture_lock:
            if service.active is not active or self._opening is not opening:
                return
            if active.pauses.since is not None or opening.sounding():
                return
            LOG.warning("The microphone didn't open id=%s", active.capture_id)
            self._failed = True
            if gone and self._kept is None:
                missing = self._microphone
                try:
                    self._begin_again(
                        DEFAULT_MICROPHONE,
                        lambda path, mode, _: service._record_with_default_microphone(
                            path, mode, missing
                        ),
                    )
                    return
                except AudioError as exc:
                    LOG.warning("Nor did the system's: %s", exc)
            opening.unless_heard(lambda: self._publish(self.pill()))
        if not refused:
            self._name_it()

    def use_builtin(self) -> dict[str, Any]:
        """Leave the microphone that hasn't opened for the computer's own. The one chosen in
        Settings stays chosen."""

        active = self._active
        if active.mode == "meeting":
            return {"ok": False, "error": "A meeting's microphone can't be changed"}
        other = self._instead or builtin_microphone(input_devices())
        if other is None or other["value"] == self._microphone:
            return {"ok": False, "error": "There is no other microphone to use"}
        self._opening.stop()
        if self._opening.sounding():  # it opened as the button was pressed
            if not self._opening.told:
                self._heard(self._opening.took or 0.0)
            return {"ok": False, "error": "The microphone has opened"}
        LOG.info("Recording id=%s with the built-in microphone instead", active.capture_id)
        first, start = self._microphone, self._service._start_recorder
        try:
            self._begin_again(other["value"], start, name=other["label"])
        except AudioError:
            self._begin_again(first, start, name=self._name)
            raise
        return self._service.status()

    def _begin_again(self, microphone: str, start: Callable[..., None], *, name: str = "") -> None:
        """The same recording, in the same file, which has nothing in it yet, with another
        microphone. Under the capture lock."""

        service, active = self._service, self._active
        self._opening.stop()
        service.recorder.abandon()
        if growing_wav(active).new():
            # Silence was written, and what reads along has read it. The file begins again, and
            # they would miss its first words: the whole of it is transcribed at the end.
            service._stop_words(active)
            if active.live is not None:
                active.live.cancel()
                active.live = None
        self._began = time.monotonic()
        self._instead, self._failed = None, True
        start(active.path, active.mode, microphone)
        self._microphone, self._name, self._failed = microphone, name, False
        active.endings_noticed = 0  # the recorder has none now
        if active.clock is not None:
            active.clock.restart()
        self._ready = time.monotonic()
        self._opening = self._watch(self._began)
        self.begin()


def _label(devices: list[dict[str, Any]], microphone: str) -> str:
    if microphone == DEFAULT_MICROPHONE:
        return ""
    return next((device["label"] for device in devices if device["value"] == microphone), "")


def last_word(service: TalkiesService, active: ActiveRecording) -> float:
    """Go on recording until the word being said is over; the seconds that took (edges). A key
    pressed again wants the next recording, and isn't kept waiting."""

    if active.hearing is not None and not active.hearing.opened:
        return 0.0
    if service._microphone_stopped():
        return 0.0  # no more of it comes
    keys = service.hotkeys
    took = edges.last_word(
        growing_wav(active), hurry=lambda: getattr(keys, "waiting", False) is True
    )
    return took or 0.0
