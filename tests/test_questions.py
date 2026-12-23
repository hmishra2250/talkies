"""A coding agent's question, answered by voice (questions.py): how it is shown, which recording
answers it, every way it can end without an answer, and that an answer is never pasted."""

from __future__ import annotations

import json
import sqlite3

import pytest
from test_service import EmptyRecorder, SilentTranscriber, service

from talkies import questions
from talkies.config import Config
from talkies.injector import InjectionError
from talkies.overlay import _normalise_state

ASK = {
    "command": "ask_by_voice",
    "question": "Rename the column, or keep both?",
    "agent": "Claude Code",
    "place": "webshop",
    "asker": "claude-code:1",
}


class Pill:
    """What the pill shows, as the daemon publishes to it, on a clock the test moves."""

    def __init__(self) -> None:
        self.states: list[dict] = []
        self.now = 100.0
        self.at = 0.0
        self.running = True

    def publish(self, state) -> None:
        self.states.append(_normalise_state(state))
        self.at = self.now

    def kind(self) -> str:
        if not self.running or not self.states or self.states[-1]["status"] == "hidden":
            return ""
        hides = self.states[-1]["auto_hide_ms"] / 1000
        return "" if hides and self.now - self.at >= hides else self.states[-1]["kind"]

    def messages(self) -> list[str]:
        return [state["message"] for state in self.states]


@pytest.fixture
def pill() -> Pill:
    return Pill()


@pytest.fixture
def notices() -> list[tuple]:
    return []


@pytest.fixture
def talkies(tmp_path, monkeypatch, pill, notices):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.mcp_ask_by_voice = True
    monkeypatch.setattr(instance, "model_ready", lambda: True)
    monkeypatch.setattr("talkies.daemon.publish", pill.publish)
    monkeypatch.setattr("talkies.daemon.notify", lambda *text, **_how: notices.append(text))
    instance.questions._on_pill = pill.kind
    instance.questions._pill_running = lambda: pill.running
    instance.questions._clock = lambda: pill.now
    instance.questions._ticked = pill.now
    return instance


def ask(talkies, **changes) -> dict:
    return talkies.handle({**ASK, **changes})


def after(talkies, asked: dict, **changes) -> dict:
    return talkies.handle({"command": "voice_answer", "id": asked["id"], **changes})


def read(talkies, pill, **changes) -> dict:
    """Ask, and give the user the moment it takes to see it."""

    asked = ask(talkies, **changes)
    assert asked["state"] == "waiting"
    pill.now += 2
    return asked


def dictate(talkies, *said: str, end: str = "stop", **start) -> dict:
    if said:
        talkies.transcriber.transcribe = lambda _path: (said[0], {"model": "fake"})
    talkies.handle({"command": "start", "mode": "dictation", **start})
    return talkies.handle({"command": end})


def last_row(talkies) -> tuple[dict, dict]:
    row = talkies.store.recent(limit=1)[0]
    return row, json.loads(row["metadata_json"])


# ---- off until allowed -----------------------------------------------------------------------


def test_asking_is_off_until_the_user_allows_it(talkies, pill) -> None:
    assert Config().behavior.mcp_ask_by_voice is False
    for value in (False, "true", 1):  # only a real true
        talkies.config.behavior.mcp_ask_by_voice = value
        refused = ask(talkies)
        assert refused["ok"] is False and "Settings" in refused["error"]
    assert pill.states == []


def test_turning_it_off_takes_a_question_down(talkies, pill) -> None:
    asked = read(talkies, pill)
    talkies.config.behavior.mcp_ask_by_voice = False
    assert after(talkies, asked)["ok"] is False
    assert pill.kind() == "" and not talkies.questions.waiting


@pytest.mark.parametrize("question", ["", "   ", None, "x" * (questions.QUESTION_CHARS + 1)])
def test_a_question_too_long_to_read_at_a_glance_is_refused(talkies, question) -> None:
    assert ask(talkies, question=question)["ok"] is False


# ---- shown, answered -------------------------------------------------------------------------


def test_the_pill_shows_the_question_and_who_asks(talkies, pill) -> None:
    asked = ask(talkies)
    assert asked["state"] == "waiting" and asked["answer"] is None
    card = pill.states[-1]
    assert card["kind"] == "question" and card["message"] == ASK["question"]
    assert card["detail"] == "Claude Code asks (webshop)"
    assert card["action"] == "decline_question" and card["auto_hide_ms"] == 0
    assert "answer" in card["hint"]
    after(talkies, asked)
    assert len(pill.states) == 1  # up already: not drawn again at every look
    assert talkies.active is None  # and nothing is listening


def test_the_next_dictation_is_the_answer_and_nothing_is_pasted(talkies, pill, monkeypatch) -> None:
    monkeypatch.setattr(talkies.injector, "inject", lambda *_a, **_k: pytest.fail("pasted"))
    monkeypatch.setattr(talkies.injector, "press_return", lambda *_a: pytest.fail("Return"))
    monkeypatch.setattr(talkies.shadow, "submit", lambda *_a, **_k: pytest.fail("shadow"))
    talkies._typed = before = object()  # what "delete that" would still change
    asked = read(talkies, pill)
    talkies.transcriber.transcribe = lambda _path: ("Keep both, press enter", {"model": "fake"})
    talkies.handle({"command": "start", "mode": "dictation"})
    assert pill.states[-1]["message"] == "Answering Claude Code"
    assert after(talkies, asked)["state"] == "answering"
    finished = talkies.handle({"command": "stop"})

    heard = after(talkies, asked)
    # Every word is the answer: "press enter" isn't a command here.
    assert heard["state"] == "answered" and heard["answer"] == "Keep both, press enter"
    assert finished["ok"] and finished["status"] == "saved" and finished["error"] is None
    assert pill.states[-1]["message"] == "Answered Claude Code"
    assert talkies._typed is before and talkies._last_paste is None
    row, metadata = last_row(talkies)
    assert row["text"] == "Keep both, press enter" and row["app_name"] is None
    assert metadata["answered_question"] == {
        "agent": "Claude Code",
        "question": ASK["question"],
        "given": True,
    }


def test_a_dictation_without_a_question_is_pasted_as_ever(talkies, pill) -> None:
    asked = read(talkies, pill)
    dictate(talkies, "both")
    assert after(talkies, asked)["answer"] == "both"
    assert dictate(talkies, "hello there")["status"] == "pasted"
    assert talkies.injector.value == "hello there"


def test_an_answer_is_cleaned_but_never_rewritten(talkies, pill, monkeypatch) -> None:
    talkies.config.transforms["*"] = "Make it formal"
    talkies.config.behavior.remove_fillers = True
    monkeypatch.setattr(
        talkies, "_cloud_choice", lambda: pytest.fail("a model was asked to rewrite it")
    )
    asked = read(talkies, pill)
    dictate(talkies, "um keep both")
    assert after(talkies, asked)["answer"].casefold() == "keep both"


@pytest.mark.parametrize("how", ["default", "picked", "app"])
def test_no_modes_rewrite_touches_an_answer(talkies, pill, monkeypatch, how) -> None:
    """An answer has the default mode's cleanup and no mode's rewrite, and the mode picked for
    the next dictation is still picked after it."""

    monkeypatch.setattr(talkies, "_cloud_choice", lambda: pytest.fail("a model was asked"))
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Slack")
    talkies.config.modes = {
        "Formal": {
            "level": "exact",
            "instruction": "Make it formal",
            "apps": ["Slack"] if how == "app" else [],
        }
    }
    if how == "default":
        talkies.config.behavior.default_mode = "Formal"
    if how == "picked":
        talkies.handle({"command": "pick_mode", "name": "Formal"})
        pill.now += 60  # the pill has said so, and is free for the question
    talkies.config.behavior.remove_verbal_tics = True
    asked = read(talkies, pill)
    talkies.transcriber.transcribe = lambda _path: ("keep keep both", {"model": "fake"})
    talkies.handle({"command": "start", "mode": "dictation"})
    assert pill.states[-1]["message"] == "Answering Claude Code"
    talkies.handle({"command": "stop"})
    expected = "keep keep both" if how == "default" else "keep both"  # Formal cleans nothing
    assert after(talkies, asked)["answer"].casefold() == expected
    assert talkies.modes.picked == ("Formal" if how == "picked" else "")


@pytest.mark.parametrize("end", ["stop", "cancel"])
def test_a_mode_picked_before_a_question_is_for_the_dictation_after_it(talkies, pill, end) -> None:
    talkies.handle({"command": "pick_mode", "name": "Exact"})
    pill.now += 60
    asked = read(talkies, pill)
    dictate(talkies, "both", end=end)
    assert after(talkies, asked)["state"] == ("answered" if end == "stop" else "no_answer")
    assert talkies.modes.picked == "Exact"
    pill.now += 60
    dictate(talkies, "the the build is green")
    row, metadata = last_row(talkies)
    assert row["text"] == "the the build is green" and talkies.modes.picked == ""
    assert metadata["dictation_mode"] == {"name": "Exact", "why": "picked"}


# ---- no answer -------------------------------------------------------------------------------


def test_a_question_waits_again_when_its_answer_could_not_be_recorded(
    talkies, pill, monkeypatch
) -> None:
    asked = read(talkies, pill)
    with monkeypatch.context() as patch:
        patch.setattr(talkies.modes, "choose", lambda *_a, **_k: 1 / 0)
        assert not talkies.handle({"command": "start", "mode": "dictation"})["ok"]
    assert talkies.active is None and after(talkies, asked)["state"] == "waiting"
    pill.now += 10  # the pill has said that nothing was recorded
    assert after(talkies, asked)["state"] == "waiting" and pill.kind() == "question"
    pill.now += 2
    dictate(talkies, "Yes, do.")
    assert after(talkies, asked)["answer"] == "Yes, do."


def test_declining_from_the_pill_or_with_esc(talkies, pill) -> None:
    for command in ("decline_question", "cancel"):  # the pill and Esc; talkies cancel
        asked = read(talkies, pill)
        assert talkies.handle({"command": command})["ok"] is True
        heard = after(talkies, asked)
        assert (heard["state"], heard["reason"]) == ("no_answer", "declined")
        assert pill.states[-1]["message"] == "Declined"
        pill.now += 5
    assert talkies.handle({"command": "decline_question"}) == {"ok": False}


def test_a_cancelled_answer_is_no_answer(talkies, pill) -> None:
    asked = read(talkies, pill)
    dictate(talkies, "keep both", end="cancel")
    heard = after(talkies, asked)
    assert (heard["state"], heard["reason"]) == ("no_answer", "cancelled")
    assert heard["answer"] is None  # what was said before Esc isn't passed on


@pytest.mark.parametrize("said", ["", "Keep both. Never mind."])
def test_no_words_or_words_taken_back_are_no_answer(talkies, pill, said) -> None:
    talkies.config.behavior.backtrack = True
    asked = read(talkies, pill)
    dictate(talkies, said)
    heard = after(talkies, asked)
    assert (heard["state"], heard["reason"]) == ("no_answer", "nothing_heard")


def test_a_microphone_that_gave_nothing_or_a_model_that_failed_is_no_answer(talkies, pill) -> None:
    def fail(_path):
        raise RuntimeError("model failed")

    asked = read(talkies, pill)
    talkies.transcriber.transcribe = fail
    dictate(talkies)
    assert after(talkies, asked)["reason"] == "nothing_heard"

    pill.now += 10
    talkies.recorder = EmptyRecorder()
    asked = read(talkies, pill)
    dictate(talkies)
    assert after(talkies, asked)["reason"] == "nothing_heard"
    assert not talkies.questions.waiting


def test_an_answer_that_cannot_be_saved_ends_the_question(talkies, pill, monkeypatch) -> None:
    asked = read(talkies, pill)
    talkies.transcriber = SilentTranscriber()
    monkeypatch.setattr(talkies.store, "save", lambda **_row: 1 / 0)
    dictate(talkies)
    assert after(talkies, asked)["state"] == "no_answer"


@pytest.mark.parametrize("given", [True, False], ids=["given", "the agent had stopped waiting"])
def test_an_answer_not_in_history_says_whether_the_agent_got_it(
    talkies, pill, notices, monkeypatch, given
) -> None:
    def full(**_row):
        raise sqlite3.OperationalError("database or disk is full")

    copied: list[str] = []
    monkeypatch.setattr(
        talkies.injector, "inject", lambda text, *, paste=True, **_how: copied.append((text, paste))
    )
    asked = read(talkies, pill)

    def said(_path):
        talkies.config.behavior.mcp_ask_by_voice = given  # or turned off as it was said
        return "keep both", {"model": "fake"}

    talkies.transcriber.transcribe = said
    monkeypatch.setattr(talkies.store, "save", full)
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.handle({"command": "stop"})
    if given:
        assert after(talkies, asked)["answer"] == "keep both" and copied == []
        what = "Answered Claude Code. The disk is full"
    else:  # nothing else has the words
        assert copied == [("keep both", False)]
        what = "Claude Code stopped waiting. The disk is full. The words are on the clipboard"
    title, text, *_rest = notices[-1]
    assert title == "Not in History" and text.startswith(what)
    assert pill.states[-1]["detail"] == what.partition(".")[0]


def test_time_up_takes_the_question_down(talkies, pill) -> None:
    asked = read(talkies, pill)
    heard = after(talkies, asked, leaving=True)
    assert (heard["state"], heard["reason"]) == ("no_answer", "timeout")
    assert pill.kind() == ""
    # The talk key is an ordinary one again.
    assert dictate(talkies, "hello")["status"] == "pasted"


def test_an_answer_begun_as_time_ran_out_is_kept_for_the_same_question(talkies, pill) -> None:
    asked = read(talkies, pill)
    talkies.handle({"command": "start", "mode": "dictation"})
    assert after(talkies, asked, leaving=True)["state"] == "answering"
    pill.now += 60  # nobody asks after it, as the agent was told to come back
    talkies.questions.tick()
    talkies.transcriber.transcribe = lambda _path: ("keep both", {"model": "fake"})
    talkies.handle({"command": "stop"})
    assert ask(talkies, asker="codex:2")["id"] != asked["id"]  # another agent's is another question
    talkies.handle({"command": "decline_question"})
    again = ask(talkies)
    assert (again["state"], again["answer"]) == ("answered", "keep both")
    pill.now += 10
    assert ask(talkies)["state"] == "waiting"  # given once: asked anew, it is a new question


# ---- the agent goes --------------------------------------------------------------------------


def test_a_question_nobody_asks_after_goes_away(talkies, pill) -> None:
    asked = ask(talkies)
    for _ in range(8):
        pill.now += 1
        after(talkies, asked)
        talkies.questions.tick()
    assert pill.kind() == "question"
    for _ in range(8):
        pill.now += 1
        talkies.questions.tick()
    assert pill.kind() == "" and not talkies.questions.waiting
    assert dictate(talkies, "hello")["status"] == "pasted"


def test_a_busy_socket_is_not_an_agent_gone(talkies, pill) -> None:
    asked = ask(talkies)
    pill.now += 30  # one long request held the loop that would have heard the agent
    talkies.questions.tick()
    assert after(talkies, asked)["state"] == "waiting"


def test_words_for_an_agent_that_left_are_kept_and_not_pasted(talkies, pill) -> None:
    asked = read(talkies, pill)
    talkies.handle({"command": "start", "mode": "dictation"})
    after(talkies, asked, withdraw=True)
    talkies.handle({"command": "stop"})
    assert talkies.injector.value == ""
    assert pill.states[-1]["message"] == "Claude Code stopped waiting"
    row, metadata = last_row(talkies)
    assert row["text"] and metadata["answered_question"]["given"] is False


def test_an_unknown_question_is_over(talkies) -> None:
    for number in (7, None, "x"):
        heard = talkies.handle({"command": "voice_answer", "id": number})
        assert (heard["state"], heard["reason"]) == ("no_answer", "withdrawn")


# ---- which recording answers -----------------------------------------------------------------


def test_a_key_pressed_as_the_question_appears_is_an_ordinary_dictation(talkies, pill) -> None:
    asked = ask(talkies)
    pill.now += 0.3
    assert talkies.questions.up() is False  # nor does an Esc on its way decline it
    assert dictate(talkies, "hello")["status"] == "pasted"
    assert after(talkies, asked)["state"] == "waiting"


def test_the_question_comes_back_after_a_result_has_been_read(talkies, pill) -> None:
    asked = ask(talkies)
    dictate(talkies, "hello")  # at once: not the answer
    after(talkies, asked)
    assert pill.kind() == "done"  # "Pasted" isn't cut short
    assert talkies.questions.up() is False
    pill.now += 3
    after(talkies, asked)
    assert pill.kind() == "question"


@pytest.mark.parametrize("held", ["transform", "mode", "command"])
def test_a_transform_a_mode_or_a_command_does_not_answer(talkies, pill, held, monkeypatch) -> None:
    talkies.config.named_transforms["Formal"] = "Make it formal"
    asked = read(talkies, pill)
    request = {"command": "start", "mode": "dictation", "transform": "Formal"}
    if held == "mode":  # its shortcut held: a dictation in that mode, into the app in front
        request = {"command": "start", "mode": "dictation", "dictation_mode": "Exact"}
    if held == "command":
        request = {"command": "start", "mode": "command"}
        monkeypatch.setattr(talkies, "_edit_destination", lambda _target: None)
        monkeypatch.setattr(talkies, "_copy_where", lambda _where: "")
    talkies.handle(request)
    assert talkies.active.question is None
    assert after(talkies, asked)["state"] == "waiting"


def test_an_answer_turned_into_a_voice_note_leaves_the_question_waiting(talkies, pill) -> None:
    asked = read(talkies, pill)
    talkies.handle({"command": "start", "mode": "dictation"})
    talkies.handle({"command": "record_note", "source": "hotkey"})
    assert talkies.active.question is None
    # A note goes on until it is stopped, so the agent is told rather than kept waiting.
    heard = after(talkies, asked)
    assert (heard["state"], heard["reason"]) == ("no_answer", "recording")


@pytest.mark.parametrize("mode", ["meeting", "note"])
def test_a_meeting_or_note_being_recorded_is_not_interrupted(talkies, pill, mode) -> None:
    talkies.handle({"command": "start", "mode": mode})
    shown = len(pill.states)
    refused = ask(talkies)
    assert (refused["state"], refused["reason"]) == ("no_answer", "recording")
    assert len(pill.states) == shown and talkies.active.mode == mode


def test_a_question_waits_for_a_dictation_under_way(talkies, pill) -> None:
    talkies.handle({"command": "start", "mode": "dictation"})
    asked = ask(talkies)
    assert asked["state"] == "waiting" and pill.kind() == "live"
    assert talkies.handle({"command": "stop"})["status"] == "pasted"
    pill.now += 3
    after(talkies, asked)
    assert pill.kind() == "question"


def test_one_question_at_a_time(talkies, pill) -> None:
    asked = read(talkies, pill)
    other = ask(talkies, asker="codex:2", agent="Codex")
    assert (other["state"], other["reason"]) == ("no_answer", "busy")
    assert ask(talkies)["id"] == asked["id"]  # the same again is the same question
    assert pill.states[-1]["detail"].startswith("Claude Code")


def test_without_a_speech_model_the_user_is_not_asked(talkies, pill, monkeypatch) -> None:
    monkeypatch.setattr(talkies, "model_ready", lambda: False)
    assert ask(talkies)["reason"] == "no_model" and pill.states == []


def test_without_a_pill_the_question_is_a_notification(talkies, pill, notices) -> None:
    pill.running = False
    asked = read(talkies, pill)
    after(talkies, asked)
    assert notices == [("Claude Code asks (webshop)", ASK["question"])]
    dictate(talkies, "keep both")
    assert after(talkies, asked)["answer"] == "keep both"


def test_the_speech_model_stays_loaded_while_a_question_waits(talkies, pill) -> None:
    talkies.config.transcription.model_idle_timeout_seconds = 1
    talkies._last_model_activity = 0.0
    assert talkies.should_release_model(now=1e9) is True
    read(talkies, pill)
    assert talkies.should_release_model(now=1e9) is False


def test_a_paste_that_would_fail_does_not_matter_to_an_answer(talkies, pill, monkeypatch) -> None:
    def refuse(*_args, **_how):
        raise InjectionError("no access")

    monkeypatch.setattr(talkies.injector, "inject", refuse)
    asked = read(talkies, pill)
    dictate(talkies, "keep both")
    assert after(talkies, asked)["answer"] == "keep both"


def test_the_line_under_a_question_says_what_the_keys_do() -> None:
    mac = questions.how_to_answer("Fn", listening=True, mac=True)
    assert mac == "Hold fn to answer, Esc to decline"
    linux = questions.how_to_answer("Control_R", listening=True, mac=False)
    assert linux.startswith("Hold ") and "Esc" not in linux  # Linux never takes Esc from an app
    assert questions.how_to_answer("Fn", listening=False, mac=True) == "Start a dictation to answer"


def test_an_answer_is_never_held_or_sent_to_an_app_it_names(talkies, pill, monkeypatch) -> None:
    behavior = talkies.config.behavior
    behavior.paste_where, behavior.voice_routing, behavior.fit_cursor = "ask", True, True
    monkeypatch.setattr("talkies.apps.available", lambda: True)
    monkeypatch.setattr("talkies.apps.running", lambda: {"Slack": "88"})
    monkeypatch.setattr(talkies.injector, "inject", lambda *_a, **_k: pytest.fail("pasted"))
    asked = read(talkies, pill)
    done = dictate(talkies, "Type in Slack, not here")
    assert done["status"] != "held" and talkies._held is None
    assert after(talkies, asked)["answer"] == "Type in Slack, not here"


def test_a_question_waits_until_a_held_dictation_has_been_placed(talkies, pill) -> None:
    pill.publish({"kind": "held", "message": "“On my way”", "auto_hide_ms": 60_000})
    asked = ask(talkies)
    pill.now += 5
    after(talkies, asked)
    assert pill.kind() == "held" and not talkies.questions.up()


@pytest.mark.parametrize(("key", "value"), [("mcp_ask_by_voice", False), ("never_send", True)])
def test_turned_off_while_the_answer_is_transcribed_the_agent_gets_no_words(
    talkies, pill, key, value
) -> None:
    asked = read(talkies, pill)

    def transcribe(_path):
        assert talkies.handle({"command": "set_option", "key": key, "value": value})["ok"]
        return "Keep both", {"model": "fake"}

    talkies.transcriber.transcribe = transcribe
    dictate(talkies)
    assert "Keep both" not in json.dumps(after(talkies, asked))
    talkies.config.behavior.mcp_ask_by_voice = True  # on again: that answer is still not given
    answer = after(talkies, asked)
    assert answer["state"] == "no_answer" and "Keep both" not in json.dumps(answer)
    row, metadata = last_row(talkies)
    assert row["text"].startswith("Keep both")  # the user's own, in History
    assert metadata["answered_question"]["given"] is False


# ---- options to choose from ------------------------------------------------------------------

OPTIONS = ["Rename it", "Keep both columns", "Ask Priya"]


def test_the_card_numbers_the_options_and_a_digit_chooses_one(talkies, pill) -> None:
    asked = ask(talkies, options=OPTIONS)
    assert pill.states[-1]["options"] == OPTIONS
    how = questions.how_to_answer("Fn", listening=True, offered=3, mac=True)
    assert how == "1 to 3, or hold fn to say it, Esc to decline"
    assert "Click one" in questions.how_to_answer("Control_R", listening=True, offered=3, mac=False)
    assert talkies.questions.offers() == 0  # just shown: that digit was meant for something else
    assert talkies.handle({"command": "answer_2"}) == {"ok": False}
    pill.now += 2
    assert talkies.questions.offers() == 3
    assert talkies.handle({"command": "answer_4"}) == {"ok": False}
    assert talkies.handle({"command": "answer_2"}) == {"ok": True}
    assert pill.states[-1]["message"] == "Answered “Keep both columns”"
    assert talkies.questions.offers() == 0
    heard = after(talkies, asked)
    assert (heard["state"], heard["answer"], heard["option"]) == ("answered", OPTIONS[1], 2)
    assert heard["pressed"] is True
    assert talkies.active is None and talkies.store.recent(limit=1) == []  # nothing was said


def test_a_question_without_options_has_no_digits(talkies, pill) -> None:
    read(talkies, pill)
    assert talkies.questions.offers() == 0 and "options" not in pill.states[-1]
    assert talkies.handle({"command": "answer_1"}) == {"ok": False}
    assert talkies.questions.waiting


@pytest.mark.parametrize(
    ("said", "answer", "option"),
    [
        ("Keep both columns.", "Keep both columns", 2),
        ("Two.", "Keep both columns", 2),
        ("yes", "yes", None),  # to whichever: only what was said
        ("Keep both columns, but rename the old one", None, None),
    ],
)
def test_an_option_can_be_said(talkies, pill, said, answer, option) -> None:
    asked = read(talkies, pill, options=OPTIONS)
    done = dictate(talkies, said)
    heard = after(talkies, asked)
    assert heard["answer"] == (answer or said) and heard.get("option") == option
    assert "pressed" not in heard
    assert last_row(talkies)[0]["text"] == said  # History has the words as they were said
    assert done["ok"]


@pytest.mark.parametrize(
    ("said", "offered", "option"),
    [
        *((said, OPTIONS, 1) for said in ("1", "one", "The first one", "option one", "Number 1.")),
        *((said, OPTIONS, 3) for said in ("three", "third", "the third option", "ASK PRIYA!")),
        *((said, OPTIONS, 0) for said in ("four", "option 4", "", "...", "no", "one or two")),
        *((said, OPTIONS, 0) for said in ("rename", "the first one, but later", "both")),
        # Options that are numbers: "three" is what it says, and not the third.
        *(("three", offered, 0) for offered in (["5", "10", "15"], ["Ten retries", "Two", "None"])),
        *(("3", ["3", "5", "10"], 1), ("option three", ["3", "5", "10"], 3)),
        *(("ten", ["Three", "Five", "Ten"], 3), ("the second", ["3", "5"], 2)),
        *(("c++", ["C#", "C++"], 2), ("c", ["C#", "C++"], 0)),
        *(("हाँ", ["हों", "हाँ"], 2), ("का", ["की", "के"], 0)),
        ("opt in", ["Opt-in", "Opt-out"], 1),
    ],
)
def test_which_option_words_choose(said, offered, option) -> None:
    assert questions.option_said(said, tuple(offered)) == option


@pytest.mark.parametrize(
    "offered",
    [
        *("Keep both", ["Only one"], ["a", "b", "c", "d", "e"], ["a", ""], ["a", 7], {"a": "b"}),
        *(["Same", "same."], ["a", "x" * (questions.OPTION_CHARS + 1)]),
    ],
)
def test_options_that_make_no_choice_are_refused(talkies, pill, offered) -> None:
    refused = ask(talkies, options=offered)
    assert refused["ok"] is False and refused["error"] and pill.states == []


def test_other_options_make_another_question(talkies, pill) -> None:
    asked = ask(talkies, options=OPTIONS)
    assert ask(talkies, options=OPTIONS)["id"] == asked["id"]
    assert ask(talkies, options=OPTIONS[:2])["reason"] == "busy"


def test_a_digit_after_asking_was_turned_off_gives_nothing(talkies, pill) -> None:
    asked = read(talkies, pill, options=OPTIONS)
    talkies.config.behavior.mcp_ask_by_voice = False
    assert talkies.handle({"command": "answer_1"}) == {"ok": False}
    talkies.config.behavior.mcp_ask_by_voice = True
    heard = after(talkies, asked)
    assert heard["state"] == "no_answer" and heard["answer"] is None and "option" not in heard
