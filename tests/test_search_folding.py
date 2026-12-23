"""Search finds a name however it is written: "Élodie", "elodie" and "ELODIE" are one name, and
"Straße" is "strasse". The same folding is used by Ask, History's search and the MCP server."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from urllib.request import Request, urlopen

import pytest
from test_ask import FakeProvider, _asking, _meeting
from test_dashboard import KEY, TOKEN

from talkies import mcp
from talkies.dashboard import start_dashboard
from talkies.fold import fold, fold_find
from talkies.store import TranscriptStore


def test_fold_ignores_case_accents_and_compatibility_forms() -> None:
    assert fold("Élodie") == fold("ELODIE") == fold("elodie") == "elodie"
    assert fold("Straße") == fold("STRASSE") == "strasse"
    assert fold("ﬁnal") == "final"  # the ligature is two letters
    assert fold("Zoë and Chloé") == "zoe and chloe"
    # Accents written as separate combining marks fold the same as composed ones.
    assert fold("Élodie") == "elodie"
    # Scripts whose vowel signs are letters keep them.
    assert fold("नमस्ते") == "नमस्ते"


def test_half_an_emoji_is_left_out_of_what_is_compared(tmp_path: Path) -> None:
    assert fold("Zoë \ud83d") == "zoe " and fold("Zoë 😀") == "zoe 😀"
    assert fold_find("Zoë \ud83dMarsh", "marsh") == (5, 10)
    store = TranscriptStore(tmp_path / "history.sqlite3")
    said = {"text": "Good 😀 morning", "audio_path": None, "note_path": None, "metadata": {}}
    store.save(mode="dictation", **said)
    assert len(store.search(query="morning\ud83d")) == len(store.search(query="😀")) == 1
    assert store.search(query="\ud83d") == []


def test_fold_find_points_into_the_original_text() -> None:
    text = "Then Élodie approved the contract"
    start, end = fold_find(text, "elodie")
    assert text[start:end] == "Élodie"
    start, end = fold_find("Bahnhof Straße 5", "STRASSE")
    assert "Bahnhof Straße 5"[start:end] == "Straße"
    assert fold_find("nothing here", "elodie") is None


# Ask, through the service command


@pytest.mark.parametrize(
    ("question", "said"),
    [
        # The name is the question's only distinctive word.
        ("What about Élodie?", "Élodie approved the contract on Friday."),
        ("What about elodie?", "Élodie approved the contract on Friday."),
        ("What about ÉLODIE?", "élodie approved the contract on Friday."),
        ("What about Elodie?", "Élodie approved the contract on Friday."),
        ("What about Straße?", "The new office is on Straße 5."),
        ("What about STRASSE?", "The new office is on Straße 5."),
        ("What about straße?", "The new office is on Strasse 5."),
    ],
)
def test_ask_finds_names_whatever_their_case_and_accents(
    tmp_path: Path, monkeypatch, question: str, said: str
) -> None:
    provider = FakeProvider("Yes [M1].")
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, said)
    _meeting(instance, "Lunch orders and the parking rota.")
    answer = instance.handle({"command": "ask_meetings", "question": question})
    assert answer["ok"] and not answer.get("no_match"), answer
    assert [source["id"] for source in answer["sources"]] == [meeting]
    [(_, prompt)] = provider.calls
    assert said in prompt  # sent as it was said, not folded


def test_ask_finds_meetings_saved_before_search_was_folded(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("Yes [M1].")
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "Élodie approved the contract.")
    # As an older Talkies left it: no folded text kept for the row.
    with sqlite3.connect(instance.store.database) as connection:
        connection.execute("UPDATE transcripts SET search_text = NULL")
    answer = instance.handle({"command": "ask_meetings", "question": "What about elodie?"})
    assert [source["id"] for source in answer["sources"]] == [meeting]


# The store, History and the MCP server


def _save(store: TranscriptStore, mode: str, text: str, **kwargs) -> int:
    return store.save(mode=mode, text=text, audio_path=None, note_path=None, metadata={}, **kwargs)


def _old_database(path: Path) -> None:
    """A history as Talkies left it before search was folded."""

    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE transcripts (
                id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL,
                text TEXT NOT NULL, audio_path TEXT, note_path TEXT, metadata_json TEXT NOT NULL
            )"""
        )
        for mode, text in (
            ("meeting", "Élodie approved the contract."),
            ("dictation", "Send it to the Straße office."),
        ):
            connection.execute(
                "INSERT INTO transcripts(created_at, mode, text, metadata_json) "
                "VALUES('2026-01-01T00:00:00+00:00', ?, ?, '{}')",
                (mode, text),
            )


def test_existing_history_is_folded_when_opened(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    _old_database(database)
    store = TranscriptStore(database)
    assert [row["id"] for row in store.search(query="ELODIE")] == [1]
    assert [row["id"] for row in store.search(query="strasse")] == [2]
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM transcripts WHERE search_text IS NULL"
        ).fetchone() == (0,)


def test_a_changed_text_is_searched_as_it_is_now(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = _save(store, "dictation", "Ask Zoë about it")
    assert [row["id"] for row in store.search(query="zoe")] == [item]
    store.update_text(item, "Ask Chloé about it")
    assert store.search(query="zoe") == []
    assert [row["id"] for row in store.search(query="CHLOE")] == [item]
    # Changed by something that doesn't know the folded column (an older Talkies).
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET text = 'Ask Renée' WHERE id = ?", (item,))
    assert store.search(query="chloe") == []
    assert [row["id"] for row in store.search(query="renee")] == [item]


def test_raw_text_is_searched_folded_too(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = _save(store, "dictation", "Ask her about it", raw_text="Ask Élodie about it")
    assert [row["id"] for row in store.search(query="elodie")] == [item]


def test_a_literal_percent_or_underscore_is_still_literal(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = _save(store, "dictation", "Up 50% on file_name")
    _save(store, "dictation", "Up 500 on filename")
    assert [row["id"] for row in store.search(query="50%")] == [item]
    assert [row["id"] for row in store.search(query="file_name")] == [item]


def test_history_search_folds_through_the_dashboard(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    item = _save(store, "dictation", "Thank Élodie for the Straße map")
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        for query in ("elodie", "%C3%89LODIE", "strasse"):
            request = Request(f"{handle.url}api/history?query={query}", headers=KEY)
            with urlopen(request, timeout=5) as response:
                items = json.loads(response.read())["items"]
            assert [found["id"] for found in items] == [item], query
    finally:
        handle.shutdown()


def test_mcp_search_folds_and_quotes_the_match(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    database = tmp_path / "history.sqlite3"
    store = TranscriptStore(database)
    meeting = _save(store, "meeting", "Long intro. " * 20 + "Then Élodie approved it. " + "x " * 50)
    server = mcp.Server(store=mcp.ReadOnlyStore(database), request=lambda _payload: {})
    text, structured = server.search_transcripts({"query": "elodie"})
    [item] = structured["items"]
    assert item["id"] == meeting and "Élodie approved it" in item["snippet"]
    assert text.startswith(mcp.UNTRUSTED_NOTICE + "\n\n1 match for 'elodie'")


def test_mcp_search_reads_a_history_not_yet_folded(tmp_path: Path) -> None:
    """The MCP server opens the history read-only: rows not folded yet are folded as searched."""

    database = tmp_path / "history.sqlite3"
    shutil.copyfile(
        Path(__file__).with_name("fixtures") / "history-before-folders.sqlite3", database
    )
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE transcripts SET text = 'Élodie ships the beta' WHERE id = 4")
    readonly = mcp.ReadOnlyStore(database)
    assert [row["id"] for row in readonly.search(query="ELODIE")] == [4]
    store = TranscriptStore(database)  # brought up to date
    _save(store, "meeting", "Then Zoë spoke.")
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE transcripts SET search_text = NULL")
    assert [row["id"] for row in readonly.search(query="zoe")] == [7]
    with sqlite3.connect(database) as connection:  # read-only: left as it was
        assert connection.execute(
            "SELECT count(*) FROM transcripts WHERE search_text IS NOT NULL"
        ).fetchone() == (0,)


def test_fold_find_traces_letters_whose_marks_fold_with_them() -> None:
    # Search folds the whole text, so a mark composes with its letter: so must the quote.
    text = "intro " * 30 + "ガラス and 한 later"
    for query in ("ガ", "한"):
        found = fold_find(text, query)
        assert found is not None and 175 <= found[0] <= found[1] <= 192, query


def test_a_query_of_only_accents_finds_nothing(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _save(store, "dictation", "Élodie")
    assert store.search(query="́") == []


def test_a_match_never_spans_the_text_and_the_text_first_heard(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    _save(store, "dictation", "hello", raw_text="raw")
    assert store.search(query="hello\nraw") == []
    assert store.search(query="hello\x1fraw") == []


def test_folding_is_done_a_batch_at_a_time(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for number in range(50):
        _save(store, "dictation", f"Zoë {number}")
    with sqlite3.connect(store.database) as connection:
        connection.execute("UPDATE transcripts SET search_text = NULL")
    store._FILL_BATCH = 2
    # Every row is found; this search kept the folded text of five batches, the rest next time.
    assert len(store.search(query="zoe", limit=100)) == 50
    with sqlite3.connect(store.database) as connection:
        left = connection.execute("SELECT count(*) FROM transcripts WHERE search_text IS NULL")
        assert left.fetchone() == (40,)


def test_an_unmigrated_history_read_only_still_has_stats_and_insights(tmp_path: Path) -> None:
    database = tmp_path / "history.sqlite3"
    shutil.copyfile(
        Path(__file__).with_name("fixtures") / "history-before-folders.sqlite3", database
    )
    readonly = mcp.ReadOnlyStore(database)
    stats = readonly.stats()
    assert stats["count"] == 5 and stats["total_words"] == 9  # as History shows it
    assert readonly.insights(days=0)["words"] >= 9
