"""Hex vocabulary files are read as data, with the preferred spelling kept intact."""

import json

import pytest

from talkies.importers import hex_words
from talkies.importers.base import ImportProblem, Left, Settings


def decode(value):
    out = Settings(Left())
    hex_words.read(json.dumps(value).encode(), out)
    return out


def document(**parts):
    return {"format": "hex.words", "version": 1, **parts}


def test_words_and_aliases_keep_their_direction_and_explicit_rules_win():
    out = decode(
        document(
            vocabulary=[
                {"term": "KestrelWorks", "soundsLike": ["kestrel works", "Atlas"]},
                {"term": "Atlas", "soundsLike": ["at lass"]},
            ],
            replacements=[{"heard": "kestrel works", "write": "Kestrel Works Ltd"}],
        )
    )
    assert out.words == {"KestrelWorks": "KestrelWorks", "Atlas": "Atlas"}
    assert out.replacements == {
        "kestrel works": "Kestrel Works Ltd",
        "at lass": "Atlas",
    }


def test_empty_replacements_and_hidden_entries_are_explained():
    out = decode(
        document(
            vocabulary=[{"term": "bad\u202ename"}, {"term": "Valid", "soundsLike": ["ok\u200b"]}],
            replacements=[{"heard": "um", "write": ""}],
        )
    )
    assert out.words == {"Valid": "Valid"}
    assert out.replacements == {}
    assert out.left.lines()
    assert any("writes nothing" in line for line in out.left.lines())


@pytest.mark.parametrize(
    "data",
    [
        b'{"format":"hex.words","format":"hex.words","version":1}',
        b'{"format":"hex.words","version":NaN}',
        b'{"format":"hex.words","version":1,"extra":1e400}',
        b'{"format":"hex.words","version":1,"extra":"\\ud800"}',
        b'{"format":"hex.words","version":true}',
        b'{"format":"hex.words","version":2}',
        b'{"format":"other","version":1}',
        b'{"format":"hex.words","version":1,}',
        b"\xff",
        b"[" * 10000,
    ],
)
def test_refused_file_adds_nothing(data):
    out = Settings(Left())
    out.word("Existing")
    with pytest.raises(ImportProblem):
        hex_words.read(data, out)
    assert out.words == {"Existing": "Existing"}
    assert out.replacements == {}


def test_bom_and_integral_version_work():
    out = Settings(Left())
    hex_words.read(b"\xef\xbb\xbf" + json.dumps(document(version=1.0)).encode(), out)
    assert out.words == {}


def test_invalid_parts_and_bad_entries_are_counted_without_running_them():
    out = decode(document(vocabulary=[7, {"term": "Good", "soundsLike": "bad"}], replacements="no"))
    assert out.words == {"Good": "Good"}
    assert len(out.left.lines()) >= 2


def test_space_sensitive_replacement_is_not_silently_changed():
    out = decode(document(replacements=[{"heard": "padding", "write": "  keep  "}]))
    assert out.replacements == {}
    assert any("spaces" in line for line in out.left.lines())


def test_shared_term_helper_reserves_all_terms_before_aliases():
    out = Settings(Left())
    hex_words.add_terms(out, [("Preferred", ["Later"]), ("Later", ["lay ter"])])
    assert out.words == {"Preferred": "Preferred", "Later": "Later"}
    assert out.replacements == {"lay ter": "Later"}


def test_term_helper_stays_bounded_at_dictionary_capacity(monkeypatch):
    monkeypatch.setattr(hex_words, "MAX_DICTIONARY", 2)
    out = Settings(Left())
    hex_words.add_terms(out, ((f"Term{i}", []) for i in range(1000)))
    assert out.words == {"Term0": "Term0", "Term1": "Term1"}
    assert out.left.lines() == ["998 Hex entries past the dictionary entry limit"]


def test_alias_collisions_keep_the_first_meaning():
    out = Settings(Left())
    hex_words.add_terms(out, [("First", ["shared"]), ("Second", ["SHARED"])])
    assert out.replacements == {"shared": "First"}
    assert any("conflicts" in line for line in out.left.lines())


def test_unsupported_explicit_deletion_cannot_become_a_vocabulary_alias():
    out = decode(
        document(
            replacements=[{"heard": "um", "write": ""}],
            vocabulary=[{"term": "Umbra", "soundsLike": ["um"]}],
        )
    )
    assert out.words == {"Umbra": "Umbra"}
    assert out.replacements == {}
    assert any("unsupported explicit replacement" in line for line in out.left.lines())
