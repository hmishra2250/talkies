import hashlib
import json

import pytest
from test_files import Engine, wait, write_wav
from test_service import service

from talkies import cli, recording_inbox
from talkies.store import is_private


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    t = service(tmp_path, monkeypatch)
    t.transcriber = Engine()
    monkeypatch.setattr(t, "model_ready", lambda: True)
    monkeypatch.setattr(recording_inbox.time, "time", lambda: 10**11)

    def decode(source, target, **kwargs):
        assert source.read_bytes().startswith(b"sound")
        write_wav(target, 2)
        return 2

    monkeypatch.setattr("talkies.files.decode.to_wav", decode)
    folder = tmp_path / "phone"
    folder.mkdir()
    yield t, folder
    t.files.close()


def scan(t, folder, apply=False):
    value = t.handle(
        {"command": "recording_inbox", "action": "scan", "folder": str(folder), "apply": apply}
    )
    assert value["ok"]
    return wait(
        lambda: (r if not r["running"] else None) if (r := t.recording_inbox.command({})) else None
    )


def test_preview_then_import_private_preserves_sources_and_deduplicates(inbox):
    t, folder = inbox
    path = folder / "Phone memo.M4A"
    path.write_bytes(b"sound from a phone")
    duplicate = folder / "renamed.wav"
    duplicate.write_bytes(path.read_bytes())
    preview = scan(t, folder)
    assert {r["state"] for r in preview["items"]} == {"ready"}
    assert not t.store.recent()
    result = scan(t, folder, True)
    assert sorted(r["state"] for r in result["items"]) == ["already imported", "done"]
    row = t.store.recent()[0]
    assert is_private(row)
    assert (
        json.loads(row["metadata_json"])["inbox_sha256"]
        == hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert path.read_bytes() == duplicate.read_bytes() == b"sound from a phone"
    assert {r["state"] for r in scan(t, folder, True)["items"]} == {"already imported"}


def test_recent_incomplete_empty_and_symlink_files_wait_or_stay_out(inbox, monkeypatch):
    t, folder = inbox
    (folder / "part.m4a.download").write_bytes(b"sound")
    (folder / ".hidden.m4a").write_bytes(b"sound")
    (folder / "empty.mp3").write_bytes(b"")
    path = folder / "recent.mp3"
    path.write_bytes(b"sound")
    (folder / "linked.mp3").symlink_to(path)
    (folder / "subfolder").mkdir()
    monkeypatch.setattr(recording_inbox.time, "time", lambda: path.stat().st_mtime + 1)
    rows = scan(t, folder, True)["items"]
    assert not any(r["name"] in {"part.m4a.download", "linked.mp3", ".hidden.m4a"} for r in rows)
    assert next(r for r in rows if r["name"] == "recent.mp3")["state"] == "waiting"
    assert next(r for r in rows if r["name"] == "empty.mp3")["state"] == "skipped"


def test_failed_decode_can_retry_and_success_receipt_survives_row_deletion(inbox, monkeypatch):
    t, folder = inbox
    path = folder / "broken.wav"
    path.write_bytes(b"bad audio")
    failed = scan(t, folder, True)
    assert failed["items"][0]["state"] == "failed"
    path.write_bytes(b"sound repaired")
    assert scan(t, folder, True)["items"][0]["state"] == "done"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with t.store._connect() as connection:
        connection.execute("DELETE FROM transcripts")
    assert recording_inbox.known(t.store, digest)
    assert scan(t, folder, True)["items"][0]["state"] == "already imported"


def test_crash_receipt_is_recovered_from_saved_metadata(inbox):
    t, folder = inbox
    digest = hashlib.sha256(b"old source").hexdigest()
    t.store.save(
        mode="meeting",
        text="Heard locally",
        audio_path=None,
        note_path=None,
        metadata={"inbox_sha256": digest, "private": True},
    )
    assert recording_inbox.known(t.store, digest)
    with t.store._connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM recording_inbox WHERE sha256=?", (digest,)
        ).fetchone()


def test_changed_source_never_reaches_file_job(inbox, monkeypatch):
    t, folder = inbox
    path = folder / "changing.wav"
    path.write_bytes(b"sound first")
    original = t.files.receive

    def change(key, source, length):
        path.write_bytes(b"sound other")
        return original(key, source, length)

    monkeypatch.setattr(t.files, "receive", change)
    result = scan(t, folder, True)
    assert result["items"][0]["state"] == "failed"
    assert not t.store.recent()


def test_receipt_failure_does_not_lose_the_saved_recording(inbox, monkeypatch):
    import sqlite3

    t, folder = inbox
    (folder / "memo.wav").write_bytes(b"sound from phone")
    original = recording_inbox.remember

    def unavailable(*_args):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(recording_inbox, "remember", unavailable)
    result = scan(t, folder, True)
    assert result["items"][0]["state"] == "done"
    assert len(t.store.recent()) == 1
    monkeypatch.setattr(recording_inbox, "remember", original)
    assert scan(t, folder, True)["items"][0]["state"] == "already imported"


def test_cli_and_invalid_options(inbox):
    t, folder = inbox
    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--watch"])
    assert recording_inbox.run(args, lambda _: pytest.fail("must not ask")) == 2
    for settle in [0, float("nan"), -1]:
        assert not t.handle(
            {
                "command": "recording_inbox",
                "action": "scan",
                "folder": str(folder),
                "settle": settle,
            }
        )["ok"]
    link = folder.parent / "folderlink"
    link.symlink_to(folder)
    assert not t.handle({"command": "recording_inbox", "action": "scan", "folder": str(link)})["ok"]
