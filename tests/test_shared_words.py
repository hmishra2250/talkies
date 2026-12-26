import json

import pytest
from test_service import service

from talkies import cli, shared_words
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
        {"format": shared_words.FORMAT, "words": {}, "snippets": [], "exec": "sh"},
    ],
)
def test_invalid_payload_is_rejected(value):
    with pytest.raises(ValueError):
        shared_words._entries(value)


def test_existing_path_symlink_and_fifo_are_not_overwritten_or_read(tmp_path, monkeypatch):
    t, path = publisher(tmp_path, monkeypatch)
    t.shared_words.command({"action": "disconnect"})
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        t.shared_words.command({"action": "publish", "path": str(path)})
    assert path.read_bytes() == original
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(OSError):
        t.shared_words.command({"action": "follow", "path": str(link)})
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
