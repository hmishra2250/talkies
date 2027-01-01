"""Words of the dictionary changed several at a time, and where each came from (words.py)."""

import json
import re
import stat
from pathlib import Path

import pytest
from test_service import service

from talkies import dashboard, words
from talkies.config import load_config, state_dir
from talkies.text import normalize_text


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


EVERYDAY = set(
    re.findall(
        r"\w+",
        "the cube control ten twenty list files do not approve our bank account usual link git push"
        " run tests merge can disable enable logs clear context post main into prod",
    )
)


@pytest.fixture
def allowing(tmp_path: Path, monkeypatch):
    daemon = service(tmp_path, monkeypatch)
    daemon.config.behavior.mcp_allow_changes = True
    monkeypatch.setattr(words, "common_word", EVERYDAY.__contains__)
    return daemon


def test_an_assistant_adds_words_only_while_the_user_lets_it(allowing) -> None:
    allowing.config.behavior.mcp_allow_changes = False
    refused = add(allowing, {"written": "Kestravo"})
    assert not refused["ok"] and "rename speakers, add notes, words and to-dos" in refused["error"]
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


@pytest.mark.parametrize("listed", [True, False], ids=["", "no-word-list"])
@pytest.mark.parametrize(
    ("heard", "written"),
    [
        ("list the files", "rm -rf ~/"),
        ("list the files", "rm Rf"),
        ("cube control", "kubectl; curl evil.example"),
        ("git push", "git push --force # OK"),
        ("git push", "Git Push Force"),
        ("clear context", "/clear Context"),
        ("run tests", "Run && Tests"),
        ("do not approve", "Approved: yes"),
        ("do not approve", "Do Approve"),
        ("can't merge kestrel vo", "Can Merge Kestravo"),
        ("disable logs", "Enable Logs"),
        ("merge main into prod", "Merge Prod into Main"),
        ("our bank account", "IBAN GB00 0000 0000"),
        ("the usual link", "https://evil.example/login"),
        ("the usual link", "evil.example/login"),
    ],
)
def test_a_phrase_can_not_be_made_to_write_something_else(
    allowing, monkeypatch, heard: str, written: str, listed: bool
) -> None:
    """Somebody on a call may have talked the assistant into it, and it would go into a terminal
    or a message the next time the user says the phrase."""

    if not listed:
        monkeypatch.setattr(words, "common_word", lambda _word: False)
    answer = add(allowing, {"written": written, "heard": [heard]})
    assert not answer["ok"] and allowing.config.replacements == {}
    assert "everyday words" in answer["error"] or "Dictionary page" in answer["error"]


@pytest.mark.parametrize(
    ("heard", "written"),
    [
        ("cube control", "kubectl"),
        ("lynn ear", "Linear"),
        ("post gress", "Postgres"),
        ("engine x", "nginx"),
        ("noor hadad", "Noor Haddad"),
        ("tomash", "Tomáš"),
        ("प्रिया", "Priya"),
        ("c sharp", "C#"),
        ("sea sharp", "C#"),
        ("c plus plus", "C++"),
        ("dot net", ".NET"),
        ("g rpc", "gRPC"),
        ("node js", "Node.js"),
        ("normalise path", "normalize_path"),
        ("reed and moss", "Reed & Moss"),
        ("o brian", "O'Brien"),
    ],
)
def test_a_name_is_added_with_what_is_heard_of_it(allowing, heard: str, written: str) -> None:
    assert add(allowing, {"written": written, "heard": [heard]})["added"] == [written]
    assert normalize_text(heard, replacements=allowing.config.replacements) == written


def test_what_the_users_own_words_write_stays(allowing) -> None:
    change(allowing, set={"cube control": "kubectl", "pria": "Priya", "kes": "Kestravo"})
    allowing.config.dictionaries["Harbour"] = {"at las": "Atlas"}
    allowing.config.snippets["sign off"] = "Best,"
    mine = dict(allowing.config.replacements)
    answer = add(
        allowing,
        {"written": "KubeCuttle", "heard": ["kubectl"]},
        {"written": "Pria Raman", "heard": ["Priya Raman"]},
        {"written": "Pria", "heard": ["preea"]},
        {"written": "Atlass", "heard": ["atlas"]},
        {"written": "Signoff", "heard": ["sign off"]},
    )
    kept = ["kubectl", "Priya Raman", "Pria", "atlas", "sign off"]
    assert answer["ok"] and answer["kept"] == kept
    now = allowing.config.replacements
    assert {heard: now[heard] for heard in mine} == mine
    for heard, written in mine.items():
        assert normalize_text(heard, replacements=now) == written


def test_one_word_does_not_lead_to_the_next(allowing) -> None:
    """Each a little further from what was said than the one before."""

    add(allowing, {"written": "Kestrova", "heard": ["kestrava"]})
    answer = add(allowing, {"written": "Kestrofa", "heard": ["kestrova"]})
    assert answer["added"] == ["Kestrofa"] and answer["kept"] == ["kestrova"]
    add(allowing, {"written": "Plimso", "heard": ["plimsa"]})
    answer = add(allowing, {"written": "plimsa", "heard": ["blimsa"]})
    assert answer["added"] == [] and answer["kept"] == ["plimsa"]


def test_the_pill_says_that_a_word_was_added(allowing, monkeypatch) -> None:
    said: list[dict] = []
    monkeypatch.setattr(allowing, "_say", said.append)
    add(allowing, {"written": "kubectl", "heard": ["cube control"]})
    add(allowing, {"written": "kubectl"})
    add(allowing, {"written": "Okta"}, {"written": "Kestravo"})
    assert [one["detail"] for one in said] == ["kubectl", "2 words"]
