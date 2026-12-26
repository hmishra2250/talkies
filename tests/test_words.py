"""Words of the dictionary changed several at a time, and where each came from (words.py)."""

import json
import stat
from pathlib import Path

import pytest
from test_service import service

from talkies import dashboard, words
from talkies.config import load_config, state_dir


def change(daemon, **request) -> dict:
    return daemon.handle({"command": "change_words", **request})


def test_a_word_is_renamed_with_its_forms_in_one_save(tmp_path: Path, monkeypatch) -> None:
    daemon = service(tmp_path, monkeypatch)
    assert change(daemon, set={"cube control": "kubectl", "kube": "kubectl"})["ok"]
    answer = change(daemon, set={"cube  control": "Kubectl"}, remove=["KUBE"])
    assert answer == {"ok": True}
    assert load_config().replacements == {"cube control": "Kubectl"} == daemon.config.replacements


def test_one_that_can_not_be_kept_changes_nothing(tmp_path: Path, monkeypatch) -> None:
    daemon = service(tmp_path, monkeypatch)
    change(daemon, set={"pria": "Priya"})
    answer = change(daemon, set={"Okta": "Okta", "x" * 101: "long"}, remove=["pria"])
    assert not answer["ok"] and "100 characters" in answer["error"]
    assert daemon.config.replacements == {"pria": "Priya"}
    assert not change(daemon, set=["Okta"])["ok"]
    many = {f"word{n}": "x" for n in range(2001)}
    assert "2,000" in change(daemon, set=many)["error"]


def test_a_learned_word_says_so_until_it_is_changed(tmp_path: Path, monkeypatch) -> None:
    daemon = service(tmp_path, monkeypatch)
    change(daemon, set={"tomash": "Tomasz"}, source="fix")
    change(daemon, set={"Okta": "Okta"})
    change(daemon, set={"ver sell": "Vercel"}, source="found")
    now = daemon.config.replacements
    assert words.origins(now) == {"tomash": "fix", "ver sell": "found"}
    kept = state_dir() / "word-origins.json"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    # Changed by hand it is the user's own, and a word deleted leaves no trace at the next note.
    change(daemon, set={"tomash": "Tomáš"}, remove=["ver sell"])
    assert words.origins(daemon.config.replacements) == {}
    change(daemon, set={"note": "Notion"}, source="fix")
    assert list(json.loads(kept.read_text())) == ["note"]


def test_an_imported_word_says_which_app_it_came_from(tmp_path: Path, monkeypatch) -> None:
    daemon = service(tmp_path, monkeypatch)
    change(daemon, set={"pria": "Priya", "own": "Own"})
    ledger = {"version": 1, "apps": {"superwhisper": {"replacements": {"pria": "Priya"}}}}
    (state_dir() / "imports.json").write_text(json.dumps(ledger))
    context = dashboard._DashboardContext.from_target(daemon)
    shown = {entry["phrase"]: entry.get("from") for entry in context.settings()["replacements"]}
    assert shown == {"pria": "Superwhisper", "own": None}


@pytest.mark.parametrize("damaged", ["", "[]", '{"a": 1}', '{"a": ["b"]}'])
def test_a_damaged_note_is_no_note(tmp_path: Path, monkeypatch, damaged: str) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    state_dir().mkdir(parents=True, exist_ok=True)
    (state_dir() / "word-origins.json").write_text(damaged)
    assert words.origins({"a": "1"}) == {}


# --- added by an AI assistant ---------------------------------------------------------------------


def add(daemon, *given, agent: str = "Claude Code") -> dict:
    return daemon.handle({"command": "add_words", "words": list(given), "agent": agent})


@pytest.fixture
def allowing(tmp_path: Path, monkeypatch):
    daemon = service(tmp_path, monkeypatch)
    daemon.config.behavior.mcp_allow_changes = True
    monkeypatch.setattr(words, "common_word", {"cube", "control", "ten", "twenty"}.__contains__)
    return daemon


def test_an_assistant_adds_words_only_while_the_user_lets_it(allowing) -> None:
    allowing.config.behavior.mcp_allow_changes = False
    refused = add(allowing, {"written": "Kestravo"})
    assert not refused["ok"] and "rename speakers, add notes and add words" in refused["error"]
    assert allowing.config.replacements == {}


def test_an_assistants_words_say_whose_they_are_and_go_like_any_other(allowing) -> None:
    answer = add(allowing, {"written": "kubectl", "heard": ["cube  control", "Kubectl"]})
    assert answer == {"ok": True, "added": ["kubectl"], "kept": []}
    now = {"kubectl": "kubectl", "cube control": "kubectl"}
    assert load_config().replacements == now == allowing.config.replacements
    context = dashboard._DashboardContext.from_target(allowing)
    shown = {entry["phrase"]: entry.get("from") for entry in context.settings()["replacements"]}
    assert shown == dict.fromkeys(now, "Claude Code")
    assert change(allowing, remove=list(now))["ok"] and allowing.config.replacements == {}
    add(allowing, {"written": "Okta"}, agent="fix")  # a client by the name of another source
    assert words.origins(allowing.config.replacements) == {"Okta": "an AI assistant"}


def test_a_name_that_is_an_everyday_word_is_written_only_for_what_is_heard(allowing) -> None:
    """Control the product, or every "control" the user says would get a capital."""

    assert add(allowing, {"written": "Control", "heard": ["con troll"]})["added"] == ["Control"]
    assert allowing.config.replacements == {"con troll": "Control"}


def test_an_assistant_never_changes_a_word_the_user_has(allowing) -> None:
    change(allowing, set={"pria": "Priya", "GitHub": "GitHub"})
    answer = add(
        allowing,
        {"written": "Prea", "heard": ["Pria"]},
        {"written": "GitHub"},
        {"written": "github"},
    )
    assert answer == {"ok": True, "added": ["Prea"], "kept": ["Pria", "github"]}
    assert allowing.config.replacements == {"pria": "Priya", "GitHub": "GitHub", "Prea": "Prea"}


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"written": "Atlas", "heard": ["ten"]}, "“ten” is an everyday word"),
        ({"written": "Atlas", "heard": ["Ten."]}, "“Ten.” is an everyday word"),
        ({"written": "Ten"}, "“Ten” is an everyday word"),
        ({"written": "twenty", "heard": ["ten control"]}, "only names and terms"),
        ({"written": "x" * 61}, "1–60 characters"),
        ({"written": "Atlas", "heard": ["y" * 101]}, "1–100 characters"),
        ({"written": "Atlas\x1b[2J"}, "on one line"),
        ({"written": "", "heard": ["atlas"]}, "1–60 characters"),
        ({"written": "100", "heard": ["Atlas"]}, "with a letter in it"),
        ({"written": "Atlas", "heard": "atlas"}, "a list of how it is heard"),
        ({"written": "Atlas", "heard": [f"at {n} las" for n in range(11)]}, "at most 10"),
        ("Atlas", "how it is written"),
    ],
)
def test_one_an_assistant_may_not_add_adds_none(allowing, given, why) -> None:
    answer = add(allowing, {"written": "Kestravo"}, given)
    assert not answer["ok"] and why in answer["error"]
    assert allowing.config.replacements == {}
    assert "200 words" in add(allowing, *[{"written": f"Name{n}"} for n in range(201)])["error"]
    assert not add(allowing)["ok"]
