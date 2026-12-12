import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lexicon as L  # noqa: E402

REPO = HERE.parents[1]
EXP = REPO.parent / "talkies-experiments"


def test_case_only_preserves_wording_and_lowercase():
    rule = L.exact_rule(("MicroService", "TableTop"))
    assert rule("Use MICROSERVICE today.") == "Use MicroService today."
    assert rule("use microservice today") == "use microservice today"
    assert rule("Use Micro Service today.") == "Use Micro Service today."
    assert rule("Use Microsurvice today.") == "Use Microsurvice today."


def test_exact_join_has_no_approximation_or_lowercase_join():
    rule = L.exact_rule(("MicroService", "TableTop"), joins=True)
    assert rule("Use Micro Service today.") == "Use MicroService today."
    assert rule("Use Micro-Service today.") == "Use MicroService today."
    for text in (
        "Use micro service today.",
        "Use Micro service today.",
        "Use Micro, Service today.",
        "Use Microsurvice today.",
        "Use Micro  Service today.",
    ):
        assert rule(text) == text


def test_conflicting_spellings_abstain():
    for terms in (("TableTop", "Tabletop"), ("Tabletop", "TableTop")):
        rule = L.exact_rule(terms, joins=True)
        assert rule("Use TABLETOP and Table Top.") == "Use TABLETOP and Table Top."


@pytest.mark.parametrize(
    "text",
    [
        "Use --MICROSERVICE now.",
        "Use --name=MICROSERVICE now.",
        "Use /MICROSERVICE/file now.",
        "Use ./MICROSERVICE now.",
        "Use MICROSERVICE.txt now.",
        "Use MICROSERVICE_v2 now.",
        "Use MICROSERVICE3 now.",
        'Use "MICROSERVICE" now.',
        "Use `MICROSERVICE` now.",
        "Use 'MICROSERVICE' now.",
    ],
)
def test_protected_spans_unchanged(text):
    for joins in (False, True):
        assert L.exact_rule(("MicroService",), joins=joins)(text) == text


def test_generic_protection_blocks_fuzzy_literal_edit():
    rule = L.protect(lambda text: text.replace("Microsurvice", "MicroService"))
    assert rule("Use Microsurvice.") == "Use MicroService."
    assert rule("Use /Microsurvice/a.") == "Use /Microsurvice/a."
    assert rule("Use Microsurvice2.") == "Use Microsurvice2."


def test_expansion_comes_from_fixed_docs_only(monkeypatch):
    calls = []

    def read(command, *, text):
        calls.append(command)
        assert text
        return "Public project documents contain GitHub and Parakeet and BananaProduct."

    monkeypatch.setattr(L.subprocess, "check_output", read)
    assert L.expanded_terms(Path("project")) == ("GitHub", "Parakeet")
    assert len(calls) == 4
    assert all(command[:4] == ["git", "-C", "project", "show"] for command in calls)
    assert all(command[-1].startswith(L.BASE_REVISION + ":") for command in calls)


def test_real_build_has_fixed_treatments_and_keeps_controls():
    rules = L.build(EXP, REPO)
    assert tuple(rules) == (
        "off",
        "shipped",
        "guard",
        "case",
        "exact",
        "expanded_case",
        "expanded_exact",
        "expanded_guard",
    )
    text = "Use Micro Service and 15 GB, not 50 GB."
    assert rules["off"](text) == text
    from talkies.text import apply_vocabulary

    terms = L._words(EXP / "run14-vocab/vocabulary.txt")
    assert rules["shipped"](text) == apply_vocabulary(text, terms)
    spec = importlib.util.spec_from_file_location(
        "test_original_guard", EXP / "run14-vocab/harness/vocab_guarded.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert rules["guard"](text) == module.apply_vocabulary_guarded(text, terms)
    result = L.provenance(EXP, REPO)
    assert result["base_revision"] == L.BASE_REVISION
    assert "GitHub" in result["expanded_terms"]
    assert result["system_word_list_sha256"] is None or len(result["system_word_list_sha256"]) == 64


def test_approximate_names_need_separation_from_runner_up():
    def proposal(text):
        return text.replace("Alphaa", "Alphab")

    ambiguous = L.unambiguous(proposal, ("Alphab", "Alphac"))
    assert ambiguous("Use Alphaa.") == "Use Alphaa."
    separated = L.unambiguous(proposal, ("Alphab", "GitHub"))
    assert separated("Use Alphaa.") == "Use Alphab."
    assert separated("Use `Alphaa`.") == "Use `Alphaa`."
