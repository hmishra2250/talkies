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

A question may offer up to four options to choose from. The card numbers them, and one is chosen
by its digit, by a click, or by saying its number or its words. Anything else that is said is the
answer as it was said: Talkies never takes "yes" for one of the options.

    waiting ──talk key──▶ answering ──words──▶ answered
       │                      └──cancelled, nothing heard, taken back──▶ no answer
       └──declined, out of time, the agent went, a meeting began──▶ no answer

       └──a digit, or a click on an option──▶ answered

Four places use it: ``TalkiesService.start`` takes the question the new dictation answers,
``finishing.deliver`` hands the words over, ``TalkiesService.stop`` ends a question whose
recording had none, and the pill and Esc decline.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from . import outbound
from .fold import fold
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
MAX_OPTIONS = 4
OPTION_CHARS = 40  # one line of the card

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

CHOOSE = {f"answer_{number}": number for number in range(1, MAX_OPTIONS + 1)}
COMMANDS = frozenset({"ask_by_voice", "voice_answer", "decline_question", *CHOOSE})
ASK_OFF = (
    "The user hasn't let assistants ask questions by voice. They can turn on Settings › "
    "Connections › “Lets AI assistants ask you a question by voice”."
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
    options: tuple[str, ...] = ()
    answer: str = ""
    option: int = 0  # the one chosen, from 1; 0: they answered in their own words
    spoken: bool = True  # else it was chosen by its key, or by a click
    words_missing: bool = False  # of the answer, maybe: the microphone went as it was spoken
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
            **({"option": self.option} if self.option and self.state == ANSWERED else {}),
            **({} if self.spoken else {"pressed": True}),
            **({"words_missing": True} if self.words_missing else {}),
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
        if command in CHOOSE:
            return {"ok": self.choose(CHOOSE[command])}
        if self._service.config.behavior.mcp_ask_by_voice is not True:
            # Turned off while a question was up, too. A quoted "false" is not true.
            self._end_current(WITHDRAWN)
            return {"ok": False, "error": ASK_OFF}
        if command == "ask_by_voice":
            text = " ".join(str(request.get("question") or "").split())
            if not text or len(text) > QUESTION_CHARS:
                return {"ok": False, "error": f"A question is 1 to {QUESTION_CHARS} characters"}
            try:
                offered = options(request.get("options"))
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            return self.ask(
                text,
                _short(request.get("agent")) or "An assistant",
                str(request.get("asker") or ""),
                place=_short(request.get("place")),
                offered=offered,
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

    def ask(
        self,
        text: str,
        agent: str,
        asker: str,
        *,
        place: str = "",
        offered: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Put a question to the user. The same one again from the same agent is the one it asked
        before, so an answer given just after it ran out of time isn't lost."""

        with self._lock:
            now = self._clock()
            self.tick()
            for question in (self._current, *self._ended.values()):
                same = question and (question.text, question.asker) == (text, asker)
                if question and same and question.options == offered:
                    question.left, question.asked_after = False, now
                    return self._told(question)
            if self._current is not None:
                return self._refused(BUSY)
            if self._recording_long():
                return self._refused(RECORDING)
            if not self._service.model_ready():
                return self._refused(NO_MODEL)
            self._numbers += 1
            self._current = Question(self._numbers, text, agent, place, asker, now, options=offered)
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
        """Whether a question is open: the speech model stays loaded for its answer."""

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

    def offers(self) -> int:
        """How many options the question on the card has to choose from now: as many digits are
        answers to it, for as long. Takes no lock, as ``up``."""

        question = self._current
        return len(question.options) if question is not None and self.up() else 0

    def choose(self, number: int) -> bool:
        """An option by its key, or by a click on it; whether there was one to choose."""

        with self._lock:
            question = self._current
            if question is None or not 1 <= number <= self.offers():
                return False
            question.option, question.spoken = number, False
            question.state = ANSWERING
            self.answer(question, question.options[number - 1])
            self._publish(outcome(question))
            return question.state == ANSWERED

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

    def answer(
        self, question: Question, words: str, *, words_missing: bool = False
    ) -> dict[str, Any]:
        """The words answer the question. Returns what History keeps beside them; ``given`` is
        false when the agent had stopped waiting. ``words_missing``: the agent is told that some
        may be, or it would act on half an answer."""

        with self._lock:
            given = question.state == ANSWERING
            off = self._service.config.behavior.mcp_ask_by_voice is not True
            if given and (off or outbound.never()):
                given = False  # turned off since it was asked: the words stay in History
                self._end(question, WITHDRAWN)
            if given:
                question.option = question.option or option_said(words, question.options)
                if question.option:
                    words = question.options[question.option - 1]
                question.answer, question.words_missing = words, words_missing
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
        self._publish(card(question, self._how(len(question.options))))
        if not running:
            self._notify(asks(question), question.text, urgency="normal")
        question.shown_at = self._clock()

    def _how(self, offered: int) -> str:
        return how_to_answer(
            self._service.config.behavior.hold_key,
            offered=offered,
            listening=self._service.hotkeys is not None,
        )


def _short(name: Any) -> str:
    return " ".join(str(name or "").split())[:NAME_CHARS]


def options(given: Any) -> tuple[str, ...]:
    """The options an agent offers, as the card shows them; ValueError when it can't."""

    if given is None or given == []:
        return ()
    if not isinstance(given, list) or not all(isinstance(one, str) for one in given):
        raise ValueError("options is a list of texts")
    found = tuple(" ".join(one.split()) for one in given)
    if not 2 <= len(found) <= MAX_OPTIONS:
        raise ValueError(f"A question offers 2 to {MAX_OPTIONS} options, or none")
    if not all(1 <= len(one) <= OPTION_CHARS for one in found):
        raise ValueError(f"An option is 1 to {OPTION_CHARS} characters")
    if len({_bare(one) for one in found}) < len(found):
        raise ValueError("Two options are the same")
    return found


_PLACES = {
    **{"1": 1, "one": 1, "2": 2, "two": 2, "to": 2, "too": 2},  # "two", as it can be heard
    **{"3": 3, "three": 3, "4": 4, "four": 4},
}
_ORDER = {
    **{"first": 1, "1st": 1, "second": 2, "2nd": 2},
    **{"third": 3, "3rd": 3, "fourth": 4, "4th": 4},
}
_COUNTS = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|hundred)\b"
)


def _bare(words: str) -> str:
    """Words as they are compared: no capitals, and no punctuation around a word. "C++" and "C#"
    stay two things, as do two Hindi words that differ in a vowel sign."""

    apart = re.sub(r"(?<=\w)-(?=\w)", " ", fold(words))
    return " ".join(filter(None, (word.strip(".,!?;:…।\"'“”‘’()") for word in apart.split())))


def option_said(words: str, offered: tuple[str, ...]) -> int:
    """The option ``words`` choose, from 1, when they are its own words or its number and nothing
    more; 0 for anything else, which the agent gets as it was said. Where the options are
    numbers themselves ("3", "5", "10"), "three" is never the third."""

    said = _bare(words)
    bare = [_bare(option) for option in offered]
    if said in bare:
        return bare.index(said) + 1
    number = 0
    if found := re.fullmatch(r"(?:the )?(\w+)(?: (?:one|option))?", said):
        number = _ORDER.get(found[1], 0)
    if not number and (found := re.fullmatch(r"option (\w+)", said)):
        number = _PLACES.get(found[1], 0)
    if not number and not any(_COUNTS.search(option) for option in bare):
        number = _PLACES.get(said.removeprefix("number "), 0)
    return number if number <= len(offered) else 0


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
        **({"options": list(question.options)} if question.options else {}),
    }


def how_to_answer(
    hold_key: str | None, *, listening: bool, offered: int = 0, mac: bool = IS_MACOS
) -> str:
    """The line under a question. Linux never takes Esc or a digit from the app in front, so
    there it is the Decline button alone, and a click for an option."""

    if not listening:
        return "Click one to answer" if offered else "Start a dictation to answer"
    if mac:
        from .macos_app import key_label

        key = key_label(hold_key)
        if offered:
            return f"1 to {offered}, or hold {key} to say it, Esc to decline"
        return f"Hold {key} to answer, Esc to decline"
    from .linux_tray import linux_key_label

    key = linux_key_label(hold_key)
    return f"Click one, or hold {key} to say it" if offered else f"Hold {key} to answer"


def outcome(question: Question) -> dict[str, Any]:
    """What the pill says once an answer has been spoken."""

    if question.state == ANSWERED:
        missing = {"detail": "Words may be missing"} if question.words_missing else {}
        what = f"“{question.answer}”" if question.option else question.agent
        return {"kind": "done", "message": f"Answered {what}", **missing}
    return {
        "kind": "quiet",
        "message": f"{question.agent} stopped waiting",
        **({"detail": "Saved in history"} if question.spoken else {}),
    }


def answer_profile(profile: CleanupProfile) -> CleanupProfile:
    """An answer is cleaned as a dictation is, but every word of it is the answer: "press enter"
    and "delete that" are no commands here, and no app's style or instruction applies, as it
    goes to none. Nor does its mode's own: an agent gets the user's words, not a model's."""

    return replace(
        profile,
        spoken_edits=False,
        press_enter_command=False,
        polish=False,
        styles=None,
        transforms={},
        rewrite=None,
    )
