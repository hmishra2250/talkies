import json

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
