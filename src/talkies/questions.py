"""A coding agent's question, answered by voice: what is behind the MCP tool ask_user_by_voice.

An agent working in another window asks one short question. The pill shows it, and which agent
asked. The user holds the talk key and answers, or declines, and what they said is the tool's
result: nothing is pasted, and Return is never pressed. It is off until the user turns it on
(``behavior.mcp_ask_by_voice``), and Talkies never opens the microphone for it: a question only
changes where the next dictation the user starts themselves goes.

``Questions`` holds the one question there can be at a time, and never waits: the MCP server
(mcp.py) puts a question here and then asks after it twice a second. Those calls are also how
Talkies knows somebody still wants the answer. When they stop (the agent was closed, or its turn
was stopped) the question goes away by itself, so the talk key is never left pointing at an
agent that has gone.

    waiting ──talk key──▶ answering ──words──▶ answered
       │                      └──cancelled, nothing heard, taken back──▶ no answer
       └──declined, out of time, the agent went, a meeting began──▶ no answer

Four places use it: ``TalkiesService.start`` takes the question the new dictation answers,
``finishing.deliver`` hands the words over, ``TalkiesService.stop`` ends a question whose
recording had none, and the pill and Esc decline.
"""

from __future__ import annotations

import logging
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from .platform import IS_MACOS

if TYPE_CHECKING:
    from .cleanup import CleanupProfile
    from .daemon import TalkiesService

LOG = logging.getLogger("talkies.questions")

QUESTION_CHARS = 200  # what the pill can show in full, and a person reads at a glance
NAME_CHARS = 40  # of the agent's name, and its folder's
# A key pressed as the question appears was meant for something else: an ordinary dictation, or
# Esc in the app in front.
READ_SECONDS = 1.0
LOST_SECONDS = 6.0  # not asked after for this long: nobody is waiting any more
KEPT_SECONDS = 600.0  # an answer that came after its agent had to stop waiting

WAITING, ANSWERING, ANSWERED, NO_ANSWER = "waiting", "answering", "answered", "no_answer"

# Why there is no answer. The MCP server puts each in words for the agent.
DECLINED = "declined"
CANCELLED = "cancelled"  # the answer's recording was
NOTHING_HEARD = "nothing_heard"
TIMEOUT = "timeout"
RECORDING = "recording"  # a meeting or voice note: the talk key is not free
NO_MODEL = "no_model"
BUSY = "busy"  # another agent's question is up
WITHDRAWN = "withdrawn"  # the agent stopped waiting

# What a question may replace on the pill while nothing is recorded or typed: nothing, or the
# progress of a write-up going on by itself.
_GIVES_WAY = frozenset({"", "work", "live", "handsfree"})

COMMANDS = frozenset({"ask_by_voice", "voice_answer", "decline_question"})
ASK_OFF = (
    "The user hasn't let assistants ask questions by voice. They can turn on Settings › "
    "Advanced › “Lets AI assistants ask you a question by voice”."
)


@dataclass(slots=True, eq=False)
class Question:
    number: int
    text: str
    agent: str  # as the pill names it: "Claude Code"
    place: str  # the folder it works in, as several may be at work: "webshop"
    asker: str  # who may ask after it: one MCP server's process
    asked_after: float  # when its asker last did (monotonic)
    state: str = WAITING
    reason: str = ""  # one of the reasons above, when there is no answer
    answer: str = ""
    shown_at: float | None = None  # when the pill last put it up
    left: bool = False  # its asker ran out of time and comes back for the answer
    ended_at: float = 0.0

    @property
    def open(self) -> bool:
        return self.state in {WAITING, ANSWERING}

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "id": self.number,
            "state": self.state,
            "reason": self.reason or None,
            "answer": self.answer if self.state == ANSWERED else None,
        }


class Questions:
    """The question waiting for the user, if there is one. Called from the socket's thread, the
    talk key's and the pill's."""

    def __init__(
        self,
        service: TalkiesService,
        *,
        publish: Callable[[dict[str, Any]], None],
        notify: Callable[..., None],
        on_pill: Callable[[], str],
        pill_running: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._service = service
        self._publish = publish
        self._notify = notify
        self._on_pill = on_pill  # the kind of state the pill shows now, "" for none
        self._pill_running = pill_running
        self._clock = clock
        self._lock = threading.RLock()
        self._current: Question | None = None
        self._ended: dict[int, Question] = {}  # until their asker has read how they ended
        self._numbers = 0
        self._ticked = clock()

    # ---- the agent's side ----------------------------------------------------------------------

    def handle(self, command: str, request: dict[str, Any]) -> dict[str, Any]:
        """One request on the socket. Returns at once: the socket serves one client at a time."""

        if command == "decline_question":
            return {"ok": self.decline()}
        if self._service.config.behavior.mcp_ask_by_voice is not True:
            # Turned off while a question was up, too. A quoted "false" is not true.
            self._end_current(WITHDRAWN)
            return {"ok": False, "error": ASK_OFF}
        if command == "ask_by_voice":
            text = plain(request.get("question"))
            if not text:
                return {"ok": False, "error": "The question is empty"}
            return self.ask(
                text,
                plain(request.get("agent"), NAME_CHARS) or "An assistant",
                str(request.get("asker") or ""),
                place=plain(request.get("place"), NAME_CHARS),
            )
        try:
            number = int(request.get("id") or 0)
        except (TypeError, ValueError):
            number = 0
        return self.ask_after(
            number,
            leaving=request.get("leaving") is True,
            withdraw=request.get("withdraw") is True,
        )

    def ask(self, text: str, agent: str, asker: str, *, place: str = "") -> dict[str, Any]:
        """Put a question to the user. The same one again from the same agent is the one it asked
        before, so an answer given just after it ran out of time isn't lost."""

        with self._lock:
            now = self._clock()
            self.tick()
            for question in (self._current, *self._ended.values()):
                if question and (question.text, question.asker) == (text, asker):
                    question.left, question.asked_after = False, now
                    return self._told(question)
            if self._current is not None:
                return self._refused(BUSY)
            if self._recording_long():
                return self._refused(RECORDING)
            if not self._service.model_ready():
                return self._refused(NO_MODEL)
            self._numbers += 1
            self._current = Question(self._numbers, text, agent, place, asker, now)
            LOG.info("Question %d asked by %s (%d characters)", self._numbers, agent, len(text))
            self._show()
            return self._current.as_dict()

    def ask_after(
        self, number: int, *, leaving: bool = False, withdraw: bool = False
    ) -> dict[str, Any]:
        """How a question stands. ``leaving``: its agent can wait no longer; a question nobody
        has begun to answer ends there, and one being answered is kept for when it asks again.
        ``withdraw``: the agent no longer wants it."""

        with self._lock:
            question = self._current
            if question is None or question.number != number:
                question = self._ended.get(number)
            if question is None:  # Talkies restarted, or it was given up long ago
                return self._refused(WITHDRAWN)
            question.asked_after = self._clock()
            if withdraw and question.open:
                self._end(question, WITHDRAWN)
            elif question.state == WAITING:
                if self._recording_long():
                    self._end(question, RECORDING)
                elif leaving:
                    self._end(question, TIMEOUT)
                else:
                    self._show()  # again, if something else took the pill meanwhile
            elif question.state == ANSWERING and leaving:
                question.left = True
            return self._told(question)

    def _told(self, question: Question) -> dict[str, Any]:
        """The state for its asker, which has then heard how it ended."""

        if not question.open:
            self._ended.pop(question.number, None)
        return question.as_dict()

    def _refused(self, reason: str) -> dict[str, Any]:
        return {"ok": True, "id": None, "state": NO_ANSWER, "reason": reason, "answer": None}

    def tick(self) -> None:
        """About once a second, from the service's loop: let go of what nobody waits for."""

        with self._lock:
            now = self._clock()
            # The loop also answers the socket. While it was busy with one request nobody could
            # ask after a question, and that is not the agent's silence.
            stalled = max(0.0, now - self._ticked - 1.5)
            self._ticked = now
            question = self._current
            if question is not None and not question.left:
                question.asked_after = min(now, question.asked_after + stalled)
                if now - question.asked_after > LOST_SECONDS:
                    self._end(question, WITHDRAWN)
            for ended in list(self._ended.values()):
                if now - ended.ended_at > KEPT_SECONDS:
                    del self._ended[ended.number]

    # ---- the user's side -----------------------------------------------------------------------

    @property
    def waiting(self) -> bool:
        """Whether a question is open: the service mustn't restart itself under it."""

        return self._current is not None

    def up(self) -> bool:
        """Whether the user is looking at a question, and has been long enough to have read who
        is asking: the talk key answers it and Esc declines it. Never waits for ``_lock``, as
        the Mac's event tap asks this about every Esc pressed anywhere."""

        question = self._current
        if question is None or question.state != WAITING or question.shown_at is None:
            return False
        if self._clock() - question.shown_at < READ_SECONDS:
            return False
        # Something else may have taken the pill since. Without a pill it was a notification.
        kind = self._on_pill()
        return kind == "question" or (not kind and not self._pill_running())

    def take(self) -> Question | None:
        """The question a dictation starting now answers, if any."""

        with self._lock:
            question = self._current
            if question is None or not self.up():
                return None
            question.state = ANSWERING
            return question

    def release(self, question: Question | None) -> None:
        """The recording became something else (a voice note): the question waits again."""

        with self._lock:
            if question is not None and question.state == ANSWERING:
                question.state, question.shown_at = WAITING, None

    def answer(self, question: Question, words: str) -> dict[str, Any]:
        """The words answer the question. Returns what History keeps beside them; ``given`` is
        false when the agent had stopped waiting."""

        with self._lock:
            given = question.state == ANSWERING
            if given:
                question.answer = words
                self._end(question, "")
        return {
            "answered_question": {
                "agent": question.agent,
                "question": question.text,
                "given": given,
            }
        }

    def settle(self, question: Question | None, *, cancelled: bool) -> None:
        """Its recording is over. Whatever way that was, a question without an answer by now
        gets none, so the agent is never left waiting."""

        with self._lock:
            if question is not None and question.state == ANSWERING:
                self._end(question, CANCELLED if cancelled else NOTHING_HEARD)

    def decline(self) -> bool:
        """Esc, or Decline on the pill; whether there was a question to decline."""

        with self._lock:
            question = self._current
            if question is None or question.state != WAITING:
                return False
            self._end(question, DECLINED)
            return True

    # ---- both ----------------------------------------------------------------------------------

    def _end_current(self, reason: str) -> None:
        with self._lock:
            if self._current is not None:
                self._end(self._current, reason)

    def _end(self, question: Question, reason: str) -> None:
        was = question.state
        question.state = NO_ANSWER if reason else ANSWERED
        question.reason, question.ended_at = reason, self._clock()
        if question is self._current:
            self._current = None
        self._ended[question.number] = question
        LOG.info("Question %d: %s", question.number, reason or ANSWERED)
        if reason == DECLINED:
            self._publish({"kind": "quiet", "message": "Declined"})
        elif was == WAITING and self._on_pill() == "question":
            self._publish({"status": "hidden"})

    def _recording_long(self) -> bool:
        active = self._service.active
        return active is not None and active.mode in {"meeting", "note"}

    def _show(self) -> None:
        """Put the question on the pill once nothing else is there: a dictation under way, or
        its result, isn't interrupted."""

        question = self._current
        if question is None or question.state != WAITING or not self._service.idle:
            return
        running = self._pill_running()
        if running and self._on_pill() not in _GIVES_WAY:
            return  # it is up, or a result is that hides by itself in a moment
        if not running and question.shown_at is not None:
            return
        self._publish(card(question, self._how()))
        if not running:
            self._notify(asks(question), question.text, urgency="normal")
        question.shown_at = self._clock()

    def _how(self) -> str:
        return how_to_answer(
            self._service.config.behavior.hold_key,
            listening=self._service.hotkeys is not None,
        )


_CUT = "…"
# Invisible, but part of how words are written in Persian and many Indian scripts, and in emoji.
_JOINERS = "\u200c\u200d"


def plain(text: Any, limit: int = QUESTION_CHARS) -> str:
    """An agent's text as it may be shown: one line, cut at a word to ``limit`` characters.

    The words may come from something the agent read, so what would make them look other than
    they are is left out: control characters, and the invisible ones that turn text around or
    hide in it. "" when nothing is left to see."""

    spaced = " ".join(str(text or "").split())
    kept = (char for char in spaced if char in _JOINERS or unicodedata.category(char)[0] != "C")
    line = " ".join("".join(kept).split())
    if not any(char not in _JOINERS for char in line):
        return ""
    if len(line) <= limit:
        return line
    start = line[: limit - len(_CUT)]
    word = start.rfind(" ")
    if word > limit // 2 and line[len(start)] != " ":
        start = start[:word]
    return start.rstrip() + _CUT


def asks(question: Question) -> str:
    return f"{question.agent} asks" + (f" ({question.place})" if question.place else "")


def card(question: Question, how: str) -> dict[str, Any]:
    """The overlay state that shows a question (question_card.py draws it)."""

    return {
        "kind": "question",
        "message": question.text,
        "detail": asks(question),
        "hint": how,
        "action": "decline_question",
    }


def how_to_answer(hold_key: str | None, *, listening: bool, mac: bool = IS_MACOS) -> str:
    """The line under a question. Linux never takes Esc from the app in front, so there it is
    the Decline button alone."""

    if not listening:
        return "Start a dictation to answer"
    if mac:
        from .macos_app import key_label

        return f"Hold {key_label(hold_key)} to answer, Esc to decline"
    from .linux_tray import linux_key_label

    return f"Hold {linux_key_label(hold_key)} to answer"


def outcome(question: Question) -> dict[str, Any]:
    """What the pill says once an answer has been spoken."""

    if question.state == ANSWERED:
        return {"kind": "done", "message": f"Answered {question.agent}"}
    return {
        "kind": "quiet",
        "message": f"{question.agent} stopped waiting",
        "detail": "Saved in history",
    }


def answer_profile(profile: CleanupProfile) -> CleanupProfile:
    """An answer is cleaned as a dictation is, but every word of it is the answer: "press enter"
    and "delete that" are no commands here, and no app's style or instruction applies, as it
    goes to none."""

    return replace(
        profile,
        spoken_edits=False,
        press_enter_command=False,
        polish=False,
        styles=None,
        transforms={},
    )
