"""Modes in the service: which one a dictation gets as its key goes down, what History keeps of
it, picking one for the next, their shortcuts, and the window's page and the terminal's list."""

from __future__ import annotations

import json
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event
from urllib.error import HTTPError

import pytest
from test_dashboard import TOKEN, _read_json, _send_json
from test_rewrite_by_app import _model, _no_model_wanted
from test_service import EmptyRecorder, FailingTranscriber, FakeTranscriber, service
from test_web_app import NODE, run_page

from talkies import cli, modes, speech_model
from talkies.config import config_dir, load_config
from talkies.dashboard import start_dashboard
from talkies.project_folder import FrontProject
from talkies.project_terms import Name, Project
from talkies.service_modes import ServiceModes
from talkies.writeup import LocalModel, command_prompt

SAID = "Um, so we ship on Tuesday, no, Wednesday."
CLEAN = "So we ship on Wednesday."
EXACTLY = "So we ship on Tuesday, no, Wednesday."  # Exact's: every word but "um"


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: (SAID, {"model": "fake"})
    instance.app = "Notes"
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: instance.app)
    instance.states = []
    monkeypatch.setattr("talkies.daemon.publish", instance.states.append)
    return instance


def _start(instance, **request) -> dict:
    return instance.handle({"command": "start", "mode": "dictation", **request})


def _dictate(instance, app: str = "Notes", **request) -> dict:
    instance.app = app
    assert _start(instance, **request)["ok"]
    return instance.handle({"command": "stop"})


def _kept(instance, done: dict) -> dict | None:
    row = instance.store.get(done["transcript_id"])
    return json.loads(row["metadata_json"]).get("dictation_mode")


def _set(instance, name: str, **fields) -> dict:
    adding = modes.find(name, instance.modes.all()) is None
    return instance.handle(
        {"command": "set_mode", "name": name, "fields": fields, "adding": adding}
    )


# ---- which one ----------------------------------------------------------------------------


def test_nothing_changes_without_modes(talkies) -> None:
    for app in ("Notes", "Terminal", "Slack"):
        done = _dictate(talkies, app)
        assert done["text"] in {CLEAN, CLEAN.rstrip(".")}
        assert _kept(talkies, done) is None
    assert not any("Everyday" in str(state) for state in talkies.states)


def test_the_app_in_front_as_the_key_goes_down_decides(talkies) -> None:
    assert _set(talkies, "Exact", kinds=["code"])["ok"]
    talkies.app = "Terminal"
    _start(talkies)
    assert talkies.states[-1]["message"] == "Exact"  # the pill says which
    talkies.app = "Slack"  # changed while speaking
    done = talkies.handle({"command": "stop"})
    assert done["text"] == EXACTLY and talkies.injector.value == EXACTLY
    assert _kept(talkies, done) == {"name": "Exact", "why": "app"}
    assert _dictate(talkies, "Slack")["text"] != EXACTLY


def test_a_change_to_a_mode_does_not_reach_a_dictation_under_way(talkies) -> None:
    _set(talkies, "Raw", level="exact")
    _start(talkies, dictation_mode="raw")
    _set(talkies, "Raw", level="standard")
    assert talkies.handle({"command": "stop"})["text"] == EXACTLY


def test_a_pick_is_for_one_dictation(talkies) -> None:
    assert talkies.handle({"command": "pick_mode", "name": "exact"})["next"] == "Exact"
    assert talkies.states[-1] == {
        "kind": "quiet", "message": "Exact", "detail": "For your next dictation"
    }  # fmt: skip
    assert talkies.status()["next_mode"] == "Exact"
    first = _dictate(talkies)
    assert first["text"] == EXACTLY and _kept(talkies, first)["why"] == "picked"
    assert talkies.status()["next_mode"] == "" and _dictate(talkies)["text"] == CLEAN
    refused = talkies.handle({"command": "pick_mode", "name": "Nope"})
    assert refused == {"ok": False, "error": "No mode called Nope"}


def test_a_pick_outlives_a_dictation_that_came_to_nothing(talkies) -> None:
    talkies.handle({"command": "pick_mode", "name": "Exact"})
    _start(talkies)
    talkies.handle({"command": "cancel"})
    assert talkies.modes.picked == "Exact"
    recorder, talkies.recorder = talkies.recorder, EmptyRecorder()  # let go at once
    _start(talkies)
    talkies.handle({"command": "stop"})
    assert talkies.modes.picked == "Exact"
    talkies.recorder = recorder
    _start(talkies)
    talkies.handle(
        {"command": "record_note", "source": "hotkey"}
    )  # it became a voice note, which has no mode
    done = talkies.handle({"command": "stop"})
    assert _kept(talkies, done) is None and talkies.modes.picked == "Exact"
    _start(talkies)
    talkies.handle({"command": "pick_mode", "name": "Polished"})  # another, meanwhile
    talkies.handle({"command": "cancel"})
    assert talkies.modes.picked == "Polished"


def test_notes_and_meetings_have_no_mode(talkies) -> None:
    _set(talkies, "Exact", kinds=["code"])
    talkies.handle({"command": "set_option", "key": "default_mode", "value": "Exact"})
    talkies.app = "Terminal"
    talkies.handle({"command": "start", "mode": "note"})
    done = talkies.handle({"command": "stop"})
    assert done["text"] == CLEAN and _kept(talkies, done) is None
    refused = talkies.handle({"command": "start", "mode": "note", "dictation_mode": "Exact"})
    assert not refused["ok"] and "Only a dictation" in refused["error"]


def test_the_default_can_be_another_mode_and_goes_unsaid(talkies) -> None:
    saved = talkies.handle({"command": "set_option", "key": "default_mode", "value": "exact"})
    assert saved["value"] == "Exact" and load_config().behavior.default_mode == "Exact"
    _start(talkies)
    assert talkies.states[-1]["message"] != "Exact"
    done = talkies.handle({"command": "stop"})
    assert done["text"] == EXACTLY and _kept(talkies, done) == {"name": "Exact", "why": "default"}
    _start(talkies, dictation_mode="Everyday")
    assert talkies.states[-1]["message"] == "Everyday"
    assert talkies.handle({"command": "stop"})["text"] == CLEAN
    refused = talkies.handle({"command": "set_option", "key": "default_mode", "value": "Nope"})
    assert not refused["ok"] and "No mode called Nope" in refused["error"]


def test_exact_never_reads_the_window(talkies, monkeypatch) -> None:
    looked: list = []
    monkeypatch.setattr("talkies.daemon.context.capture", lambda *a, **_k: looked.append(a))
    _dictate(talkies, dictation_mode="Exact")
    assert looked == []
    _dictate(talkies)
    assert len(looked) == 1
    talkies.config.behavior.context_awareness = False  # which no mode turns on
    _dictate(talkies, dictation_mode="Polished")
    assert len(looked) == 1


# ---- rewriting ----------------------------------------------------------------------------


def test_a_modes_own_rewrite_comes_in_place_of_the_apps(talkies, monkeypatch) -> None:
    talkies.config.transforms = {"Slack": "Make it friendly"}
    _set(talkies, "Client email", level="polished", instruction="Write a short email")
    asked = _model(monkeypatch, "Dear client, Wednesday.")
    done = _dictate(talkies, "Slack", dictation_mode="Client email")
    assert done["text"] == "Dear client, Wednesday." and len(asked) == 1
    assert asked[0].startswith("Instruction: Write a short email\n")
    row = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])
    assert row["transform"]["kind"] == "mode" and row["transform"]["name"] == "Client email"

    _set(talkies, "Client email", instruction="Write a formal email")
    again = {"command": "transform_transcript", "transcript_id": done["transcript_id"]}
    assert talkies.handle({**again, "action": "retry"})["ok"]
    assert asked[-1].startswith("Instruction: Write a formal email\n")  # as it is now
    talkies.handle({"command": "remove_mode", "name": "Client email"})
    assert talkies.handle({**again, "action": "retry"})["ok"]
    assert asked[-1].startswith("Instruction: Write a formal email\n")  # or as it last was
    assert talkies.handle({**again, "action": "undo"})["ok"]
    assert talkies.store.get(done["transcript_id"])["text"].startswith("So we ship on Wednesday")


def test_an_instruction_too_long_is_not_used_and_says_so(talkies, monkeypatch, caplog) -> None:
    """From config.toml, where nothing refuses it: never half of it, and never in silence."""

    long = "Keep every name. " * 300
    talkies.config.modes = {"Long": {"level": "light", "instruction": long}}
    talkies.config.transforms = {"Slack": "Make it friendly"}
    with caplog.at_level("WARNING"):
        ServiceModes(talkies)
    assert "Mode Long: Its rewrite is 5,099 characters" in caplog.text
    assert "Keep every name" not in caplog.text
    asked = _model(monkeypatch, "We ship on Wednesday.")
    done = _dictate(talkies, "Slack", dictation_mode="Long")
    assert asked == [] and done["text"] and done["text"] != "We ship on Wednesday."
    assert talkies.states[-1]["detail"] == modes.TOO_LONG
    [shown] = [m for m in talkies.handle({"command": "modes"})["modes"] if m["name"] == "Long"]
    assert "until you shorten it" in shown["trouble"] and shown["model"] == ""
    assert shown["instruction"] == long.strip()
    # Shortened, it is used.
    _set(talkies, "Long", instruction="Keep\nevery name.")
    assert _dictate(talkies, "Slack", dictation_mode="Long")["text"] == "We ship on Wednesday."
    assert asked[-1].startswith("Instruction: Keep\nevery name.\n\n<dictation>\n")


def _said_of(instance, name: str) -> str:
    [shown] = [m for m in instance.handle({"command": "modes"})["modes"] if m["name"] == name]
    return shown["trouble"]


def test_a_writing_model_that_is_not_here_is_said_on_the_card(talkies, monkeypatch) -> None:
    asked = []

    def servers(url, model="", *, listed=False, timeout=None):
        asked.append(model)
        if model and model not in ("qwen3:8b", "llama3.2"):
            return None
        return LocalModel("Ollama", "http://127.0.0.1:11434/v1", model or "qwen3:8b")

    monkeypatch.setattr("talkies.daemon.find_model", servers)
    _set(talkies, "Tidy", instruction="Fix the grammar")
    assert _said_of(talkies, "Tidy") == "" and asked == []  # names none: nobody is asked
    _set(talkies, "Tidy", local_model="llama3.2")
    assert _said_of(talkies, "Tidy") == ""
    _set(talkies, "Tidy", local_model="lama3.2")
    assert _said_of(talkies, "Tidy") == (
        "No model on this computer is called lama3.2, so nothing is rewritten in this mode."
    )
    _set(talkies, "Tidy", local_model="gpt-oss:120b-cloud")
    assert "Ollama cloud model" in _said_of(talkies, "Tidy")
    # Nobody answers, so nobody can say: the card has its own words for that.
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    _set(talkies, "Tidy", local_model="lama3.2")
    assert _said_of(talkies, "Tidy") == ""
    # Edited by Claude Code or Codex, the name isn't used.
    monkeypatch.setattr("talkies.daemon.find_model", servers)
    monkeypatch.setattr(talkies, "_cloud_choice", lambda: (True, None))
    assert _said_of(talkies, "Tidy") == ""


def test_the_meeting_model_where_there_is_none_is_said_on_the_card(talkies, monkeypatch) -> None:
    _set(talkies, "Long ones", speech_source="meeting")
    talkies.config.transcription.meeting_model = ""
    assert _said_of(talkies, "Long ones") == (
        "Meetings have no speech model of their own, so this mode uses dictation’s."
    )
    talkies.config.transcription.meeting_model = "small"
    monkeypatch.setattr(speech_model, "on_disk", lambda _name: False)
    said = _said_of(talkies, "Long ones")
    assert said.endswith("isn’t downloaded, so this mode uses dictation’s speech model.")
    monkeypatch.setattr(speech_model, "on_disk", lambda _name: True)
    assert _said_of(talkies, "Long ones") == ""


def test_a_modes_rewrite_that_is_no_edit_is_held_back(talkies, monkeypatch) -> None:
    _set(talkies, "Tidy", level="light", instruction="Fix the grammar")
    _model(monkeypatch, "We ship on Friday the 14th.")
    done = _dictate(talkies, dictation_mode="Tidy")
    assert "Wednesday" in done["text"] and "14" not in done["text"]
    record = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])["transform"]
    assert record["proposed"] == "We ship on Friday the 14th." and record["guard"]


ASKS = "Answer my question in two sentences."  # nothing to compare the answer with
ANSWER = "On Friday the 14th, as Priya said."  # as an edit, it adds a day, a number and a name


def _rewrite(instance, done: dict) -> dict:
    return json.loads(instance.store.get(done["transcript_id"])["metadata_json"])["transform"]


def test_what_a_rewrite_writes_is_guessed_until_the_user_says(talkies, monkeypatch) -> None:
    asked = _model(monkeypatch, ANSWER)
    _set(talkies, "Ask", instruction=ASKS)
    done = _dictate(talkies, dictation_mode="Ask")
    assert done["text"] == ANSWER and _rewrite(talkies, done)["guessed"] == "new"
    assert "writes" not in _rewrite(talkies, done)

    _set(talkies, "Ask", writes="edit")  # the guess was wrong: checked like any other edit
    held = _dictate(talkies, dictation_mode="Ask")
    assert held["text"] == CLEAN and _rewrite(talkies, held)["proposed"] == ANSWER
    assert _rewrite(talkies, held)["writes"] == "edit" and "guessed" not in _rewrite(talkies, held)

    _set(talkies, "Tidy", instruction="Fix the grammar")
    assert _dictate(talkies, dictation_mode="Tidy")["text"] == CLEAN
    _set(talkies, "Tidy", writes="new")
    new = _dictate(talkies, dictation_mode="Tidy")
    assert new["text"] == ANSWER and "guessed" not in _rewrite(talkies, new)  # the user knows
    assert len(asked) == 4


HINDI = "तो हम बुधवार को भेजते हैं।"


def test_an_edit_the_user_says_it_is_may_still_be_a_translation(talkies, monkeypatch) -> None:
    """What else the instruction asks of an edit is read from it: a rewording can't change the
    language, and a translation that was asked for must be able to pass."""

    _set(
        talkies,
        "Hindi",
        instruction="Translate it to Hindi and answer the question in it.",
        writes="edit",
    )
    _model(monkeypatch, HINDI)
    done = _dictate(talkies, dictation_mode="Hindi")
    assert done["text"] == HINDI and "guard" not in _rewrite(talkies, done)


def test_an_edit_the_user_says_it_is_never_lets_a_reply_in(talkies, monkeypatch) -> None:
    _set(talkies, "Reply", instruction="Write a reply to this.", writes="edit")
    _model(monkeypatch, ANSWER)
    held = _dictate(talkies, dictation_mode="Reply")
    assert held["text"] == CLEAN and _rewrite(talkies, held)["proposed"] == ANSWER
    assert _rewrite(talkies, held)["guard"]


def test_without_the_check_nothing_is_called_a_guess(talkies, monkeypatch) -> None:
    _model(monkeypatch, ANSWER)
    talkies.config.behavior.check_edits = False
    _set(talkies, "Ask", instruction=ASKS)
    assert "guessed" not in _rewrite(talkies, _dictate(talkies, dictation_mode="Ask"))


def test_rewrite_again_checks_the_same_way(talkies, monkeypatch) -> None:
    """With the user's choice as it is now, or as it was once the mode is gone."""

    _model(monkeypatch, ANSWER)
    _set(talkies, "Tidy", instruction="Fix the grammar", writes="new")
    _set(talkies, "Ask", instruction=ASKS, writes="edit")
    new, held = (_dictate(talkies, dictation_mode=name) for name in ("Tidy", "Ask"))
    for name in ("", "Tidy", "Ask"):
        if name:
            talkies.handle({"command": "remove_mode", "name": name})
        for done, text in ((new, ANSWER), (held, CLEAN)):
            request = {"command": "transform_transcript", "transcript_id": done["transcript_id"]}
            assert talkies.handle({**request, "action": "retry"})["ok"]
            assert talkies.store.get(done["transcript_id"])["text"] == text
    assert _rewrite(talkies, new)["writes"] == "new"
    assert _rewrite(talkies, held)["writes"] == "edit" and _rewrite(talkies, held)["guard"]


def test_transcribe_again_asks_no_model_whatever_the_mode_writes(talkies, monkeypatch) -> None:
    asked = _model(monkeypatch, ANSWER)
    _set(talkies, "Ask", instruction=ASKS, writes="new")
    done = _dictate(talkies, dictation_mode="Ask")
    assert _retry(talkies, done) == CLEAN and len(asked) == 1
    row = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])
    assert "transform" not in row and row["dictation_mode"]["name"] == "Ask"


def test_a_choice_stays_and_a_guess_is_never_saved(talkies) -> None:
    def shown() -> tuple[str, str]:
        view = talkies.handle({"command": "modes"})["modes"]
        [mode] = [mode for mode in view if mode["name"] == "Ask"]
        return mode["writes"], mode["guess"]

    _set(talkies, "Ask", instruction=ASKS)
    assert shown() == ("", "new") and "writes" not in load_config().modes["Ask"]
    _set(talkies, "Ask", instruction="Fix the grammar")  # the guess follows the instruction
    assert shown() == ("", "edit") and "writes" not in load_config().modes["Ask"]
    _set(talkies, "Ask", writes="new")
    _set(talkies, "Ask", instruction="Fix the spelling")  # a choice doesn't
    assert shown() == ("new", "edit") and load_config().modes["Ask"]["writes"] == "new"
    _set(talkies, "Ask", writes=None)  # Guess again
    assert shown() == ("", "edit") and "writes" not in load_config().modes["Ask"]
    refused = _set(talkies, "Ask", writes="poems")
    assert not refused["ok"] and refused["error"] == "writes: one of edit, new"
    # Without an instruction there is nothing to have chosen it for.
    _set(talkies, "Ask", writes="new")
    _set(talkies, "Ask", instruction="")
    assert shown() == ("", "") and "writes" not in load_config().modes["Ask"]


def test_an_old_config_toml_stays_as_it_was(talkies) -> None:
    line = '"Ask" = { level = "light", instruction = "Answer my question in two sentences." }\n'
    path = config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[modes]\n{line}")
    talkies.config.modes = load_config(path).modes
    assert talkies.config.modes == {"Ask": {"level": "light", "instruction": ASKS}}
    talkies.handle({"command": "modes"})  # the page, which shows the guess
    _set(talkies, "Other", level="none")
    assert load_config(path).modes["Ask"] == {"level": "light", "instruction": ASKS}
    # By hand, a word that is neither is passed over, and said.
    table = {"instruction": ASKS, "writes": "poems"}
    assert modes.from_table("Ask", table).writes == ""
    assert "not poems" in modes.trouble("Ask", table)


def test_history_keeps_an_instruction_once(talkies, monkeypatch) -> None:
    _set(talkies, "Client email", level="light", instruction="Write a short email")
    _model(monkeypatch, "Dear client")
    done = _dictate(talkies, dictation_mode="Client email")
    row = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])
    assert row["transform"]["instruction"] == "Write a short email"
    assert "instruction" not in row["dictation_mode"]


def test_a_rewrite_that_fails_leaves_the_words(talkies, monkeypatch) -> None:
    _set(talkies, "Client email", instruction="Write a short email")
    _model(monkeypatch, RuntimeError("gone"))
    assert _dictate(talkies, dictation_mode="Client email")["text"] == CLEAN


def test_a_transform_held_rewrites_what_the_mode_cleaned(talkies, monkeypatch) -> None:
    """Both set: the mode cleans, then the transform rewrites, in place of the mode's rewrite."""

    talkies.config.named_transforms = {"Spanish": "Translate to Spanish"}
    _set(talkies, "Client email", level="exact", instruction="Write a short email")
    asked = _model(monkeypatch, "Hola")
    talkies.handle({"command": "pick_mode", "name": "Client email"})
    _start(talkies, transform="Spanish")
    assert talkies.states[-1]["message"] == "Spanish · Client email"
    done = talkies.handle({"command": "stop"})
    assert done["text"] == "Hola"
    assert asked == [command_prompt("Translate to Spanish", EXACTLY, tag="dictation")]
    assert _kept(talkies, done)["name"] == "Client email"


def test_exact_still_presses_return_when_asked_at_the_end(talkies) -> None:
    """A key press, not cleanup: as Settings has it."""

    talkies.transcriber.transcribe = lambda _path: (
        "like git status press enter",
        {"model": "fake"},
    )
    assert _dictate(talkies, dictation_mode="Exact")["text"] == "like git status"
    assert talkies.injector.submitted == 1
    talkies.config.behavior.press_enter_command = False
    done = _dictate(talkies, dictation_mode="Exact")
    assert done["text"] == "like git status press enter" and talkies.injector.submitted == 1


def test_a_mode_sets_how_code_numbers_and_a_projects_names_are_written(
    talkies, monkeypatch, tmp_path
) -> None:
    names = Project.of(tmp_path, [Name("AuthProvider.tsx", "file", "src/AuthProvider.tsx")])
    found: Future = Future()
    found.set_result(FrontProject(names, tmp_path))
    monkeypatch.setattr(talkies.project_words, "capture", lambda *_: found)

    def said(words: str, mode: str) -> str:
        talkies.transcriber.transcribe = lambda _path: (words, {"model": "fake"})
        return _dictate(talkies, "Ghostty", dictation_mode=mode)["text"]

    code, port = "Set snake case user id.", "Use port eighty eighty."
    name, file = "Open auth provider.tsx.", "Look at file auth provider."
    # As Settings has them to begin with: code and @ mentions off, numbers and names on.
    assert said(code, "Everyday") == code and said(port, "Everyday") == "Use port 8080."
    assert said(name, "Everyday") == "Open AuthProvider.tsx."
    assert "@" not in said(file, "Everyday")

    assert said(code, "Exact") == "Set user_id." and said(port, "Exact") == "Use port 8080."
    assert said(name, "Exact") == "Open AuthProvider.tsx." and "@" not in said(file, "Exact")
    talkies.config.behavior.spoken_numbers = False  # a choice made in Settings holds in Exact
    assert said(port, "Exact") == port

    _set(talkies, "Agent", spoken_code=True, spoken_numbers=True, file_mentions=True)
    assert said(code, "Agent") == "Set user_id." and said(port, "Agent") == "Use port 8080."
    assert said(file, "Agent") == "Look at @src/AuthProvider.tsx."
    _set(talkies, "Plain", level="exact", spoken_code=False, project_names=False)
    assert said(code, "Plain") == code and said(name, "Plain") == name
    saved = load_config().modes
    assert saved["Agent"]["file_mentions"] is True and saved["Plain"]["project_names"] is False


def test_exact_asks_no_model(talkies, monkeypatch) -> None:
    talkies.config.transforms = {"Slack": "Make it friendly"}
    talkies.config.behavior.cleanup_level = "polished"
    _no_model_wanted(monkeypatch)
    assert _dictate(talkies, "Slack", dictation_mode="Exact")["text"] == EXACTLY


# ---- History -------------------------------------------------------------------------------


def _retry(instance, done: dict) -> str:
    request = {"command": "retry_transcript", "transcript_id": done["transcript_id"]}
    assert instance.handle(request)["ok"]
    return instance.store.get(done["transcript_id"])["text"]


def test_transcribe_again_uses_the_rows_mode(talkies) -> None:
    exact, everyday = _dictate(talkies, dictation_mode="Exact"), _dictate(talkies)
    talkies.handle({"command": "set_option", "key": "default_mode", "value": "Exact"})
    for _ in range(2):  # the mode is kept for the time after, too
        assert _retry(talkies, exact) == EXACTLY
        assert _retry(talkies, everyday) == CLEAN
    assert _kept(talkies, exact) == {"name": "Exact", "why": "shortcut"}


def test_transcribe_again_in_a_mode_since_removed(talkies) -> None:
    _set(talkies, "Raw", level="none", snippets=False)
    done = _dictate(talkies, dictation_mode="Raw")
    assert _kept(talkies, done) == {
        "name": "Raw", "why": "shortcut", "level": "none", "snippets": False
    }  # fmt: skip
    talkies.handle({"command": "remove_mode", "name": "Raw"})
    assert _retry(talkies, done) == done["text"] != CLEAN


def test_a_dictation_that_failed_keeps_its_mode(talkies) -> None:
    talkies.transcriber = FailingTranscriber()
    _start(talkies, dictation_mode="Exact")
    talkies.handle({"command": "stop"})
    talkies.transcriber = FakeTranscriber()
    talkies.transcriber.transcribe = lambda _path: (SAID, {"model": "fake"})
    row = talkies.store.recent(limit=1)[0]
    assert row["status"] == "failed"
    assert _retry(talkies, {"transcript_id": row["id"]}) == EXACTLY


# ---- a language ------------------------------------------------------------------------------


def test_a_modes_language_is_told_to_a_model_that_takes_one(talkies) -> None:
    told: list = []

    class Whisper(FakeTranscriber):
        def in_language(self, language):
            told.append(language)
            other = FakeTranscriber()
            other.transcribe = lambda _path: (f"in {language}", {"model": "fake"})
            return other

    talkies.transcriber = Whisper()
    _set(talkies, "Deutsch", language="de")
    done = _dictate(talkies, dictation_mode="Deutsch")
    assert done["text"].lower() == "in de" and told == ["de"]
    assert _retry(talkies, done).lower() == "in de"
    _dictate(talkies)
    assert told == ["de", "de"]
    talkies.transcriber = FakeTranscriber()  # hears the language itself: nothing to tell it
    assert _dictate(talkies, dictation_mode="Deutsch")["ok"]


def test_only_a_multilingual_whisper_takes_a_language(talkies, monkeypatch) -> None:
    for name, takes in (
        ("small", True), ("small.en", False), ("parakeet-tdt-0.6b-v3", False),
        ("parakeet-tdt-0.6b-v2", False), ("qwen3-asr-0.6b", False),
    ):  # fmt: skip
        assert speech_model.takes_language(name) is takes, name
        monkeypatch.setattr(type(talkies), "_model_name", name)
        view = talkies.handle({"command": "modes"})
        assert bool(view["languages"]) is takes and bool(view["language_note"]) is not takes


# ---- shortcuts -------------------------------------------------------------------------------


def _keys(instance) -> list[dict]:
    given: list[dict] = []
    instance.hotkeys = type(
        "Keys", (), {"running": True, "set_shortcuts": lambda _self, keys: given.append(keys)}
    )()
    return given


def test_modes_and_transforms_share_the_shortcuts(talkies) -> None:
    given = _keys(talkies)
    talkies.config.behavior.read_key = ""  # Read aloud's is among them too (test_readback.py)
    talkies.config.named_transforms = {"Spanish": "Translate to Spanish"}
    talkies.config.transform_keys = {"Spanish": "Control+Alt+s"}
    assert _set(talkies, "Exact", key="ctrl+alt+E")["ok"]
    assert given[-1] == {"Spanish": "Control+Alt+s", "mode:Exact": "Control+Alt+e"}
    assert load_config(config_dir() / "config.toml").modes["Exact"]["key"] == "Control+Alt+e"
    taken = _set(talkies, "Mine", key="Control+Alt+s")
    assert not taken["ok"] and "Spanish" in taken["error"]
    assert "Mine" not in talkies.config.modes  # nothing half done
    transform = {"command": "set_named_transform", "instruction": "Fix it", "adding": True}
    refused = talkies.handle({**transform, "name": "Fix", "key": "Control+Alt+e"})
    assert not refused["ok"] and "Exact" in refused["error"]
    refused = talkies.handle({**transform, "name": "mode:Exact", "key": ""})
    assert not refused["ok"] and "can’t start with mode:" in refused["error"]
    talkies.hotkeys = None
    _set(talkies, "Exact", key="F8")
    with pytest.raises(ValueError, match="Exact uses that key"):
        talkies.set_hotkey("F8")


def test_a_shortcut_taken_in_config_toml_is_left_out(talkies) -> None:
    given = _keys(talkies)
    talkies.config.behavior.read_key = ""
    talkies.config.named_transforms = {"Spanish": "Translate to Spanish"}
    talkies.config.transform_keys = {"Spanish": "F8"}
    talkies.config.modes = {"Exact": {"key": "F8"}, "A": {"key": "g"}, "B": {"key": "F9"}}
    talkies._apply_transform_keys()
    assert given == [{"Spanish": "F8", "mode:B": "F9"}]


@pytest.mark.parametrize(
    ("letter", "left", "does"),
    [
        ("j", "agent_letter", "Go to a waiting agent"),
        ("p", "pause_letter", "Pause or go on"),
    ],
)
def test_a_shortcut_from_before_a_key_of_talkies_keeps_working(
    talkies, monkeypatch, letter, left, does
) -> None:
    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    monkeypatch.setattr("talkies.macos.mac_knows_key", lambda _key: True)
    given = _keys(talkies)
    key, own = f"Control+Super+{letter}", getattr(talkies, left)
    talkies.config.behavior.read_key = ""  # Read aloud has a shortcut of its own here
    talkies.config.named_transforms = {"Spanish": "Translate to Spanish"}
    talkies.config.transform_keys = {"Spanish": key}
    talkies._apply_transform_keys()
    assert given[-1] == {"Spanish": key} and own() == ""
    talkies.config.transform_keys = {}
    talkies.config.modes = {"Exact": {"key": key}}
    talkies._apply_transform_keys()
    assert given[-1] == {"mode:Exact": key} and own() == ""
    # Once it is free it is Talkies' own, and a new shortcut can't take it unnoticed.
    talkies.config.modes = {}
    assert own() == letter
    refused = _set(talkies, "Mine", key=key)
    assert not refused["ok"] and does in refused["error"]


def test_a_modes_shortcut_held_dictates_and_tapped_picks(monkeypatch) -> None:
    from talkies import daemon
    from talkies.config import Config

    requests: list[dict] = []

    class Service:
        config = Config()

        def handle(self, request):
            requests.append(request)
            return {"ok": True}

        begin = handle

    made: list = []
    monkeypatch.setattr(daemon, "IS_MACOS", False)
    monkeypatch.setattr(
        daemon, "XInputHotkeyListener", lambda callback, **_kwargs: made.append(callback)
    )
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = Service()
    instance._create_hotkey_listener()
    made[0]("transform_start:mode:Exact")
    made[0]("transform_cancel:mode:Exact")
    made[0]("transform_tap:mode:Exact")
    assert requests == [
        {"command": "start", "mode": "dictation", "dictation_mode": "Exact", "source": "hotkey"},
        {"command": "cancel", "source": "hotkey"},
        {"command": "pick_mode", "name": "Exact", "source": "hotkey"},
    ]


def test_tapping_a_modes_shortcut_again_takes_the_pick_back(talkies) -> None:
    tap = {"command": "pick_mode", "name": "Exact", "source": "hotkey"}
    assert talkies.handle(tap)["next"] == "Exact"
    assert talkies.handle(tap)["next"] == ""
    assert talkies.states[-1]["message"] == "No mode picked"
    _start(talkies)
    recording = talkies.states[-1]
    talkies.handle(tap)
    assert talkies.states[-1] == recording  # the pill keeps showing the recording


# ---- changing them -----------------------------------------------------------------------------


def test_a_default_renamed_or_removed_is_followed(talkies) -> None:
    _set(talkies, "Raw", level="none")
    talkies.handle({"command": "set_option", "key": "default_mode", "value": "Raw"})
    talkies.handle({"command": "pick_mode", "name": "Raw"})
    rename = {"command": "set_mode", "name": "As heard", "previous": "Raw", "fields": {}}
    assert talkies.handle(rename)["ok"]
    assert load_config().behavior.default_mode == "As heard" and talkies.modes.picked == "As heard"
    talkies.handle({"command": "remove_mode", "name": "as heard"})
    assert load_config().behavior.default_mode == "Everyday" and talkies.modes.picked == ""
    assert load_config().modes == {}


def test_exact_in_terminals_is_the_users_to_choose(talkies, tmp_path) -> None:
    """One click on its card; until then a terminal has Everyday, and nobody is asked."""

    assert _dictate(talkies, "Ghostty")["text"] == CLEAN
    assert _set(talkies, "Exact", kinds=["code"])["ok"]
    talkies.config = load_config()
    assert _dictate(talkies, "Ghostty")["text"] == EXACTLY
    assert _dictate(talkies, "Notes")["text"] == CLEAN
    assert _set(talkies, "Exact", kinds=[])["ok"] and load_config().modes == {}
    assert _dictate(talkies, "Ghostty")["text"] == CLEAN


def test_the_page_through_the_dashboard(talkies) -> None:
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        view = _read_json(f"{handle.url}api/modes")
        shown = {mode["name"]: mode for mode in view["modes"]}
        assert list(shown) == ["Everyday", "Exact", "Polished"] and view["order"] == modes.ORDER
        assert shown["Everyday"]["after"] == "Can we move the review to Monday?"
        assert shown["Exact"]["after"] == "Can we we move the review to Friday, actually Monday?"
        assert shown["Polished"]["model"] == "polish" and shown["Everyday"]["model"] == ""

        preview = _send_json(f"{handle.url}api/modes/preview", "POST", {"example": SAID})
        assert preview["example"] == SAID
        assert preview["modes"][0]["after"] == CLEAN
        assert _read_json(f"{handle.url}api/modes")["example"] == view["example"]
        with pytest.raises(HTTPError) as oversized:
            _send_json(f"{handle.url}api/modes/preview", "POST", {"example": "x" * 1001})
        assert oversized.value.code == 400

        added = {"name": "Raw", "fields": {"level": "none", "styles": False}, "adding": True}
        raw = _send_json(f"{handle.url}api/modes", "POST", added)["modes"][-1]
        assert raw["name"] == "Raw" and raw["own"] == {"styles": False}
        assert raw["switches"]["styles"] is False and raw["base"]["styles"] is True
        picked = _send_json(f"{handle.url}api/modes/next", "POST", {"name": "Raw"})
        assert picked["next"] == "Raw"
        with pytest.raises(HTTPError) as refused:
            _send_json(f"{handle.url}api/modes", "POST", added)
        assert refused.value.code == 400
        assert "There is already a mode called Raw" in refused.value.read().decode()
        gone = _send_json(f"{handle.url}api/modes", "POST", {"name": "Raw", "fields": None})
        assert len(gone["modes"]) == 3 and gone["next"] == ""
    finally:
        handle.shutdown()


def test_the_example_is_cleaned_as_a_dictation_of_it_is(talkies) -> None:
    view = talkies.handle({"command": "modes"})
    talkies.transcriber.transcribe = lambda _path: (view["example"], {"model": "fake"})
    talkies.config.behavior.edit_provider = "local"
    for shown in view["modes"][:2]:  # Polished also asks a model
        assert _dictate(talkies, dictation_mode=shown["name"])["text"] == shown["after"]


# ---- the terminal ------------------------------------------------------------------------------


def test_talkies_mode(talkies, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "send_request", lambda request, **_how: talkies.handle(request))
    _set(talkies, "Exact", kinds=["code"], apps=["Notion"])
    assert cli.main(["mode", "exact"]) == 0
    assert capsys.readouterr().out == "Exact for your next dictation.\n"
    assert cli.main(["mode"]) == 0
    listed = capsys.readouterr().out
    assert "  Everyday  (default)\n" in listed
    assert "  Exact  (next dictation, code apps, Notion)\n" in listed
    assert listed.endswith(modes.ORDER + "\n")
    assert cli.main(["mode", "--clear"]) == 0 and talkies.modes.picked == ""
    assert cli.main(["mode", "Polished", "--default"]) == 0
    assert talkies.config.behavior.default_mode == "Polished"
    capsys.readouterr()
    assert cli.main(["mode", "Nope"]) == 1
    assert "No mode called Nope" in "".join(capsys.readouterr())
    assert cli.main(["mode", "--default"]) == 2 and cli.main(["mode", "Exact", "--clear"]) == 2


# ---- the window --------------------------------------------------------------------------------

PAGE = """
let view = VIEW;
H.routes["/api/modes"] = () => view;
H.routes["/api/modes/next"] = () => ({ ...view, next: "Exact" });
const click = (dataset) => {
  const button = { dataset, getAttribute: () => dataset.checked };
  return onClick({ target: { closest: (sel) => (sel === "[data-action]" ? button : null) } });
};
go("modes");
await H.advance(0);
"""


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_the_modes_page(tmp_path, talkies) -> None:
    _dictate(talkies, "Ghostty")
    _set(talkies, "Client <b>", level="polished", instruction="Write an email", backtrack=False)
    view = talkies.handle({"command": "modes"})
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(view))
        + """
const first = nodes.page.innerHTML;
await click({ action: "mode-open", name: "Client <b>" });
const open = nodes.page.innerHTML;
await click({ action: "mode-switch", name: "Client <b>", key: "backtrack", checked: "false" });
await click({ action: "mode-copy", name: "Exact" });
await click({ action: "mode-next", name: "Exact" });
const next = nodes.page.innerHTML;
await click({ action: "mode-terminals" });
const posted = [...H.sent("/api/modes"), ...H.sent("/api/modes/next")]
  .filter((request) => request.method === "POST");
return { first, open, next, posted: posted.map((request) => request.body) };
""",
    )
    first = result["first"]
    assert modes.ORDER in first and first.count("Use Exact for code") == 1
    assert "Writing code or commands?" in first
    assert view["example"] in first and "Can we move the review to Monday?" in first
    assert "Client &lt;b&gt;" in first and "Client <b>" not in first
    assert "needs a model, and none is running" in first and "Set it up" in first
    assert "What it cleans up" in result["open"] and "Changed for this mode" in result["open"]
    assert "Next dictation" in result["next"]
    back, copied, terminals, picked = result["posted"]
    assert back == {"name": "Client <b>", "fields": {"backtrack": None}}  # as its level has it
    assert copied["name"] == "Exact copy" and copied["adding"] is True
    assert copied["fields"]["level"] == "exact" and "kinds" not in copied["fields"]
    assert picked == {"name": "Exact"}
    assert terminals == {"name": "Exact", "add_kind": "code"}


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
@pytest.mark.parametrize(("skin", "page"), [("gnome", "Preferences"), ("mac", "Settings")])
def test_the_modes_page_names_the_settings_page_as_the_window_does(
    tmp_path, talkies, skin, page
) -> None:
    _set(talkies, "Client", instruction="Write an email")
    view = talkies.handle({"command": "modes"})
    view["languages"] = [{"code": "de", "name": "German"}]
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(view))
        + """
const closed = nodes.page.innerHTML;
await click({ action: "mode-open", name: "Client" });
return { closed, open: nodes.page.innerHTML };
""",
        search=f"?skin={skin}",
    )
    other = "Settings" if page == "Preferences" else "Preferences"
    assert f"The cleanup, styles and rewrites chosen in {page}" in result["closed"]
    assert f"The cleanup in {page}, then" in result["closed"]
    assert result["open"].count(f">As in {page}</option>") == 2  # the cleanup and the language
    assert other not in result["closed"] + result["open"]


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_the_page_shows_a_long_instruction_in_full_only_when_open(tmp_path, talkies) -> None:
    typed = "You write status updates.\n[Tone]\n" + "Plain words only. " * 60
    _set(talkies, "Updates", level="light", instruction=typed)
    talkies.config.modes["Long"] = {"instruction": "Keep every name. " * 300}
    view = talkies.handle({"command": "modes"})
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(view))
        + """
const first = nodes.page.innerHTML;
await click({ action: "mode-open", name: "Updates" });
return { first, open: nodes.page.innerHTML };
""",
    )
    assert "then “You write status updates…”" in result["first"]
    assert "Plain words only" not in result["first"] and "until you shorten it" in result["first"]
    assert "You write status updates.\n[Tone]\nPlain words only." in result["open"]
    # Pasted text is never cut by the browser: the service refuses it, and says how long it is.
    row = result["open"].split('data-key="instruction"')[1].split("</textarea>")[0]
    assert "maxlength" not in row


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_the_page_says_what_the_model_does_and_whose_word_it_is(tmp_path, talkies) -> None:
    _set(talkies, "Ask", instruction=ASKS)
    _set(talkies, "Sure", instruction=ASKS, writes="edit")
    _set(talkies, "Plain", level="light")
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(talkies.handle({"command": "modes"})))
        + """
const row = (name) => modeWritesRow(findMode(name));
const shown = { guess: row("Ask"), chosen: row("Sure"), none: row("Plain"), exact: row("Exact"),
  polished: row("Polished") };
S.settings = { switches: { check_edits: false } };
shown.off = row("Ask");
await click({ action: "mode-guess", name: "Sure" });
await click({ action: "mode-copy", name: "Sure" });
const sent = H.sent("/api/modes").map((request) => request.body);
const note = uncheckedNote({ kind: "mode", name: "A <b>", guessed: "new" });
const quiet = uncheckedNote({ kind: "mode", name: "A", writes: "new" });
const about = ["none", "light", "settings"].map((level) => modeAbout({ name: "B", level }));
await click({ action: "mode-show", name: "Ask" });
return { shown, sent, note, quiet, about, open: S.modeOpen };
""",
    )
    shown = result["shown"]
    assert '<option value="new" selected>Writes something new</option>' in shown["guess"]
    assert "Guessed from your instruction" in shown["guess"] and "Guess again" not in shown["guess"]
    assert '<option value="edit" selected>Edits what I say</option>' in shown["chosen"]
    assert "Chosen by you" in shown["chosen"] and "Guess again" in shown["chosen"]
    # Nothing to choose without a rewrite of its own, or with no check to choose for.
    assert [shown[key] for key in ("none", "exact", "polished", "off")] == [""] * 4
    guess, copied = result["sent"]
    assert guess == {"name": "Sure", "fields": {"writes": None}}
    assert copied["fields"]["writes"] == "edit"
    assert "this mode writes something new" in result["note"] and "A &lt;b&gt;" in result["note"]
    assert result["quiet"] == "" and result["open"] == "Ask"
    assert result["about"] == ["No cleanup", "Light cleanup", "The cleanup in Settings"]


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_a_modes_switches_have_names_and_all_do_something(tmp_path, talkies) -> None:
    _set(talkies, "Agent", level="exact", file_mentions=True)
    _set(talkies, "Plain", level="exact", file_mentions=True, project_names=False)
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(talkies.handle({"command": "modes"})))
        + """
const rows = (name) => modeOwnRows(findMode(name), S.modes);
return { agent: rows("Agent").join(""), plain: rows("Plain").join("") };
""",
    )
    for key in ("spoken_code", "spoken_numbers", "project_names"):
        for shown in result.values():
            assert f'data-key="{key}"' in shown
            assert f'aria-label="{key}"' not in shown  # in words, not as config.toml has it
    # Files are mentioned by the project's names, so without those there is nothing to switch.
    assert 'data-key="file_mentions"' in result["agent"]
    assert 'data-key="file_mentions"' not in result["plain"]


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_the_page_says_what_to_keep_out_of_an_instruction(tmp_path, talkies) -> None:
    _set(talkies, "Updates", level="light", instruction="Write a status update")
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(talkies.handle({"command": "modes"})))
        + """
const row = (settings) => {
  S.settings = settings;
  return modeRewriteRow(findMode("Updates"));
};
return {
  local: row({ options: { transform_timeout_seconds: 6 } }),
  cloud: row({ edit_provider: "claude-cli" }),
};
""",
    )
    assert "may miss rules in a long one, and has 6 seconds." in result["local"]  # as Settings has
    assert "Keep it short" not in result["cloud"]
    for shown in result.values():  # the check on an edit lets these through, whoever made it
        assert "Leave out examples with real names or numbers" in shown


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_a_private_dictation_is_not_offered_to_a_company_again(tmp_path) -> None:
    result = run_page(
        tmp_path,
        """
const shown = (edit_provider, more) => {
  S.settings = { edit_provider };
  const transform = { app: "Mail", original: "a b", ...more.transform };
  return rewriteNote({ id: 1, metadata: { transform, private: more.private } });
};
const guard = { reason: "It added a name" };
const held = { transform: { fallback: "Held", guard, proposed: "c d" } };
return [["claude-cli", {}], ["claude-cli", { private: true }], ["local", { private: true }],
  ["claude-cli", { private: true, ...held }]].map(([to, more]) => shown(to, more));
""",
    )
    assert ["xform-retry" in one for one in result] == [True, False, True, False]
    assert "xform-undo" in result[1] and "xform-use" in result[3]  # what was written is still here


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_history_says_which_mode(tmp_path) -> None:
    result = run_page(
        tmp_path,
        """
const row = (mode) => ({ id: 1, metadata: mode ? { dictation_mode: mode } : {} });
const kept = [null, { name: "A <b>", why: "app" }, { name: "A" }];
return kept.map((mode) => modeNote(row(mode)));
""",
    )
    assert result[0] == ""
    assert result[1] == '<p class="why">Dictated in A &lt;b&gt;: it is set for this app.</p>'
    assert result[2] == '<p class="why">Dictated in A.</p>'


def test_mode_can_use_the_meeting_engine_for_dictation_and_retry(talkies, monkeypatch):
    alternate = FakeTranscriber()
    alternate.transcribe = lambda _path: ("Using the second engine.", {"model": "alternate"})
    monkeypatch.setattr(talkies, "_meeting_engine", lambda: (alternate, None))
    assert _set(talkies, "Two", speech_source="meeting", language="en")["ok"]
    done = _dictate(talkies, dictation_mode="Two")
    assert done["text"] == "Using the second engine."
    assert _retry(talkies, done) == "Using the second engine."
    assert _dictate(talkies)["text"] == CLEAN
    assert not _set(talkies, "Two", speech_source="other")["ok"]
    assert _set(talkies, "Two", speech_source="")["ok"]
    assert _dictate(talkies, dictation_mode="Two")["text"] == CLEAN


def test_local_model_name_stays_with_one_mode(talkies, monkeypatch):
    from talkies.writeup import LocalModel

    seen = []

    def find(url, model, **_):
        seen.append((url, model))
        return LocalModel("Ollama", url, model)

    _model(monkeypatch, "Hello.")
    monkeypatch.setattr("talkies.daemon.find_model", find)
    talkies.config.behavior.notes_model = "default"
    talkies.config.behavior.notes_model_url = "http://localhost:11434/v1"
    assert _set(talkies, "Client", local_model="draft:7b", instruction="Write a reply")["ok"]
    assert _set(talkies, "Office", instruction="Write a reply")["ok"]
    assert load_config().modes["Client"]["local_model"] == "draft:7b"
    assert _dictate(talkies, dictation_mode="Client")["ok"]
    assert _dictate(talkies, dictation_mode="Office")["ok"]
    assert seen == [(talkies.config.behavior.notes_model_url, m) for m in ["draft:7b", "default"]]


def test_custom_mode_sample_cleans_without_saving_or_calling_a_model(talkies, monkeypatch):
    _no_model_wanted(monkeypatch)
    before = load_config()
    picked = talkies.modes.picked
    view = talkies.handle({"command": "preview_modes", "example": SAID})
    assert view["example"] == SAID
    shown = {mode["name"]: mode for mode in view["modes"]}
    assert shown["Everyday"]["after"] == CLEAN
    assert shown["Exact"]["after"] == EXACTLY
    assert shown["Polished"]["model"] == "polish"
    assert load_config() == before and talkies.modes.picked == picked
    assert talkies.store.recent() == []
    for sample in [None, 7, [], "x" * 1001]:
        refused = talkies.handle({"command": "preview_modes", "example": sample})
        assert refused["ok"] is False and "1,000" in refused["error"]
    assert talkies.handle({"command": "preview_modes", "example": ""})["example"] == ""


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_custom_mode_sample_is_explicit_local_and_resettable(tmp_path, talkies):
    view = talkies.handle({"command": "modes"})
    result = run_page(
        tmp_path,
        PAGE.replace("VIEW", json.dumps(view))
        + """
H.routes["/api/modes/preview"] = ({ body }) => ({
  ...view, example: body.example,
  modes: view.modes.map(m => ({ ...m, after: "<sample result>" })),
});
S.modeExample = "a <sample>";
await click({ action: "mode-try" });
const tried = nodes.page.innerHTML;
S.modes = { ...S.modes }; // An undo or edit replaces the saved settings.
const changed = modesPage();
const sent = H.sent("/api/modes/preview").map(r => r.body);
await click({ action: "mode-sample-reset" });
const reset = nodes.page.innerHTML;
let finish;
H.routes["/api/modes/preview"] = () => new Promise(resolve => { finish = resolve; });
S.modeExample = "old sample";
const pending = tryModeSample();
S.modeExample = "new sample";
finish({ ...view, example: "old sample" });
await pending;
return { tried, changed, sent, reset, base: S.modes.example, stale: S.modePreview };
""",
    )
    assert result["sent"] == [{"example": "a <sample>"}]
    assert "&lt;sample result&gt;" in result["tried"]
    assert "<sample result>" not in result["tried"]
    assert "Model rewrites are skipped" in result["tried"]
    assert "&lt;sample result&gt;" not in result["changed"]
    assert "&lt;sample result&gt;" not in result["reset"]
    assert view["example"] == result["base"]
    assert result["stale"] is None


def test_atomic_kind_change_keeps_current_app_rules_and_other_categories(talkies) -> None:
    assert _set(talkies, "Exact", kinds=["messages"], apps=["Code"])["ok"]
    assert _set(talkies, "Polished", apps=["Slack"])["ok"]
    add = {"command": "set_mode", "name": "Exact", "add_kind": "code"}
    assert talkies.handle(add)["ok"]
    assert talkies.modes.find("Exact").kinds == ("messages", "code")
    # A later app/category edit must survive the inverse action.
    assert _set(talkies, "Exact", kinds=["messages", "code", "email"], apps=["Zed"])["ok"]
    assert talkies.handle({"command": "set_mode", "name": "Exact", "remove_kind": "code"})["ok"]
    exact = talkies.modes.find("Exact")
    assert exact.kinds == ("messages", "email") and exact.apps == ("Zed",)
    assert talkies.modes.find("Polished").apps == ("Slack",)
    assert talkies.config.behavior.default_mode == "Everyday"
    assert load_config().modes == talkies.config.modes


def test_atomic_kind_change_rejects_rule_taken_since_the_page_loaded(talkies) -> None:
    _set(talkies, "Polished", kinds=["code"])
    before = load_config().modes
    failed = talkies.handle({"command": "set_mode", "name": "Exact", "add_kind": "code"})
    assert not failed["ok"] and "Polished is already used for code" in failed["error"]
    assert load_config().modes == before == talkies.config.modes
    # General mode edits retain the existing explicit reassignment behavior.
    assert _set(talkies, "Exact", kinds=["code"])["ok"]
    assert talkies.modes.find("Polished").kinds == ()


def test_atomic_kind_undo_rejects_a_rule_moved_elsewhere(talkies) -> None:
    assert talkies.handle({"command": "set_mode", "name": "Exact", "add_kind": "code"})["ok"]
    _set(talkies, "Polished", kinds=["code"])
    before = load_config().modes
    failed = talkies.handle({"command": "set_mode", "name": "Exact", "remove_kind": "code"})
    assert not failed["ok"] and "changed" in failed["error"]
    assert load_config().modes == before == talkies.config.modes


@pytest.mark.parametrize(
    "extra",
    [
        {"add_kind": "games"},
        {"add_kind": "code", "remove_kind": "code"},
        {"add_kind": "code", "fields": {"apps": ["Zed"]}},
        {"add_kind": "code", "previous": "Polished"},
        {"add_kind": "code", "adding": True},
    ],
)
def test_atomic_kind_change_refuses_mixed_or_unknown_changes(talkies, extra) -> None:
    before = load_config().modes
    failed = talkies.handle({"command": "set_mode", "name": "Exact", **extra})
    assert not failed["ok"] and "one app category" in failed["error"]
    assert load_config().modes == before == talkies.config.modes


def test_atomic_kind_change_through_dashboard(talkies) -> None:
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        url = f"{handle.url}api/modes"
        assert _read_json(url)["kind_changes"] is True
        added = _send_json(url, "POST", {"name": "Exact", "add_kind": "code"})
        assert next(m for m in added["modes"] if m["name"] == "Exact")["kinds"] == ["code"]
        removed = _send_json(url, "POST", {"name": "Exact", "remove_kind": "code"})
        assert next(m for m in removed["modes"] if m["name"] == "Exact")["kinds"] == []
        assert load_config().modes == {}
        with pytest.raises(HTTPError) as mixed:
            _send_json(url, "POST", {"name": "Exact", "add_kind": "code", "adding": True})
        assert mixed.value.code == 400 and load_config().modes == {}
        _set(talkies, "Polished", kinds=["code"])
        with pytest.raises(HTTPError) as conflict:
            _send_json(url, "POST", {"name": "Exact", "add_kind": "code"})
        assert conflict.value.code == 400
        assert talkies.modes.find("Polished").kinds == ("code",)
    finally:
        handle.shutdown()


def test_atomic_kind_check_and_save_share_the_operation_lock(talkies, monkeypatch) -> None:
    from talkies import service_modes

    entered, release = Event(), Event()
    save = service_modes.save_modes

    def blocked_save(*args, **kwargs):
        assert talkies._operation_lock.locked()
        entered.set()
        assert release.wait(timeout=5)
        return save(*args, **kwargs)

    monkeypatch.setattr(service_modes, "save_modes", blocked_save)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(
            talkies.handle, {"command": "set_mode", "name": "Exact", "add_kind": "code"}
        )
        try:
            assert entered.wait(timeout=5)
            second = talkies.handle({"command": "set_mode", "name": "Polished", "add_kind": "code"})
            assert not second["ok"] and "busy" in second["error"].lower()
        finally:
            release.set()
        assert first.result(timeout=5)["ok"]
    assert talkies.modes.find("Exact").kinds == ("code",)
    assert talkies.modes.find("Polished").kinds == ()
    retry = talkies.handle({"command": "set_mode", "name": "Polished", "add_kind": "code"})
    assert not retry["ok"] and "Exact is already used" in retry["error"]
