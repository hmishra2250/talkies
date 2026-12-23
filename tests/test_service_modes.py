"""Modes in the service: which one a dictation gets as its key goes down, what History keeps of
it, picking one for the next, their shortcuts, and the window's page and the terminal's list."""

from __future__ import annotations

import json
from concurrent.futures import Future
from pathlib import Path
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
from talkies.writeup import command_prompt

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


def test_a_modes_rewrite_that_is_no_edit_is_held_back(talkies, monkeypatch) -> None:
    _set(talkies, "Tidy", level="light", instruction="Fix the grammar")
    _model(monkeypatch, "We ship on Friday the 14th.")
    done = _dictate(talkies, dictation_mode="Tidy")
    assert "Wednesday" in done["text"] and "14" not in done["text"]
    record = json.loads(talkies.store.get(done["transcript_id"])["metadata_json"])["transform"]
    assert record["proposed"] == "We ship on Friday the 14th." and record["guard"]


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
    talkies.config.named_transforms = {"Spanish": "Translate to Spanish"}
    talkies.config.transform_keys = {"Spanish": "F8"}
    talkies.config.modes = {"Exact": {"key": "F8"}, "A": {"key": "g"}, "B": {"key": "F9"}}
    talkies._apply_transform_keys()
    assert given == [{"Spanish": "F8", "mode:B": "F9"}]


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
const posted = [...H.sent("/api/modes"), ...H.sent("/api/modes/next")];
return { first, open, next, posted: posted.map((request) => request.body) };
""",
    )
    first = result["first"]
    assert modes.ORDER in first and first.count("Use in terminals and code editors") == 1
    assert view["example"] in first and "Can we move the review to Monday?" in first
    assert "Client &lt;b&gt;" in first and "Client <b>" not in first
    assert "that part isn’t shown here" in first
    assert "What it cleans up" in result["open"] and "Changed for this mode" in result["open"]
    assert "Next dictation" in result["next"]
    back, copied, terminals, picked = result["posted"]
    assert back == {"name": "Client <b>", "fields": {"backtrack": None}}  # as its level has it
    assert copied["name"] == "Exact copy" and copied["adding"] is True
    assert copied["fields"]["level"] == "exact" and "kinds" not in copied["fields"]
    assert picked == {"name": "Exact"}
    assert terminals == {"name": "Exact", "fields": {"kinds": ["code"]}}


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
