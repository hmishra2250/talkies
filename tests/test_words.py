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
