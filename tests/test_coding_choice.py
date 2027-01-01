""" "I dictate to coding agents": one choice that changes dictations into terminals, editors and
coding agents only, says what it changed, and can be undone."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_service import service
from test_web_app import NODE, run_page
from test_web_connect import HERE

from talkies.coding_choice import CodingChoice
from talkies.config import load_config

SAID = "Run npm test dash dash watch."
AS_CODE = "--watch"


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: (SAID, {"model": "fake"})
    instance.app = "Notes"
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: instance.app)
    return instance


def _dictate(instance, app: str) -> str:
    instance.app = app
    assert instance.handle({"command": "start", "mode": "dictation"})["ok"]
    return instance.handle({"command": "stop"})["text"]


def _switch(instance, on: bool) -> dict:
    done = instance.handle({"command": "dictate_to_agents", "on": on})
    assert done["ok"], done
    return done


def _mode(instance, name: str, **fields) -> None:
    from talkies import modes

    adding = modes.find(name, instance.modes.all()) is None
    request = {"command": "set_mode", "name": name, "fields": fields, "adding": adding}
    assert instance.handle(request)["ok"]


def _as_saved() -> tuple:
    saved = load_config()
    return saved.modes, saved.behavior.readable_terminals, saved.behavior.spoken_code


def test_it_writes_code_in_terminals_and_editors_and_nowhere_else(talkies) -> None:
    offered = talkies.handle({"command": "coding_agents"})
    assert not offered["on"] and not offered["whole"] and len(offered["lines"]) == 4
    assert AS_CODE not in _dictate(talkies, "Terminal")

    done = _switch(talkies, True)
    assert done["on"] and done["whole"]
    assert done["lines"] == offered["lines"]  # what it said it would change is what it changed
    for app in ("Terminal", "Ghostty", "Cursor", "Visual Studio Code"):
        assert AS_CODE in _dictate(talkies, app), app
    for app in ("Slack", "Mail", "Notes"):
        assert AS_CODE not in _dictate(talkies, app), app
    assert talkies.injector.readable_terminals
    assert not talkies.config.behavior.spoken_code and not talkies.config.behavior.file_mentions


def test_undo_puts_back_what_was_there_also_after_a_restart(talkies) -> None:
    before = (dict(talkies.config.modes), False, False)
    _switch(talkies, True)
    modes, readable, _code = _as_saved()
    assert readable and modes["Coding agents"]["kinds"] == ["code"]
    talkies.coding = CodingChoice(talkies)  # as a service started again has it
    done = _switch(talkies, False)
    assert not done["on"] and _as_saved() == before
    assert not talkies.injector.readable_terminals
    assert AS_CODE not in _dictate(talkies, "Terminal")


def test_the_mode_code_had_is_copied_and_gets_its_apps_back(talkies) -> None:
    _mode(talkies, "Work", level="exact", kinds=["messages", "code"], key="Control+Alt+w")
    before = {name: dict(table) for name, table in talkies.config.modes.items()}
    _switch(talkies, True)
    made = talkies.config.modes["Coding agents"]
    assert made["level"] == "exact" and made["file_mentions"] and "key" not in made
    assert talkies.config.modes["Work"]["kinds"] == ["messages"]
    _switch(talkies, False)
    assert talkies.config.modes == before


def test_a_switch_that_was_on_already_stays_on_after_undo(talkies) -> None:
    assert talkies.handle({"command": "set_option", "key": "readable_terminals", "value": True})
    assert not any("short pieces" in line for line in _switch(talkies, True)["lines"])
    _switch(talkies, False)
    assert talkies.config.behavior.readable_terminals


def test_with_everything_on_there_is_nothing_to_turn_on(talkies) -> None:
    for key in ("spoken_code", "file_mentions", "readable_terminals"):
        talkies.handle({"command": "set_option", "key": key, "value": True})
    view = _switch(talkies, True)
    assert view["whole"] and not view["on"] and view["lines"] == []
    assert talkies.config.modes == {}


def test_undo_keeps_a_mode_the_user_has_edited_since(talkies) -> None:
    _switch(talkies, True)
    _mode(talkies, "Coding agents", spoken_lists=False)
    _switch(talkies, False)
    kept = talkies.config.modes["Coding agents"]
    assert kept["spoken_lists"] is False and "kinds" not in kept
    assert AS_CODE not in _dictate(talkies, "Terminal")
    assert _switch(talkies, True)["on"]  # and again: the name is taken, so another
    assert talkies.config.modes["Coding agents 2"]["kinds"] == ["code"]


def _rename(instance, old: str, new: str) -> None:
    request = {"command": "set_mode", "name": new, "previous": old, "fields": {}}
    assert instance.handle(request)["ok"]


def test_undo_finds_modes_the_user_has_renamed(talkies) -> None:
    _mode(talkies, "Work", kinds=["messages", "code"])
    _switch(talkies, True)
    _rename(talkies, "Coding agents", "Agents")
    _rename(talkies, "Work", "Office")
    assert AS_CODE in _dictate(talkies, "Terminal")
    assert not _switch(talkies, False)["on"]
    # Kept, as any edited mode is, but it applies nowhere by itself.
    assert "kinds" not in talkies.config.modes["Agents"]
    assert sorted(talkies.config.modes["Office"]["kinds"]) == ["code", "messages"]
    assert AS_CODE not in _dictate(talkies, "Terminal")


def test_undo_gives_the_apps_back_when_the_new_mode_was_removed(talkies) -> None:
    _mode(talkies, "Work", kinds=["messages", "code"])
    before = {name: dict(table) for name, table in talkies.config.modes.items()}
    _switch(talkies, True)
    assert talkies.handle({"command": "remove_mode", "name": "Coding agents"})["ok"]
    _switch(talkies, False)
    assert talkies.config.modes == before


def test_undo_leaves_the_apps_with_a_mode_they_were_given_since(talkies) -> None:
    _mode(talkies, "Work", kinds=["messages", "code"])
    _switch(talkies, True)
    _mode(talkies, "Review", kinds=["code"])
    _switch(talkies, False)
    assert talkies.config.modes["Review"]["kinds"] == ["code"]
    assert talkies.config.modes["Work"]["kinds"] == ["messages"]


def test_a_change_that_fails_leaves_nothing_behind(talkies, monkeypatch) -> None:
    real = talkies.set_option

    def fails(key, value):
        if value is True:
            raise OSError("No space left")
        return real(key, value)

    monkeypatch.setattr(talkies, "set_option", fails)
    assert not talkies.handle({"command": "dictate_to_agents", "on": True})["ok"]
    assert talkies.config.modes == {} and not talkies.coding.view()["on"]


PAGE = (
    HERE
    + """
const LINES = ["A new mode, Coding agents",
  "In that mode, “dash dash force” is written as --force"];
let coding = { ok: true, on: false, whole: false, lines: LINES };
H.routes["/api/coding-agents"] = ({ body }) => {
  if (body) coding = { ...coding, on: body.on, whole: body.on };
  return coding;
};
const sent = () => H.sent("/api/coding-agents").map((r) => r.body).filter(Boolean);
"""
)


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
def test_settings_says_what_it_changes_and_undoes_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await settings();
const before = row("coding-agents");
await click({ action: "connect-coding", on: "true" });
await settle();
const after = row("coding-agents");
await takeBack("undo");
await settle();
return { before, after, back: row("coding-agents"), sent: sent(),
  found: settingRows().find((r) => r.id === "coding-agents").pane };
""",
    )
    assert result["found"] == "cleanup"
    assert "what it would change" in result["before"] and "--force" in result["before"]
    assert ">Turn on<" in result["before"]
    assert "This is what it changed" in result["after"] and ">Undo<" in result["after"]
    assert ">Turn on<" in result["back"]
    assert result["sent"] == [{"on": True}, {"on": False}]


@pytest.mark.skipif(NODE is None, reason="node runs the window's script")
@pytest.mark.parametrize("here", [True, False])
def test_setup_offers_it_only_with_claude_code_or_codex(tmp_path: Path, here: bool) -> None:
    only_cursor = 'assistants = assistants.filter((one) => one.id === "cursor");'
    result = run_page(
        tmp_path,
        PAGE
        + ("" if here else only_cursor)
        + """
await open();
await click({ action: "setup-step", step: "assistants" });
await settle();
return region("step-main").innerHTML;
""",
    )
    assert ("I dictate to coding agents" in result) is here
