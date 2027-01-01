import hashlib
import io
import json
import os
import threading
import time
import types
from datetime import datetime
from pathlib import Path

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
    memo = folder / "memo.wav"
    memo.write_bytes(b"sound")
    for place, said in [
        (link, "is a link. Choose the folder itself"),
        (folder.parent / "nowhere", "There is no folder at"),
        (memo, "is a file. Choose the folder it is in"),
    ]:
        answer = t.handle({"command": "recording_inbox", "action": "scan", "folder": str(place)})
        assert not answer["ok"] and said in answer["error"]


def test_an_import_keeps_the_date_of_its_recording(inbox):
    t, folder = inbox
    recorded = datetime(2026, 3, 5, 16, 40).astimezone()
    for name, when in [("old.wav", recorded.timestamp()), ("dateless.wav", 0)]:
        path = folder / name
        path.write_bytes(b"sound of " + name.encode())
        os.utime(path, (when, when))
    items = {row["name"]: row for row in scan(t, folder, True)["items"]}
    old = t.store.get(items["old.wav"]["transcript_id"])
    assert datetime.fromisoformat(old["created_at"]) == recorded
    assert "2026-03-05" in str(old["note_path"])
    assert "- Recorded: 2026-03-05T16:40:00" in Path(old["note_path"]).read_text()
    dateless = t.store.get(items["dateless.wav"]["transcript_id"])
    assert datetime.fromisoformat(dateless["created_at"]).year >= 2026
    assert "- Added: " in Path(dateless["note_path"]).read_text()


def watch(t, folder, *, passes, between=lambda n: None, ask_again=None):
    """The command watching ``folder``, stopped after ``passes``: its exit code."""

    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--apply", "--watch"])
    seen = 0

    def sleep(seconds):
        nonlocal seen
        if seconds < 5:
            return time.sleep(0.01)
        seen += 1
        if seen == passes:
            raise KeyboardInterrupt
        between(seen)

    with pytest.MonkeyPatch.context() as patch:
        clock = types.SimpleNamespace(sleep=sleep, time=recording_inbox.time.time)
        patch.setattr(recording_inbox, "time", clock)
        return recording_inbox.run(args, t.handle, ask_again or t.handle)


def test_a_watch_does_not_try_a_failed_recording_again_until_it_changes(inbox, monkeypatch, capsys):
    t, folder = inbox
    silent, good = folder / "silent.wav", folder / "good.wav"
    silent.write_bytes(b"bad audio")
    good.write_bytes(b"sound from a phone")
    added, read = [], []
    add, digest = t.files.add, hashlib.file_digest
    monkeypatch.setattr(t.files, "add", lambda *a, **k: added.append(a[0]) or add(*a, **k))
    monkeypatch.setattr(hashlib, "file_digest", lambda *a: read.append(1) or digest(*a))
    assert watch(t, folder, passes=4) == 1
    assert sorted(added) == ["good.wav", "silent.wav"] and len(read) == 2
    out, err = capsys.readouterr()
    assert out.count("silent.wav") == 1 and out.count("good.wav") == 1  # only what changed
    assert "Couldn’t be imported: silent.wav" in err

    def repaired(turn):
        if turn == 1:
            silent.write_bytes(b"sound repaired")

    added.clear()
    assert watch(t, folder, passes=3, between=repaired) == 0  # asked again, then changed
    assert added == ["silent.wav", "silent.wav"]


def test_a_recording_cancelled_in_the_window_is_not_brought_back_by_the_watch(inbox, monkeypatch):
    t, folder = inbox
    (folder / "memo.wav").write_bytes(b"sound from a phone")
    asked = []

    def cancelled(*_args):
        asked.append(1)
        raise recording_inbox.files.FileError("Cancelled")

    monkeypatch.setattr(t.files, "receive", cancelled)
    watch(t, folder, passes=3)
    assert len(asked) == 1


def test_one_scan_says_that_an_import_failed(inbox, capsys):
    t, folder = inbox
    (folder / "broken.wav").write_bytes(b"bad audio")
    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--apply"])
    assert recording_inbox.run(args, t.handle) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["items"][0]["state"] == "failed"
    assert err == "talkies: Couldn’t be imported: broken.wav\n"
    (folder / "broken.wav").write_bytes(b"sound repaired")
    assert recording_inbox.run(args, t.handle) == 0


def test_a_watch_never_starts_talkies_again(inbox, monkeypatch, capsys):
    t, folder = inbox
    started = []
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    monkeypatch.setattr(cli, "send_request", lambda request: started.append(1) or t.handle(request))
    gone = {"ok": False, "not_running": True, "error": "Talkies isn't running."}
    quit_after = iter([False])

    def running(request):
        if request["action"] == "status":
            return t.handle(request)
        return gone if next(quit_after, True) else t.handle(request)

    monkeypatch.setattr(cli, "ask_running", running)
    clock = types.SimpleNamespace(sleep=lambda s: time.sleep(0.01), time=recording_inbox.time.time)
    monkeypatch.setattr(recording_inbox, "time", clock)
    assert cli.main(["inbox", "scan", str(folder), "--apply", "--watch"]) == 1
    assert len(started) == 1
    assert capsys.readouterr().err == "Talkies isn't running.\n"


def test_inbox_prefers_embedded_date_over_copy_time(inbox, monkeypatch):
    t, folder = inbox
    path = folder / "memo.m4a"
    path.write_bytes(b"sound from a phone")
    made = datetime.fromisoformat("2026-03-05T11:10:00+00:00")
    decode = recording_inbox.files.decode.to_wav

    def dated(source, target, **kwargs):
        kwargs["recorded"](made)
        return decode(source, target, **kwargs)

    monkeypatch.setattr("talkies.files.decode.to_wav", dated)
    result = scan(t, folder, True)
    row = t.store.get(result["items"][0]["transcript_id"])
    assert datetime.fromisoformat(row["created_at"]) == made
    assert "Mar 5, 2026, 6:10 AM EST" in Path(row["note_path"]).read_text().splitlines()[0]


def test_manual_file_import_keeps_import_date(inbox, monkeypatch):
    t, _folder = inbox
    decode = recording_inbox.files.decode.to_wav

    def manual(source, target, **kwargs):
        assert kwargs.get("recorded") is None
        return decode(source, target, **kwargs)

    monkeypatch.setattr("talkies.files.decode.to_wav", manual)
    contents = b"sound from a phone"
    before = datetime.now().astimezone().replace(microsecond=0)
    key = t.files.add("memo.m4a", len(contents))["file"]["id"]
    t.files.receive(key, io.BytesIO(contents), len(contents))
    done = wait(
        lambda: next(
            (
                j
                for j in t.files.listing()["files"]
                if j["id"] == key and j["state"] in ("done", "failed")
            ),
            None,
        )
    )
    assert done["state"] == "done", done
    row = t.store.get(done["transcript_id"])
    assert datetime.fromisoformat(row["created_at"]) >= before
    assert "- Added: " in Path(row["note_path"]).read_text()


@pytest.mark.parametrize(
    "uuid", ["e3494821-df91-4c8b-bb58-e0b05a9f8310", "E3494821-DF91-4C8B-BB58-E0B05A9F8310"]
)
def test_native_phone_export_keeps_start_title_and_private_receipt(inbox, uuid):
    t, folder = inbox
    name = f"Talkies_20260305T111000Z_{uuid}.wav"
    path = folder / name
    path.write_bytes(b"sound from Talkies Mobile")
    copied = datetime.fromisoformat("2026-06-01T12:00:00+00:00").timestamp()
    os.utime(path, (copied, copied))
    before = path.read_bytes()
    assert scan(t, folder)["items"][0]["state"] == "ready"
    result = scan(t, folder, True)["items"][0]
    assert result["state"] == "done", result
    assert result["name"] == name
    row = t.store.get(result["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert is_private(row)
    assert metadata["title"] == "This is piece 1"  # how it begins
    assert metadata["file"]["name"] == name
    assert datetime.fromisoformat(row["created_at"]) == datetime.fromisoformat(
        "2026-03-05T11:10:00+00:00"
    )
    assert (
        Path(row["note_path"])
        .read_text()
        .startswith("# This is piece 1 · Mar 5, 2026, 6:10 AM EST\n")
    )
    assert path.read_bytes() == before
    (folder / "exported-again.wav").write_bytes(before)
    assert {item["state"] for item in scan(t, folder, True)["items"]} == {"already imported"}
    assert len(t.store.recent()) == 1


def test_native_phone_embedded_date_takes_precedence(inbox, monkeypatch):
    t, folder = inbox
    path = folder / "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav"
    path.write_bytes(b"sound from Talkies Mobile")
    decode = recording_inbox.files.decode.to_wav
    recorded = datetime.fromisoformat("2026-03-05T11:00:00+00:00")

    def dated(source, target, **kwargs):
        kwargs["recorded"](recorded)
        return decode(source, target, **kwargs)

    monkeypatch.setattr("talkies.files.decode.to_wav", dated)
    result = scan(t, folder, True)["items"][0]
    assert result["state"] == "done", result
    row = t.store.get(result["transcript_id"])
    assert datetime.fromisoformat(row["created_at"]) == recorded


def test_future_phone_filename_uses_plausible_file_time(inbox):
    t, folder = inbox
    name = "Talkies_20990305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav"
    path = folder / name
    path.write_bytes(b"sound with a bad phone clock")
    made = datetime.fromisoformat("2026-03-05T11:00:00+00:00")
    os.utime(path, (made.timestamp(), made.timestamp()))
    result = scan(t, folder, True)["items"][0]
    assert result["state"] == "done", result
    row = t.store.get(result["transcript_id"])
    assert datetime.fromisoformat(row["created_at"]) == made
    assert is_private(row)
    assert json.loads(row["metadata_json"])["title"] == "This is piece 1"


def test_a_recording_copied_just_now_is_not_called_done(inbox, monkeypatch, capsys):
    """A script took exit code 0 for "imported", and would have cleared the folder."""

    t, folder = inbox
    path = folder / "walk.wav"
    path.write_bytes(b"sound of a walk")
    monkeypatch.setattr(recording_inbox.time, "time", lambda: path.stat().st_mtime + 1)
    parse = cli.build_parser().parse_args
    assert recording_inbox.run(parse(["inbox", "scan", str(folder)]), t.handle) == 0
    assert capsys.readouterr().err == ""
    args = parse(["inbox", "scan", str(folder), "--apply"])
    assert recording_inbox.run(args, t.handle) == 1
    err = capsys.readouterr().err
    assert "walk.wav" in err and "in 30 seconds" in err and "--watch" in err
    assert not t.store.recent()
    monkeypatch.setattr(recording_inbox.time, "time", lambda: 10**11)
    assert recording_inbox.run(args, t.handle) == 0
    (folder / "empty.wav").touch()
    assert recording_inbox.run(args, t.handle) == 1
    assert "empty.wav" in capsys.readouterr().err


def test_recordings_imported_already_do_not_use_up_a_scan(inbox, monkeypatch, capsys):
    t, folder = inbox
    monkeypatch.setattr(recording_inbox, "MAX_FILES", 2)
    for name in ("a", "b", "c"):
        (folder / f"{name}.wav").write_bytes(b"sound " + name.encode())
    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--apply"])
    assert recording_inbox.run(args, t.handle) == 1  # two of them, and it says so
    assert "first 2 new recordings" in capsys.readouterr().err
    assert recording_inbox.run(args, t.handle) == 0
    assert len(t.store.recent()) == 3
    (folder / "d.wav").write_bytes(b"sound d")
    states = [row["state"] for row in scan(t, folder)["items"]]
    assert sorted(states) == ["already imported"] * 3 + ["ready"]


def test_a_watch_comes_to_the_rest_of_a_large_folder(inbox, monkeypatch):
    t, folder = inbox
    monkeypatch.setattr(recording_inbox, "MAX_FILES", 1)
    for name in ("a", "b"):
        (folder / f"{name}.wav").write_bytes(b"sound " + name.encode())
    assert watch(t, folder, passes=3) == 0
    assert len(t.store.recent()) == 2


def test_only_recordings_of_a_phone_are_taken_from_a_folder_of_everything(inbox, capsys):
    t, folder = inbox
    (folder / "Podcast episode.mp3").write_bytes(b"sound of somebody else")
    walk = "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310 copy.wav"
    (folder / walk).write_bytes(b"sound of a walk")
    parse = cli.build_parser().parse_args
    args = parse(["inbox", "scan", str(folder), "--apply", "--phone-only"])
    assert recording_inbox.run(args, t.handle) == 0
    assert [row["name"] for row in json.loads(capsys.readouterr().out)["items"]] == [walk]


@pytest.fixture
def held(inbox, monkeypatch):
    """A scan that is at work on a.wav of the phone's folder, until ``held`` is set."""

    t, folder = inbox
    (folder / "a.wav").write_bytes(b"sound a")
    go, one = threading.Event(), t.recording_inbox._one

    def slow(path, *args, **how):
        if path.name == "a.wav":
            assert go.wait(20)
        return one(path, *args, **how)

    monkeypatch.setattr(t.recording_inbox, "_one", slow)
    yield go
    go.set()


@pytest.mark.parametrize("before", ["another folder", "a preview"])
def test_a_scan_is_never_answered_with_another_one(inbox, held, capsys, before):
    """It took the running scan for its own, and said 0 for a folder nobody had read."""

    t, folder = inbox
    mine = folder
    if before == "another folder":
        mine = folder.parent / "other"
        mine.mkdir()
        (mine / "b.wav").write_bytes(b"sound b")
    first = {"command": "recording_inbox", "action": "scan", "folder": str(folder)}
    assert t.handle({**first, "apply": before == "another folder"})["running"]
    asked = []

    def ask(request):
        asked.append(request["action"])
        if len(asked) == 3:
            held.set()
        return t.handle(request)

    args = cli.build_parser().parse_args(["inbox", "scan", str(mine), "--apply"])
    assert recording_inbox.run(args, ask) == 0
    out, err = capsys.readouterr()
    said = json.loads(out)
    assert said["folder"] == str(mine) and "scan" not in said
    assert [row["state"] for row in said["items"]] == ["done"]
    assert said["items"][0]["name"] == ("a.wav" if before == "a preview" else "b.wav")
    assert err == f"Talkies is still checking {folder}. Waiting for that\n"
    assert len(t.store.recent()) == (1 if before == "a preview" else 2)


def test_a_scan_that_follows_at_once_does_not_take_the_place_of_its_result(inbox, capsys):
    t, folder = inbox
    (folder / "broken.wav").write_bytes(b"bad audio")
    other = folder.parent / "other"
    other.mkdir()

    def ask(request):
        answer = t.handle(request)
        if request["action"] == "scan":
            wait(lambda: not t.recording_inbox.running)
            scan(t, other)  # a watch of another folder, say
        return answer

    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--apply"])
    assert recording_inbox.run(args, ask, t.handle) == 1
    assert "broken.wav" in capsys.readouterr().err


def test_a_scan_cut_short_is_not_called_done(inbox, held, monkeypatch, capsys):
    t, folder = inbox
    args = cli.build_parser().parse_args(["inbox", "scan", str(folder), "--apply"])

    def started_again(request):
        t.recording_inbox = recording_inbox.RecordingInbox(t)
        return t.handle(request)

    assert recording_inbox.run(args, t.handle, started_again) == 1
    assert "cut short" in capsys.readouterr().err

    def stopped(_request):
        raise KeyboardInterrupt

    assert recording_inbox.run(args, t.handle, stopped) == 1


def test_a_preview_of_a_large_folder_does_not_say_that_any_were_taken(inbox, monkeypatch, capsys):
    t, folder = inbox
    monkeypatch.setattr(recording_inbox, "MAX_FILES", 1)
    for name in ("a", "b"):
        (folder / f"{name}.wav").write_bytes(b"sound " + name.encode())
    recording_inbox.run(cli.build_parser().parse_args(["inbox", "scan", str(folder)]), t.handle)
    err = capsys.readouterr().err
    assert "first 1 new recordings are listed" in err and "--apply" in err and "taken" not in err


def test_a_check_of_another_folder_does_not_make_a_watch_try_again(inbox, monkeypatch):
    t, folder = inbox
    (folder / "silent.wav").write_bytes(b"bad audio")
    other = folder.parent / "other"
    other.mkdir()
    added, add = [], t.files.add
    monkeypatch.setattr(t.files, "add", lambda *a, **k: added.append(a[0]) or add(*a, **k))
    assert watch(t, folder, passes=3, between=lambda _turn: scan(t, other)) == 1
    assert added == ["silent.wav"]


def test_a_recording_nobody_named_is_called_by_how_it_begins(inbox):
    t, folder = inbox
    for number, name in enumerate(["New Recording 4.m4a", "Pricing walk.m4a"]):
        (folder / name).write_bytes(b"sound %d" % number)
    rows = {row["name"]: row["transcript_id"] for row in scan(t, folder, True)["items"]}
    titles = {
        name: json.loads(t.store.get(number)["metadata_json"])["title"]
        for name, number in rows.items()
    }
    assert titles["New Recording 4.m4a"].startswith("This is piece")
    assert titles["Pricing walk.m4a"] == "Pricing walk"  # somebody chose it


@pytest.mark.parametrize(
    "name",
    ["Recording.m4a", "Voice 012.m4a", "PTT-20260305-WA0003.ogg", "20260305_111000.wav"]
    + ["2026-03-05T11.10.00Z.wav", "REC0001.wav", "New Recording 4 copy.m4a"]
    + ["WhatsApp Audio 2026-03-05 at 11.10.00 AM.m4a", "WhatsApp Ptt 2026-03-05 at 11.10.00.ogg"]
    + ["WhatsApp Audio 2026-03-05 at 11.10.00\u202fPM (1).mp4", "Voice Recording 12.m4a"]
    + ["Audio recording 3.m4a"],
)
def test_a_recorders_own_names_are_no_names(name):
    assert recording_inbox.files.unnamed(name)


@pytest.mark.parametrize(
    "name",
    ["Record deal.m4a", "Notes on pricing.m4a", "High Street 4.m4a", "2026 tax.m4a", "Walk.m4a"]
    + ["Audio guide.mp3", "Anna.m4a", "WhatsApp pricing.m4a", "Recording at Anna's.m4a"]
    + ["Voice recording tips 2.m4a", "Recording 4 amber.m4a"],
)
def test_a_name_with_a_word_in_it_stays(name):
    assert not recording_inbox.files.unnamed(name)


def test_a_title_is_the_first_sentence_cut_between_words():
    title_from = recording_inbox.files.title_from
    assert title_from("So, pricing needs work. It has three plans.") == "So, pricing needs work"
    # One word says nothing of it, and "Dr." ends no sentence.
    for text, title in {
        "Okay. So the pricing page needs three plans. And a roof.": (
            "Okay. So the pricing page needs three plans"
        ),
        "Dr. Rao called about the roof. It leaks.": "Dr. Rao called about the roof",
        "Yesterday I met Dr. Rao again. It leaks.": "Yesterday I met Dr. Rao again",
        "Hi.": "Hi",
    }.items():
        assert title_from(text) == title
    long = title_from("I was thinking about the way " * 5)
    assert long.endswith("…") and len(long) <= 61 and not long[:-1].endswith(" ")
