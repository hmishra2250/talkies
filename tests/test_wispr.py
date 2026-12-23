from __future__ import annotations

import io
import json
import sqlite3
import wave
from datetime import datetime
from pathlib import Path

import pytest

from talkies import wispr
from talkies.benchmark import load_pairs

HISTORY_SQL = """CREATE TABLE History (
    transcriptEntityId VARCHAR(36), asrText TEXT, formattedText TEXT, editedText TEXT,
    timestamp DATETIME, audio BLOB, screenshot BLOB, status VARCHAR(255), app VARCHAR(255),
    duration FLOAT, language TEXT, isArchived TINYINT(1), pastedText TEXT)"""
DICTIONARY_SQL = """CREATE TABLE Dictionary (
    id VARCHAR(36), phrase VARCHAR(255), replacement VARCHAR(255), teamDictionaryId VARCHAR(36),
    lastUsed DATETIME, frequencyUsed INTEGER, remoteFrequencyUsed INTEGER,
    manualEntry TINYINT(1), createdAt DATETIME, modifiedAt DATETIME, isDeleted TINYINT(1),
    source VARCHAR(255), isSnippet TINYINT(1), observedSource VARCHAR(255),
    isStarred TINYINT(1), replacementHtml TEXT)"""


def wav_bytes(seconds: float = 0.5, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\0\0" * int(seconds * rate))
    return buffer.getvalue()


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "flow.sqlite"
    audio = wav_bytes()
    history = [
        # id, asr, formatted, edited, timestamp, audio, status, archived
        ("a-1", "um hello world", "Hello world.", None, "2026-01-01", audio, "formatted", 0),
        # Wispr copies formattedText into editedText when nothing was edited.
        (
            "a-2",
            "so the plan is",
            "The plan is.",
            "The plan is. ",
            "2026-01-02",
            audio,
            "formatted",
            0,
        ),
        # A real user correction changes the words.
        (
            "a-3",
            "ship it to zeta",
            "Ship it to Zeta.",
            "Ship it to Zetta.",
            "2026-01-03",
            audio,
            "raw_transcript",
            0,
        ),
        ("a-4", "archived words", "Archived words.", None, "2026-01-04", audio, "formatted", 1),
        ("a-5", "", "", None, "2026-01-05", audio, "formatted", 0),
        ("a-6", "never pasted", "Never pasted.", None, "2026-01-06", audio, "dismissed", 0),
        ("a-7", "no audio", "No audio.", None, "2026-01-07", None, "formatted", 0),
        (
            "a-8",
            "bad audio",
            "Bad audio.",
            None,
            "2026-01-08",
            b"not a wav file at all" * 4,
            "formatted",
            0,
        ),
        ("a-9", "failed", "Failed.", None, "2026-01-09", audio, "error", 0),
    ]
    dictionary = [
        ("d1", "Kubernetes", None, 5, 0, 0),
        ("d2", "kubernetes", None, 1, 0, 0),
        ("d3", "imo", "in my opinion", 3, 0, 0),
        ("d4", "my sig", "Best,\nA. Person", 2, 0, 1),
        ("d5", "Gone", None, 9, 1, 0),
        ("d6", "Zetta", None, 0, 0, 0),
        ("d7", "  ", None, 0, 0, 0),
    ]
    with sqlite3.connect(path) as connection:
        connection.execute(HISTORY_SQL)
        connection.execute(DICTIONARY_SQL)
        connection.executemany(
            """INSERT INTO History (transcriptEntityId, asrText, formattedText, editedText,
               timestamp, audio, status, isArchived, duration) VALUES (?,?,?,?,?,?,?,?,1.0)""",
            history,
        )
        connection.executemany(
            """INSERT INTO Dictionary (id, phrase, replacement, frequencyUsed, isDeleted,
               isSnippet, createdAt) VALUES (?,?,?,?,?,?,'2026-01-01')""",
            dictionary,
        )
    connection.close()
    return path


def test_export_writes_wavs_and_loadable_manifest(database: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "bench"

    summary = wispr.export_benchmark(out_dir, database)

    assert summary.exported == 3
    assert summary.reference_sources == {"asr": 2, "edited": 1}
    assert summary.skipped == {
        "archived": 1,
        "empty_reference": 1,
        "status:dismissed": 1,
        "not_wav": 1,
        "status:error": 1,
    }
    assert summary.audio_seconds == pytest.approx(1.5)
    items = json.loads(summary.manifest_path.read_text(encoding="utf-8"))
    assert [item["reference"] for item in items] == [
        "um hello world",
        "so the plan is",
        "Ship it to Zetta.",
    ]
    assert [item["reference_source"] for item in items] == ["asr", "asr", "edited"]
    assert items[0]["audio"] == "audio/wispr-a-1.wav"
    assert (out_dir / items[0]["audio"]).read_bytes() == wav_bytes()

    pairs = load_pairs(summary.manifest_path)
    assert [pair.audio_path for pair in pairs] == [out_dir / item["audio"] for item in items]
    assert all(pair.audio_path.is_file() for pair in pairs)


def test_export_does_not_modify_the_database(database: Path, tmp_path: Path) -> None:
    before = database.read_bytes()

    wispr.export_benchmark(tmp_path / "bench", database)
    wispr.read_dictionary(database)

    assert database.read_bytes() == before
    assert not Path(f"{database}-wal").exists()
    assert not Path(f"{database}-journal").exists()


def test_connection_is_read_only(database: Path) -> None:
    connection = wispr.connect_readonly(database)
    try:
        with pytest.raises(sqlite3.Error):
            connection.execute("DELETE FROM History")
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("preference", "expected"),
    [
        ("auto", ("raw words", "asr")),
        ("asr", ("raw words", "asr")),
        ("formatted", ("Formatted words.", "formatted")),
        ("edited", ("Formatted  words.", "edited")),
    ],
)
def test_choose_reference_ignores_unchanged_edited_text(preference, expected) -> None:
    assert (
        wispr.choose_reference("raw words", "Formatted words.", "Formatted  words. ", preference)
        == expected
    )


def test_choose_reference_falls_back_to_asr_without_edited_text() -> None:
    assert wispr.choose_reference("raw words", "Raw words.", None, "edited") == (
        "raw words",
        "asr",
    )
    with pytest.raises(ValueError):
        list(wispr.iter_clips(Path("unused"), reference="polished"))


def test_read_dictionary_splits_vocabulary_replacements_and_snippets(database: Path) -> None:
    entries = wispr.read_dictionary(database)

    assert entries.vocabulary == ["Kubernetes", "Zetta"]
    assert entries.replacements == {"imo": "in my opinion"}
    assert entries.snippets == {"my sig": "Best,\nA. Person"}
    assert entries.talkies_replacements() == {"imo": "in my opinion"}
    assert entries.talkies_replacements(include_snippets=True)["my sig"] == "Best,\nA. Person"
    assert entries.initial_prompt() == "Glossary: Kubernetes, Zetta, in my opinion."


def test_build_initial_prompt_dedupes_and_respects_limit() -> None:
    assert wispr.build_initial_prompt([]) == ""
    assert wispr.build_initial_prompt(["Alpha", "alpha", " Beta\nGamma "]) == (
        "Glossary: Alpha, Beta Gamma."
    )
    prompt = wispr.build_initial_prompt([f"term{i}" for i in range(100)], max_chars=40)
    assert len(prompt) <= 40
    assert prompt.startswith("Glossary: term0, term1")


def test_replacements_toml_is_valid_and_sorted() -> None:
    import tomllib

    text = wispr.replacements_toml({"imo": "in my opinion", "Alpha": 'say "hi"'})

    assert text.splitlines()[1].startswith('"Alpha"')
    assert tomllib.loads(text)["replacements"] == {"imo": "in my opinion", "Alpha": 'say "hi"'}


def test_cli_entry_point(database: Path, tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "cli-bench"

    assert wispr.main(["--database", str(database), "export-benchmark", str(out_dir)]) == 0
    assert "Wrote 3 clips" in capsys.readouterr().out
    assert (out_dir / "manifest.json").is_file()

    assert wispr.main(["--database", str(database), "dictionary", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["vocabulary"] == ["Kubernetes", "Zetta"]
    assert payload["initial_prompt"].startswith("Glossary:")

    assert wispr.main(["--database", str(database), "dictionary"]) == 0
    output = capsys.readouterr().out
    assert "[replacements]" in output
    assert "1 snippets omitted" in output

    assert wispr.main(["--database", str(tmp_path / "missing.sqlite"), "dictionary"]) == 1


def test_history_keeps_finished_dictations_with_their_final_text(database: Path) -> None:
    history = wispr.read_history(database)
    assert [item.wispr_id for item in history] == ["a-1", "a-2", "a-3", "a-7", "a-8"]
    assert history[2].text == "Ship it to Zetta."  # the user's edit
    assert history[1].text == "The plan is."
    assert history[0].raw_text == "um hello world"
    assert history[0].created_at.tzinfo is not None


def test_history_import_adds_only_what_is_new(database: Path, tmp_path: Path) -> None:
    from talkies.store import TranscriptStore

    store = TranscriptStore(tmp_path / "history.sqlite3")
    assert wispr.import_history(store, database, dry_run=True) == (5, 0)
    assert store.imported_ids("wispr") == set()  # a dry run writes nothing
    assert wispr.import_history(store, database) == (5, 0)
    assert wispr.import_history(store, database) == (0, 5)
    assert store.imported_ids("wispr") == {"a-1", "a-2", "a-3", "a-7", "a-8"}
    zetta = next(row for row in map(store.get, range(1, 6)) if "Zetta" in row["text"])
    assert zetta["status"] == "pasted" and zetta["edited_at"] is None  # not a Talkies fix
    assert json.loads(zetta["metadata_json"])["source"] == "wispr"
    insights = store.insights(days=0, now=datetime(2026, 1, 10).astimezone())
    assert insights["dictations"] == 5


def test_imported_history_does_not_change_what_paste_last_pastes(
    database: Path, tmp_path: Path
) -> None:
    from talkies.store import TranscriptStore

    store = TranscriptStore(tmp_path / "history.sqlite3")
    assert store.last_dictation() is None
    saved = {"audio_path": None, "note_path": None, "metadata": {}}
    today = store.save(mode="dictation", text="said in Talkies today", status="pasted", **saved)
    # Old Wispr dictations arrive afterwards, with newer ids.
    assert wispr.import_history(store, database) == (5, 0)
    assert max(row["id"] for row in store.search()) > today
    assert store.last_dictation()["id"] == today
    assert store.recent(limit=1)[0]["id"] == today  # History is by date, too


def test_app_names_from_bundle_identifiers() -> None:
    assert wispr.app_name("com.tinyspeck.slackmacgap") == "Slack"
    assert wispr.app_name("com.apple.Terminal") == "Terminal"
    assert wispr.app_name(None) is None
    assert wispr.app_name("com.example.NoSuchApp") == "NoSuchApp"


def test_import_wispr_history_from_the_command_line(database: Path, tmp_path, monkeypatch) -> None:
    from talkies import cli
    from talkies.store import TranscriptStore

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert cli.main(["import-wispr", "--database", str(database), "--history"]) == 0
    assert len(TranscriptStore().imported_ids("wispr")) == 5
    assert str(TranscriptStore().database).startswith(str(tmp_path))


def test_dictations_still_in_the_write_ahead_log_are_read(tmp_path: Path) -> None:
    """Wispr Flow running: its newest rows are in ``-wal``, which ``immutable=1`` ignores."""

    path = tmp_path / "flow.sqlite"
    running = sqlite3.connect(path)
    running.execute("PRAGMA journal_mode = WAL")
    running.execute("PRAGMA wal_autocheckpoint = 0")
    running.execute(HISTORY_SQL)
    running.execute(
        "INSERT INTO History (transcriptEntityId, formattedText, timestamp, status) "
        "VALUES ('n-1', 'Said a moment ago.', '2026-01-09', 'formatted')"
    )
    running.commit()
    files = {file.name: file.read_bytes() for file in tmp_path.iterdir()}
    assert files["flow.sqlite-wal"]

    assert [past.text for past in wispr.read_history(path)] == ["Said a moment ago."]

    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == files
    running.close()
