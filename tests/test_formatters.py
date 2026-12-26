import json
import sqlite3

import pytest

from talkies import cli, formatters
from talkies.store import TranscriptStore


@pytest.fixture
def store(tmp_path):
    return TranscriptStore(tmp_path / "history.sqlite3")


def save(store, **changes):
    args = dict(
        mode="dictation",
        text="Final cleaned text",
        raw_text="raw words",
        audio_path=None,
        note_path=None,
        metadata={},
        status="saved",
    )
    args.update(changes)
    return store.save(**args)


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "meeting"},
        {"mode": "note"},
        {"status": "failed"},
        {"status": "cancelled"},
        {"metadata": {"private": True}},
        {"metadata": {"source": "file"}},
        {"text": "  "},
    ],
)
def test_ineligible_rows_emit_nothing(store, changes):
    identity = save(store, **changes)
    assert formatters.select(store, identity) is None
    assert formatters.select(store, None) is None


@pytest.mark.parametrize("metadata", ["{", "null", "[]", '"private"'])
def test_invalid_privacy_metadata_is_excluded(metadata):
    assert (
        formatters.final_text(
            dict(mode="dictation", status="saved", text="secret", metadata_json=metadata)
        )
        is None
    )


def test_latest_walks_past_full_page_of_excluded_rows(store):
    identity = save(store, text="Clean final version", status="pasted")
    for _ in range(102):
        save(store, status="failed", text="Do not emit")
    assert formatters.select(store, None) == "Clean final version"
    assert store.get(identity)["raw_text"] == "raw words"


def test_cli_prints_clean_text_without_starting_service_or_models(store, monkeypatch, capsys):
    identity = save(store)
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)

    def forbidden(*args, **kwargs):
        raise AssertionError("formatter attempted a service or model action")

    for name in ("_first_run", "send_request", "load_config"):
        monkeypatch.setattr(cli, name, forbidden)
    assert cli.main(["format", str(identity)]) == 0
    assert capsys.readouterr().out == "Final cleaned text\n"
    assert cli.main(["format", "--latest"]) == 0
    assert capsys.readouterr().out == "Final cleaned text\n"
    assert store.get(identity)["text"] == "Final cleaned text"


def test_cli_missing_or_conflicting_selection_has_no_stdout(store, monkeypatch, capsys):
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    for args, status in [
        (["format"], 2),
        (["format", "1", "--latest"], 2),
        (["format", "999"], 1),
        (["format", "--latest"], 1),
    ]:
        assert cli.main(args) == status
        assert capsys.readouterr().out == ""


def test_private_selected_id_is_never_printed(store, monkeypatch, capsys):
    identity = save(store, metadata={"private": True})
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    assert cli.main(["format", str(identity)]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Final cleaned" not in output.err
    assert json.loads(store.get(identity)["metadata_json"])["private"] is True


def test_follow_real_database_skips_history_and_emits_new_final_once(store):
    old = save(store)
    session = formatters.Following(store)
    assert session.poll() == []
    waiting = save(store, text="", status="failed")
    private = save(store, metadata={"private": True})
    save(store, metadata={"source": "import"})
    save(store, status="cancelled")
    save(store, mode="meeting")
    first = save(store, text="Final\nline.")
    assert session.poll() == [{"id": first, "text": "Final\nline."}]
    assert session.poll() == []
    store.update_text(waiting, "Completed later")
    store.set_status(waiting, "saved")
    assert session.poll() == [{"id": waiting, "text": "Completed later"}]
    assert session.poll() == []
    assert old < waiting < private < first


@pytest.mark.parametrize("error", [KeyboardInterrupt, BrokenPipeError])
def test_follow_cli_stops_cleanly(store, monkeypatch, capsys, error):
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)

    def stop(_store):
        raise error()

    monkeypatch.setattr(formatters, "follow", stop)
    assert cli.main(["format", "--follow"]) == 0
    assert capsys.readouterr().out == ""


def test_follow_is_exclusive_and_json_lines_escape_newlines(store, monkeypatch, capsys):
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    assert cli.main(["format", "--latest", "--follow"]) == 2
    capsys.readouterr()
    original = formatters.Following.poll

    def poll(session):
        save(store, text="first\nsecond")
        return original(session)

    monkeypatch.setattr(formatters.Following, "poll", poll)

    def stop(_seconds):
        raise KeyboardInterrupt()

    monkeypatch.setattr(formatters.time, "sleep", stop)
    assert cli.main(["format", "--follow"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["text"] == "first\nsecond"


def test_follow_advances_past_completed_rows_and_drops_deleted_retries(store):
    session = formatters.Following(store)
    retry = save(store, text="", status="failed")
    last = save(store)
    assert session.poll() == [{"id": last, "text": "Final cleaned text"}]
    assert session.after == last and session.pending == [retry]
    with store._connect() as connection:
        connection.execute("DELETE FROM transcripts WHERE id = ?", (retry,))
    store.update_text(last, "Revised in History")
    assert session.poll() == []
    assert not session.pending


def test_follow_goes_on_when_history_is_locked_for_a_while(store, monkeypatch, capsys):
    connect = sqlite3.connect
    monkeypatch.setattr(
        formatters.sqlite3, "connect", lambda *a, **k: connect(*a, **{**k, "timeout": 0.01})
    )
    writer = connect(store.database, isolation_level=None)
    ticks = 0

    def sleep(_seconds):
        nonlocal ticks
        ticks += 1
        if ticks == 1:  # following has begun
            save(store, text="Said while it was locked")
            writer.execute("BEGIN EXCLUSIVE")
        elif ticks == 3:
            assert capsys.readouterr().out == ""
            writer.execute("COMMIT")
        elif ticks == 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(formatters.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        formatters.follow(store)
    writer.close()
    assert json.loads(capsys.readouterr().out)["text"] == "Said while it was locked"
