import argparse
import json

import pytest
from test_service import service

from talkies import collections


@pytest.fixture
def setup(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)

    def save(**metadata):
        return instance.store.save(
            mode="meeting",
            text="SECRET RAW TRANSCRIPT",
            audio_path=tmp_path / "secret.wav",
            note_path=None,
            metadata={
                "summary": "Client update <script>alert(1)</script>",
                "notes": "SECRET PERSONAL NOTES",
                **metadata,
            },
        )

    return instance, save, tmp_path / "updates.html"


def ask(instance, action="preview", **kwargs):
    return instance.handle({"command": "collection", "action": action, **kwargs})


def publish(instance, ident, path):
    preview = ask(instance, ids=[ident])
    assert preview["ok"], preview
    result = ask(instance, "create", ids=[ident], path=str(path), revision=preview["revision"])
    assert result["ok"], result
    return preview


def test_preview_then_publish_safe_notes_only_page(setup):
    instance, save, path = setup
    ident = save()
    with instance.store._connect() as connection:
        before = connection.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]
    preview = ask(instance, ids=[ident])
    assert preview["ok"] and not path.exists()
    publish(instance, ident, path)
    page = path.read_text()
    assert "Client update" in page
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "SECRET" not in page and "secret.wav" not in page
    assert "Content-Security-Policy" in page
    with instance.store._connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0] == before


@pytest.mark.parametrize(
    "metadata",
    [
        {"private": True},
        {"summary": ""},
        {"summary_basis": "old-source"},
    ],
)
def test_unavailable_or_stale_writeups_cannot_be_published(setup, metadata):
    instance, save, path = setup
    ident = save(**metadata)
    result = ask(instance, ids=[ident])
    assert not result["ok"]
    assert not path.exists()


@pytest.mark.parametrize("status", ["cancelled", "failed"])
def test_discarded_rows_refused(setup, status):
    instance, save, _ = setup
    ident = save()
    with instance.store._connect() as connection:
        connection.execute("UPDATE transcripts SET status = ? WHERE id = ?", (status, ident))
    assert not ask(instance, ids=[ident])["ok"]


def test_missing_and_duplicate_ids_refused(setup):
    instance, save, _ = setup
    ident = save()
    assert not ask(instance, ids=[ident, ident])["ok"]
    assert not ask(instance, ids=[ident, ident + 100])["ok"]


def test_refresh_requires_new_approval_and_keeps_fixed_membership(setup):
    instance, save, path = setup
    ident = save()
    original = publish(instance, ident, path)
    save(summary="SHOULD NOT APPEAR")
    with instance.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
            (json.dumps({"summary": "Updated approved note"}), ident),
        )
    refused = ask(instance, "refresh", path=str(path), revision=original["revision"])
    assert not refused["ok"] and "Updated approved" not in path.read_text()
    preview = ask(instance, path=str(path))
    assert [item["id"] for item in preview["items"]] == [ident]
    assert ask(instance, "refresh", path=str(path), revision=preview["revision"])["ok"]
    assert "Updated approved" in path.read_text()
    assert "SHOULD NOT APPEAR" not in path.read_text()


def test_private_or_deleted_source_blocks_refresh(setup):
    instance, save, path = setup
    ident = save()
    original = publish(instance, ident, path)
    before = path.read_bytes()
    with instance.store._connect() as connection:
        connection.execute(
            "UPDATE transcripts SET metadata_json = ? WHERE id = ?",
            (json.dumps({"summary": "Do not publish", "private": True}), ident),
        )
    assert not ask(instance, "refresh", path=str(path), revision=original["revision"])["ok"]
    assert path.read_bytes() == before
    with instance.store._connect() as connection:
        connection.execute("DELETE FROM transcripts WHERE id = ?", (ident,))
    assert not ask(instance, path=str(path))["ok"]


def test_never_overwrite_unrelated_or_changed_output(setup):
    instance, save, path = setup
    ident = save()
    preview = ask(instance, ids=[ident])
    path.write_text("unrelated")
    result = ask(instance, "create", ids=[ident], path=str(path), revision=preview["revision"])
    assert not result["ok"] and path.read_text() == "unrelated"
    path.unlink()
    publish(instance, ident, path)
    path.write_text("changed elsewhere")
    result = ask(instance, "refresh", path=str(path), revision=preview["revision"])
    assert not result["ok"] and path.read_text() == "changed elsewhere"


def test_symlink_output_refused(setup):
    instance, save, path = setup
    ident = save()
    preview = publish(instance, ident, path)
    target = path.with_name("other.html")
    target.write_text("other file")
    path.unlink()
    path.symlink_to(target)
    assert not ask(instance, "refresh", path=str(path), revision=preview["revision"])["ok"]
    assert target.read_text() == "other file"


def test_cli_request_is_explicit_and_local(capsys):
    parser = argparse.ArgumentParser()
    collections.add_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["collection", "preview", "--ids", "1", "2"])
    seen = []
    assert collections.run(args, lambda request: seen.append(request) or {"ok": True}) == 0
    assert seen[0]["ids"] == [1, 2]
    assert seen[0]["action"] == "preview"
    assert '"ok": true' in capsys.readouterr().out


def test_collection_cli_does_not_start_audio_daemon(monkeypatch, capsys):
    from talkies import cli

    monkeypatch.setattr(cli, "ask_running", lambda request: {"ok": False, "not_running": True})
    monkeypatch.setattr(cli, "_start_daemon", lambda: pytest.fail("started audio daemon"))
    assert cli.main(["collection", "preview", "--ids", "1"]) == 1
    assert '"not_running": true' in capsys.readouterr().out


def test_output_io_does_not_lock_history(setup, monkeypatch):
    instance, save, path = setup
    original = collections.published.create
    saved = []

    def write(target, data, **options):
        if target == path:
            # A separate store connection must be able to commit during slow file I/O.
            saved.append(save(summary="Another meeting"))
        return original(target, data, **options)

    monkeypatch.setattr(collections.published, "create", write)
    publish(instance, save(), path)
    assert saved and instance.store.get(saved[0])
    assert "Another meeting" not in path.read_text()


def test_relative_path_resolved_before_contacting_service(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parser = argparse.ArgumentParser()
    collections.add_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["collection", "preview", "--path", "updates.html"])
    seen = []
    assert collections.run(args, lambda request: seen.append(request) or {"ok": True}) == 0
    assert seen[0]["path"] == str(tmp_path.resolve() / "updates.html")


def test_a_refresh_keeps_who_may_read_the_page(setup):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    instance.store.update_metadata(ident, {"summary": "Updated approved note"})
    preview = ask(instance, path=str(path))
    assert ask(instance, "refresh", path=str(path), revision=preview["revision"])["ok"]
    assert "Updated approved" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o644
