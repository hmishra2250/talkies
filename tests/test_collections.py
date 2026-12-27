import argparse
import json
import threading

import pytest
from test_service import service

from talkies import collections, ledger, outbound, published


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


TAKE_OFF = "Talkies can’t take it back: write the page again without it, or delete the file."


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


def test_what_a_command_prints_as_json_is_shown_not_obeyed(capsys):
    """A meeting's title is whoever sent the invitation's: a terminal takes U+009B for an escape
    code, U+202E turns the line around, and half a letter can't be printed at all."""

    answer = {"ok": True, "title": "Pri\x1b[2Jya\x9b2J \u202eRaman\x7f \ud83d प्रिया"}
    assert published.said(answer) == 0
    out = capsys.readouterr().out
    assert not set("\x1b\x9b\u202e\x7f\ud83d") & set(out) and "प्रिया" in out
    assert json.loads(out) == answer
    assert published.said({"ok": False, "error": "No “Pri\x9b2J”"}) == 1
    assert capsys.readouterr().err == "talkies: No “Pri2J”\n"


def test_collection_cli_does_not_start_audio_daemon(monkeypatch, capsys):
    from talkies import cli

    monkeypatch.setattr(cli, "_start_daemon", lambda: pytest.fail("started audio daemon"))
    monkeypatch.setattr(
        cli, "ask_running", lambda _: {"ok": False, "not_running": True, "error": "Not running"}
    )
    assert cli.main(["collection", "preview", "--ids", "1"]) == 1
    assert capsys.readouterr() == ("", "Not running\n")
    monkeypatch.setattr(cli, "ask_running", lambda _: {"ok": False, "error": "Choose a title"})
    assert cli.main(["collection", "preview", "--ids", "1"]) == 1
    assert capsys.readouterr() == ("", "talkies: Choose a title\n")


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


def never_send(monkeypatch, on=True):
    monkeypatch.setattr(outbound, "never", lambda: on)


def test_never_send_anything_refuses_a_page_and_the_record_says_so(setup, monkeypatch):
    instance, save, path = setup
    ident = save()
    never_send(monkeypatch)
    preview = ask(instance, ids=[ident])
    assert preview["ok"]  # looking sends nothing
    asked = {"ids": [ident], "path": str(path), "revision": preview["revision"]}
    refused = ask(instance, "create", **asked)
    assert refused == {"ok": False, "error": outbound.refusal(outbound.SENT)}
    assert not path.exists()
    never_send(monkeypatch, False)
    assert ask(instance, "create", **asked)["ok"]
    never_send(monkeypatch)
    before = path.read_bytes()
    instance.store.update_metadata(ident, {"summary": "Updated approved note"})
    preview = ask(instance, path=str(path))
    refused = ask(instance, "refresh", path=str(path), revision=preview["revision"])
    assert refused["error"] == outbound.refusal(outbound.SENT)
    assert path.read_bytes() == before
    assert {t["state"] for t in ledger.trips()} == {ledger.BLOCKED, ledger.DONE}


def test_the_record_names_the_meetings_on_a_page(setup):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    (trip,) = ledger.trips()
    assert (trip["kind"], trip["who"], trip["why"]) == ("sent", "updates.html", "collection")
    assert [item["id"] for item in trip["items"]] == [ident]
    assert trip["words"] > 0 and trip["state"] == ledger.DONE


def test_a_page_that_was_removed_is_made_again_at_its_address(setup):
    instance, save, path = setup
    publish(instance, save(), path)
    path.unlink()
    gone = ask(instance, "refresh", path=str(path), revision="any")
    assert gone["error"] == "This page was removed. Make it again with talkies collection create"
    other = save(summary="Another approved note")
    publish(instance, other, path)
    assert "Another approved note" in path.read_text()
    preview = ask(instance, path=str(path))
    assert [item["id"] for item in preview["items"]] == [other]
    assert ask(instance, "refresh", path=str(path), revision=preview["revision"])["ok"]


@pytest.mark.parametrize("action", ["create", "refresh"])
def test_a_page_cut_off_before_its_receipt_can_still_be_refreshed(setup, monkeypatch, action):
    instance, save, path = setup
    ident = save()
    if action == "refresh":
        publish(instance, ident, path)
        instance.store.update_metadata(ident, {"summary": "Updated approved note"})
    preview = ask(instance, ids=[ident])
    name = "create" if action == "create" else "replace"
    original = getattr(collections.published, name)

    def cut_off(target, data, **options):
        original(target, data, **options)
        if target == path:
            raise KeyboardInterrupt

    asked = {"path": str(path), "revision": preview["revision"]}
    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(collections.published, name, cut_off)
        ask(instance, action, **asked, **({"ids": [ident]} if action == "create" else {}))
    instance.store.update_metadata(ident, {"summary": "Written after that"})
    preview = ask(instance, path=str(path))
    done = ask(instance, "refresh", path=str(path), revision=preview["revision"])
    assert done["ok"], done
    assert "Written after that" in path.read_text()


def test_a_file_that_was_there_is_named_in_words(setup):
    instance, save, path = setup
    ident = save()
    path.write_text("unrelated")
    asked = {"ids": [ident], "path": str(path)}
    result = ask(instance, "create", **asked, revision=ask(instance, ids=[ident])["revision"])
    assert result["error"] == f"There is already something at {path}. Choose a new name"
    path.unlink()  # and it left nothing behind that would stop the name being used
    publish(instance, ident, path)


def flip(instance, ident, private=True):
    return instance.handle({"command": "set_private", "transcript_id": ident, "private": private})


def refresh(instance, path, **more):
    preview = ask(instance, path=str(path), **more)
    assert preview["ok"], preview
    return ask(instance, "refresh", path=str(path), revision=preview["revision"], **more)


def test_making_a_published_meeting_private_names_the_page_that_shows_it(setup):
    instance, save, path = setup
    ident, other = save(), save(summary="Another approved note")
    publish(instance, ident, path)
    before = path.read_bytes()
    assert flip(instance, ident)["pages"] == {"said": f"{path} still shows it.", "do": TAKE_OFF}
    assert "pages" not in flip(instance, ident, private=False)
    assert "pages" not in flip(instance, other)
    assert path.read_bytes() == before
    path.write_text("changed elsewhere")
    changed = f"{path} was changed since, and may still show it."
    assert flip(instance, ident)["pages"] == {"said": changed, "do": TAKE_OFF}
    path.unlink()
    gone = f"{path} isn’t there any more, but a copy may still show it."
    assert flip(instance, ident)["pages"] == {"said": gone, "do": ""}


def test_deleting_a_published_meeting_for_good_names_the_page_that_shows_it(setup):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    instance.store.set_status(ident, "cancelled")
    gone = instance.handle({"command": "delete_permanently", "transcript_id": ident})
    said = f"Deleted permanently. {path} still shows it. {TAKE_OFF}"
    assert gone["ok"] and gone["message"] == said
    assert path.exists()


def test_a_meetings_page_in_the_window_names_the_published_ones(setup):
    from talkies.dashboard import _DashboardContext

    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    window = _DashboardContext(instance, instance.store)
    assert "pages" not in window.get(ident)
    assert window.set_status(ident, "cancelled")["pages"]["said"] == f"{path} still shows it."
    assert "pages" not in window.set_status(ident, "saved")
    flip(instance, ident)
    assert window.get(ident)["pages"]["said"] == f"{path} still shows it."


def test_a_drive_that_does_not_answer_holds_up_nobody(setup, monkeypatch):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    go = threading.Event()
    monkeypatch.setattr(collections, "LOOK_SECONDS", 0.05)
    read = collections._read
    monkeypatch.setattr(collections, "_read", lambda at: (at == path and go.wait(30), read(at))[1])
    try:
        assert flip(instance, ident)["pages"]["said"] == f"{path} may still show it."
    finally:
        go.set()


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda s, i: flip(s, i), "is private"),
        (lambda s, i: s.store.set_status(i, "cancelled"), "was discarded"),
        (lambda s, i: s.store.delete_discarded(i), "was deleted"),
    ],
)
def test_a_refusal_says_why_and_how_to_leave_it_out(setup, change, why):
    instance, save, path = setup
    first, second = save(), save(summary="Another approved note")
    preview = ask(instance, ids=[first, second], title="Acme updates")
    asked = {"ids": [first, second], "title": "Acme updates", "path": str(path)}
    assert ask(instance, "create", **asked, revision=preview["revision"])["ok"]
    path.chmod(0o644)
    if why == "was deleted":
        instance.store.set_status(first, "cancelled")
    change(instance, first)
    refused = ask(instance, path=str(path))["error"]
    assert refused == (
        f"Item {first} {why}, so the page can’t be written again with it. To leave it out, "
        f"preview and refresh the page with --ids {second}"
    )
    why = why.replace("was deleted", "isn’t in History")
    assert ask(instance, ids=[first])["error"] == f"Item {first} {why}, so it can’t be shared"
    assert refresh(instance, path, ids=[second])["ok"]
    page = path.read_text()
    assert "Client update" not in page and "Another approved note" in page
    assert "Acme updates" in page and path.stat().st_mode & 0o777 == 0o644
    assert collections.showing(first) == {}
    # And the page is that list's from now on.
    assert [one["id"] for one in ask(instance, path=str(path))["items"]] == [second]
    assert refresh(instance, path)["ok"]


def test_the_last_one_on_a_page_can_only_go_with_the_file(setup):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    flip(instance, ident)
    assert ask(instance, path=str(path))["error"] == (
        f"Item {ident} is private, so the page can’t be written again with it. "
        "Nothing else is on the page: delete the file"
    )


def test_a_meeting_is_added_to_a_page_at_its_address(setup):
    instance, save, path = setup
    first, second = save(), save(summary="Another approved note")
    publish(instance, first, path)
    preview = ask(instance, ids=[first, second], path=str(path))
    unapproved = ask(instance, "refresh", path=str(path), revision=preview["revision"])
    assert not unapproved["ok"] and "Another" not in path.read_text()
    assert refresh(instance, path, ids=[first, second])["ok"]
    assert "Another approved note" in path.read_text()


def test_a_new_list_cut_off_before_the_page_is_written_loses_neither(setup, monkeypatch):
    instance, save, path = setup
    first, second = save(), save(summary="Another approved note")
    publish(instance, first, path)
    original = collections.published.replace

    def full(target, data, **options):
        if target == path:
            raise OSError(28, "No space left on device", str(path))
        original(target, data, **options)

    with monkeypatch.context() as patch:
        patch.setattr(collections.published, "replace", full)
        assert not refresh(instance, path, ids=[second])["ok"]
    # The page is the old one still, and is known as that.
    assert collections.showing(first)["said"] == f"{path} still shows it."
    assert [one["id"] for one in ask(instance, path=str(path))["items"]] == [first]
    assert refresh(instance, path, ids=[second])["ok"]


def test_a_page_from_before_talkies_kept_its_address_is_named_by_its_title(setup):
    instance, save, path = setup
    ident = save()
    publish(instance, ident, path)
    receipt = collections._receipt(path)
    kept = json.loads(receipt.read_text())
    del kept["path"]
    receipt.write_text(json.dumps(kept))
    said = "The page called “Meeting updates” may still show it."
    assert flip(instance, ident)["pages"]["said"] == said
    flip(instance, ident, private=False)
    assert refresh(instance, path)["ok"]  # which keeps it from now on
    assert flip(instance, ident)["pages"]["said"] == f"{path} still shows it."
