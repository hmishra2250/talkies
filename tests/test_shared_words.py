import json

import pytest
from test_service import service

from talkies import cli, ledger, outbound, shared_words
from talkies.config import load_config


def publisher(tmp_path, monkeypatch):
    t = service(tmp_path, monkeypatch)
    t.config.replacements = {"plim see": "Plimsy"}
    t.config.snippets = {"launch": "Private launch notes"}
    path = tmp_path / "shared.json"
    assert t.handle({"command": "shared_words", "action": "publish", "path": str(path)})["ok"]
    return t, path


def follow(t, path):
    t.shared_words.command({"action": "disconnect"})
    t.config.replacements = {}
    t.config.snippets = {}
    return t.shared_words.command({"action": "follow", "path": str(path)})


def changed(path, words=None, snippets=None):
    value = json.loads(path.read_text())
    if words is not None:
        value["words"] = words
    if snippets is not None:
        value["snippets"] = snippets
    path.write_text(json.dumps(value))


def test_publisher_keeps_later_personal_words_and_snippets_private(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    assert json.loads(path.read_text())["snippets"] == {}
    t.config.replacements["internal"] = "PRIVATE"
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    assert json.loads(path.read_text())["words"] == {"plim see": "Plimsee"}
    del t.config.replacements["plim see"]
    t.shared_words.poll()
    assert json.loads(path.read_text())["words"] == {"plim see": "Plimsee"}


def test_remote_edit_stops_publisher_without_overwriting(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    changed(path, words={"elsewhere": "Elsewhere"})
    before = path.read_bytes()
    t.shared_words.poll()
    assert path.read_bytes() == before
    assert t.shared_words.error
    assert not t.handle({"command": "shared_words", "action": "status"})["ok"]


def test_reader_waits_for_review_and_stale_revision_cannot_apply(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    pending = follow(t, path)
    assert pending["changes"][0]["shared"] == "Plimsy"
    t.shared_words.poll()
    assert t.config.replacements == {}
    changed(path, words={"new": "New"})
    with pytest.raises(ValueError, match="review the new revision"):
        t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    assert t.config.replacements == {}


def test_approved_changes_persist_but_personal_conflicts_wait(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    pending = follow(t, path)
    approved = t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    assert approved["applied"] == 1
    assert load_config().replacements == {"plim see": "Plimsy"}
    t.config.replacements["plim see"] = "MY VERSION"
    changed(path, words={"plim see": "PlimSee", "new": "New"})
    pending = t.shared_words.command({})
    assert pending["changes"][0]["conflict"]
    approved = t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    assert approved["applied"] == 1
    assert t.config.replacements == {"plim see": "MY VERSION", "new": "New"}
    approved = t.shared_words.command(
        {"action": "apply", "revision": pending["revision"], "use_shared": ["words:plim see"]}
    )
    assert approved["applied"] == 1
    assert t.config.replacements["plim see"] == "PlimSee"
    changed(path, words={})
    pending = t.shared_words.command({})
    t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    assert t.config.replacements["plim see"] == "PlimSee"


def test_approved_source_update_and_case_conflict(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    pending = follow(t, path)
    t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    changed(path, words={"plim see": "PlimSee"})
    pending = t.shared_words.command({})
    assert not pending["changes"][0]["conflict"]
    t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    t.config.replacements = {"PLIM SEE": "Private"}
    pending = t.shared_words.command({})
    assert pending["changes"][0]["conflict"]


def test_snippets_require_approval_and_only_data_is_allowed(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    pending = follow(t, path)
    changed(path, snippets={"status": "One\nTwo"})
    t.shared_words.poll()
    assert t.config.snippets == {}
    pending = t.shared_words.command({})
    t.shared_words.command({"action": "apply", "revision": pending["revision"]})
    assert load_config().snippets == {"status": "One\nTwo"}
    value = json.loads(path.read_text())
    value["settings"] = {"calendar": "secret"}
    path.write_text(json.dumps(value))
    t.shared_words.poll()
    assert t.shared_words.error and t.config.snippets == {"status": "One\nTwo"}


@pytest.mark.parametrize(
    "value",
    [
        {"format": shared_words.FORMAT, "words": {"x": "One", "X": "Two"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {"x": "One\x1b[0m"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {"x": "One\x9b"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {"x": "evil\u202eylno"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {"\u2067x": "One"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {}, "snippets": {"x": "a\nb\u202e"}},
        {"format": shared_words.FORMAT, "words": {"x": "\ud800"}, "snippets": {}},
        {"format": shared_words.FORMAT, "words": {}, "snippets": [], "exec": "sh"},
    ],
)
def test_invalid_payload_is_rejected(value):
    with pytest.raises(ValueError):
        shared_words._entries(value)


def test_existing_path_symlink_and_fifo_are_not_overwritten_or_read(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.command({"action": "disconnect"})
    changed(path, words={"somebody": "Else's"})
    original = path.read_bytes()
    before = len(ledger.trips())
    with pytest.raises(ValueError, match="There is already something at .*shared.json"):
        t.shared_words.command({"action": "publish", "path": str(path)})
    assert path.read_bytes() == original
    path.write_text("not JSON")
    with pytest.raises(ValueError, match="There is already something at"):
        t.shared_words.command({"action": "publish", "path": str(path)})
    assert len(ledger.trips()) == before  # nothing was on its way
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="is a link"):
        t.shared_words.command({"action": "follow", "path": str(link)})
    with pytest.raises(ValueError, match="regular JSON file"):
        t.shared_words.command({"action": "follow", "path": str(tmp_path)})
    with pytest.raises(ValueError, match="gone.json isn’t there"):
        t.shared_words.command({"action": "follow", "path": str(tmp_path / "gone.json")})
    import os

    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(ValueError):
        t.shared_words.command({"action": "follow", "path": str(fifo)})


def test_size_limit_and_cli(tmp_path):
    path = tmp_path / "large.json"
    path.write_bytes(b" " * (shared_words.MAX_BYTES + 1))
    with pytest.raises(ValueError, match="large"):
        shared_words._read(path)
    args = cli.build_parser().parse_args(
        ["shared-words", "apply", "abc", "--use-shared", "words:x"]
    )
    calls = []
    assert shared_words.run(args, lambda r: calls.append(r) or {"ok": True}) == 0
    assert calls == [
        {"command": "shared_words", "action": "apply", "revision": "abc", "use_shared": ["words:x"]}
    ]


def test_remote_stall_leaves_finalization_and_disconnect_free(tmp_path, monkeypatch):
    import threading

    t, path = publisher(tmp_path, monkeypatch)
    t.config.replacements["plim see"] = "Updated"
    started, resume = threading.Event(), threading.Event()
    original = shared_words._read

    def read(source):
        if source == path:
            started.set()
            assert resume.wait(4)
        return original(source)

    monkeypatch.setattr(shared_words, "_read", read)
    worker = threading.Thread(target=t.handle, args=({"command": "shared_words"},))
    worker.start()
    try:
        assert started.wait(2)
        assert t._operation_lock.acquire(blocking=False)
        t._operation_lock.release()
        assert t.handle({"command": "shared_words", "action": "disconnect"})["ok"]
    finally:
        resume.set()
        worker.join(3)
    assert not worker.is_alive()
    assert not t.shared_words.path.exists()
    assert json.loads(path.read_text())["words"]["plim see"] == "Plimsy"


def test_publisher_rechecks_the_revision_just_before_replace(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.config.replacements["plim see"] = "Updated"
    original = shared_words._write

    def race(target, value, **options):
        if target == path:
            changed(path, words={"another": "edit"})
        return original(target, value, **options)

    monkeypatch.setattr(shared_words, "_write", race)
    t.shared_words.poll()
    assert t.shared_words.error
    assert json.loads(path.read_text())["words"] == {"another": "edit"}


def test_an_update_keeps_who_may_read_the_file(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    assert json.loads(path.read_text())["words"] == {"plim see": "Plimsee"}
    assert path.stat().st_mode & 0o777 == 0o644
    assert t.shared_words.path.stat().st_mode & 0o777 == 0o600  # Talkies' own stays its owner's


def test_never_send_anything_pauses_the_publisher_and_says_why(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    before = path.read_bytes()
    monkeypatch.setattr(outbound, "never", lambda: True)
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    assert path.read_bytes() == before
    status = t.handle({"command": "shared_words"})
    assert status["ok"] and status["paused"] == f"Paused: {outbound.switch()}"
    t.shared_words.command({"action": "disconnect"})
    other = tmp_path / "other.json"
    refused = t.handle({"command": "shared_words", "action": "publish", "path": str(other)})
    assert refused == {"ok": False, "error": outbound.refusal(outbound.SENT)}
    assert not other.exists()


def test_paused_updates_go_out_once_sending_is_allowed_again(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    monkeypatch.setattr(outbound, "never", lambda: True)
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    monkeypatch.setattr(outbound, "never", lambda: False)
    t.shared_words.poll()
    assert json.loads(path.read_text())["words"] == {"plim see": "Plimsee"}
    assert "paused" not in t.handle({"command": "shared_words"})


def test_the_record_has_what_was_published_and_nothing_when_nothing_changed(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.poll()
    (first,) = ledger.trips()
    assert (first["kind"], first["who"], first["why"]) == ("sent", "shared.json", "shared_words")
    assert first["what"] == "your personal dictionary" and first["words"] == 3
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    assert [trip["state"] for trip in ledger.trips()] == [ledger.DONE, ledger.DONE]
    assert "lims" not in json.dumps(ledger.trips())  # never the words


@pytest.mark.parametrize("before_the_file", [True, False])
def test_an_update_cut_off_before_its_receipt_heals_itself(tmp_path, monkeypatch, before_the_file):
    t, path = publisher(tmp_path, monkeypatch)
    t.config.replacements["plim see"] = "Plimsee"
    original = shared_words._write

    def cut_off(target, value, **options):
        if target == path and before_the_file:
            raise KeyboardInterrupt
        original(target, value, **options)
        if target == path:
            raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(shared_words, "_write", cut_off)
        t.shared_words.poll()
    t.config.replacements["plim see"] = "PlimSee"
    t.shared_words.poll()
    assert not t.shared_words.error
    assert json.loads(path.read_text())["words"] == {"plim see": "PlimSee"}
    changed(path, words={"elsewhere": "Elsewhere"})  # still noticed
    t.shared_words.poll()
    assert "changed elsewhere" in t.shared_words.error


def test_publishing_cut_off_before_it_was_connected_can_be_done_again(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.path.unlink()
    again = t.shared_words.command({"action": "publish", "path": str(path)})
    assert again["connected"]
    t.config.replacements["plim see"] = "Plimsee"
    t.shared_words.poll()
    assert json.loads(path.read_text())["words"] == {"plim see": "Plimsee"}


def test_one_client_dictionary_is_published_without_the_personal_words(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.command({"action": "disconnect"})
    t.config.dictionaries = {"Atlas": {"atlas kit": "AtlasKit"}, "Borealis": {"bore": "Bore"}}
    client = tmp_path / "atlas.json"
    asked = {"action": "publish", "path": str(client), "dictionary": "atlas"}
    result = t.shared_words.command(asked)
    assert result["message"] == "The file has 1 word: all of the dictionary Atlas"
    assert json.loads(client.read_text())["words"] == {"atlas kit": "AtlasKit"}
    t.config.dictionaries["Atlas"] = {"atlas kit": "Atlaskit", "later": "Later"}
    t.config.replacements["atlas kit"] = "PERSONAL"
    t.shared_words.poll()
    assert json.loads(client.read_text())["words"] == {"atlas kit": "Atlaskit"}
    del t.config.dictionaries["Atlas"]
    assert "no dictionary called Atlas" in t.shared_words.command({})["paused"]
    assert json.loads(client.read_text())["words"] == {"atlas kit": "Atlaskit"}
    t.shared_words.command({"action": "disconnect"})
    asked = {"action": "publish", "path": str(tmp_path / "no.json"), "dictionary": "Atlas"}
    with pytest.raises(ValueError, match="no client dictionary called Atlas. There are: Borealis"):
        t.shared_words.command(asked)


def test_a_published_dictionary_stays_that_clients_when_it_is_renamed(tmp_path, monkeypatch):
    t = service(tmp_path, monkeypatch)
    client = tmp_path / "atlas.json"
    change = {"command": "set_dictionary"}
    assert t.handle({**change, "name": "Atlas", "entries": {"plim see": "Plimsy"}, "adding": True})[
        "ok"
    ]
    asked = {"action": "publish", "path": str(client), "dictionary": "Atlas"}
    assert t.shared_words.command(asked)["ok"]
    named = {"name": "Atlas Ltd", "previous": "Atlas", "entries": {"plim see": "Plimsee"}}
    assert t.handle({**change, **named})["ok"]
    # Another client's list takes the old name, and has the same word.
    assert t.handle({**change, "name": "Atlas", "entries": {"plim see": "SECRET"}, "adding": True})[
        "ok"
    ]
    t.shared_words.poll()
    assert not t.shared_words.error
    assert json.loads(client.read_text())["words"] == {"plim see": "Plimsee"}
    said = t.shared_words.command({"action": "status"})
    assert said["dictionary"] == "Atlas Ltd" and "paused" not in said


def test_the_window_is_told_which_file_a_removed_dictionary_was_shared_in(tmp_path, monkeypatch):
    from talkies.dashboard import _DashboardContext

    t = service(tmp_path, monkeypatch)
    window = _DashboardContext(t, None)
    added = window.change_mode(
        {"dictionary": "Atlas", "entries": {"plim": "Plimsy"}, "adding": True}
    )
    assert "unshared" not in added
    client = tmp_path / "atlas.json"
    t.shared_words.command({"action": "publish", "path": str(client), "dictionary": "Atlas"})
    removed = window.change_mode({"dictionary": "Atlas", "entries": None})
    assert removed["unshared"] == str(client) and removed["modes"]


@pytest.mark.parametrize("restart", [False, True])
def test_removing_a_dictionary_retires_its_publisher_before_its_name_is_reused(
    tmp_path, monkeypatch, restart
):
    t = service(tmp_path, monkeypatch)
    change = {"command": "set_dictionary", "name": "Atlas", "adding": True}
    original = {"plim see": "Plimsy"}
    assert t.handle({**change, "entries": original})["ok"]
    client = tmp_path / "atlas.json"
    assert t.shared_words.command(
        {"action": "publish", "path": str(client), "dictionary": "Atlas"}
    )["ok"]
    state = t.shared_words._connection()
    generation = t.shared_words.generation
    # Which it says, for nobody else would: the others go on with what the file has.
    gone = t.handle({"command": "remove_dictionary", "name": "Atlas", "was": original})
    assert gone == {
        "ok": True,
        "unshared": str(client),
        "message": f"{client} no longer gets its words",
    }
    assert not t.shared_words.path.exists()
    # Undo is another creation of the list. Neither it nor a new client can reconnect the file.
    for entries in (original, {"plim see": "SECRET"}):
        assert t.handle({**change, "entries": entries})["ok"]
        if restart:
            t.shared_words = shared_words.SharedWords(t)
        t.shared_words.poll()
        assert t.shared_words.command({}) == {"ok": True, "connected": False}
        assert json.loads(client.read_text())["words"] == original
        assert t.handle({"command": "remove_dictionary", "name": "Atlas"}) == {"ok": True}
    if not restart:
        with pytest.raises(ValueError, match="disconnected"):
            t.shared_words._save(state, generation)


@pytest.mark.parametrize("rename", [False, True])
def test_a_dictionary_is_kept_when_its_publisher_cannot_be_retired(tmp_path, monkeypatch, rename):
    t = service(tmp_path, monkeypatch)
    original = {"plim see": "Plimsy"}
    assert t.handle(
        {"command": "set_dictionary", "name": "Atlas", "entries": original, "adding": True}
    )["ok"]
    client = tmp_path / "atlas.json"
    t.shared_words.command({"action": "publish", "path": str(client), "dictionary": "Atlas"})
    unlink = type(client).unlink

    def refuse(path, *args, **kwargs):
        if path == t.shared_words.path:
            raise PermissionError("Cannot disconnect publisher")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(type(client), "unlink", refuse)
    request = (
        {"command": "set_dictionary", "name": "Atlas Ltd", "previous": "Atlas", "entries": original}
        if rename
        else {"command": "remove_dictionary", "name": "Atlas"}
    )
    response = t.handle(request)
    assert not response["ok"] and "Cannot disconnect publisher" in response["error"]
    assert t.config.dictionaries["Atlas"] == original
    assert load_config().dictionaries["Atlas"] == original
    assert json.loads(client.read_text())["words"] == original


@pytest.mark.parametrize("stage", ["path", "snapshot"])
@pytest.mark.parametrize("rename", [False, True])
def test_a_first_publication_cannot_follow_a_reused_dictionary_name(
    tmp_path, monkeypatch, stage, rename
):
    import threading

    t = service(tmp_path, monkeypatch)
    original = {"plim see": "Plimsy"}
    add = {"command": "set_dictionary", "name": "Atlas", "adding": True}
    assert t.handle({**add, "entries": original})["ok"]
    client = tmp_path / "atlas.json"
    started, resume = threading.Event(), threading.Event()
    resolve, write = type(client).resolve, shared_words._write

    def pause():
        started.set()
        assert resume.wait(5)

    def resolve_path(path, *args, **kwargs):
        if stage == "path" and path == client:
            pause()
        return resolve(path, *args, **kwargs)

    def write_file(path, value, **kwargs):
        if stage == "snapshot" and path == client:
            pause()
        return write(path, value, **kwargs)

    monkeypatch.setattr(type(client), "resolve", resolve_path)
    monkeypatch.setattr(shared_words, "_write", write_file)
    answers = []
    worker = threading.Thread(
        target=lambda: answers.append(
            t.handle(
                {
                    "command": "shared_words",
                    "action": "publish",
                    "dictionary": "Atlas",
                    "path": str(client),
                }
            )
        )
    )
    worker.start()
    try:
        assert started.wait(3)
        request = (
            {
                "command": "set_dictionary",
                "name": "Atlas Ltd",
                "previous": "Atlas",
                "entries": original,
            }
            if rename
            else {"command": "remove_dictionary", "name": "Atlas"}
        )
        assert t.handle(request)["ok"]
        assert t.handle({**add, "entries": {"plim see": "SECRET"}})["ok"]
    finally:
        resume.set()
        worker.join(5)
    assert not worker.is_alive()
    assert not answers[0]["ok"] and "disconnected" in answers[0]["error"]
    assert not t.shared_words.path.exists()
    if client.exists():
        assert json.loads(client.read_text())["words"] == original
    t.shared_words = shared_words.SharedWords(t)
    t.shared_words.poll()
    assert t.shared_words.command({}) == {"ok": True, "connected": False}


@pytest.mark.parametrize("failure", ["settings", "connection"])
def test_an_interrupted_rename_cannot_leave_a_publisher_on_a_reusable_name(
    tmp_path, monkeypatch, failure
):
    from talkies import service_modes

    t = service(tmp_path, monkeypatch)
    original = {"plim see": "Plimsy"}
    assert t.handle({"command": "set_dictionary", "name": "Atlas", "entries": original})["ok"]
    client = tmp_path / "atlas.json"
    t.shared_words.command({"action": "publish", "path": str(client), "dictionary": "Atlas"})
    write = shared_words._write

    def refuse_settings(*_args, **_kwargs):
        raise OSError("Settings write failed")

    def refuse_connection(path, value, **kwargs):
        if path == t.shared_words.path:
            raise OSError("Connection write failed")
        return write(path, value, **kwargs)

    with monkeypatch.context() as patch:
        if failure == "settings":
            patch.setattr(service_modes, "save_dictionaries", refuse_settings)
        else:
            patch.setattr(shared_words, "_write", refuse_connection)
        response = t.handle(
            {
                "command": "set_dictionary",
                "name": "Atlas Ltd",
                "previous": "Atlas",
                "entries": original,
            }
        )
        assert not response["ok"]
    # Settings that weren't written changed nothing: still published, as Atlas.
    assert t.shared_words.path.exists() is (failure == "settings")
    reused = "Atlas Ltd" if failure == "settings" else "Atlas"
    assert t.handle(
        {
            "command": "set_dictionary",
            "name": reused,
            "entries": {"plim see": "SECRET"},
            "adding": True,
        }
    )["ok"]
    t.shared_words = shared_words.SharedWords(t)
    t.shared_words.poll()
    assert t.shared_words.command({})["connected"] is (failure == "settings")
    assert json.loads(client.read_text())["words"] == original


def test_chosen_words_are_published_alone_and_all_of_them_is_said(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.command({"action": "disconnect"})
    t.config.replacements = {"plim see": "Plimsy", "price": "PRIVATE"}
    some = tmp_path / "some.json"
    asked = {"action": "publish", "path": str(some), "words": ["Plim See"]}
    result = t.shared_words.command(asked)
    assert result["message"] == "The file has 1 word: chosen from your personal dictionary"
    assert json.loads(some.read_text())["words"] == {"plim see": "Plimsy"}
    t.shared_words.command({"action": "disconnect"})
    whole = tmp_path / "whole.json"
    with pytest.raises(ValueError, match="Not in your personal dictionary: nowhere"):
        t.shared_words.command({"action": "publish", "path": str(whole), "words": ["nowhere"]})
    assert not whole.exists()
    result = t.shared_words.command({"action": "publish", "path": str(whole)})
    assert result["message"].startswith("The file has 2 words: all of your personal dictionary.")


def test_the_publisher_has_nothing_to_apply_and_errors_are_words_on_stderr(
    tmp_path, monkeypatch, capsys
):
    t, path = publisher(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "send_request", t.handle)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    assert cli.main(["shared-words", "apply", "nope"]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("talkies: This computer publishes the list")
