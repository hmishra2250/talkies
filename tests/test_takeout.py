"""Everything out as a folder anybody can read (takeout.py), and Your things (things.py)."""

import errno
import json
import shutil
import stat
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from test_service import service

from talkies import bring, companion, takeout, window_home
from talkies.config import data_dir, state_dir

SECRETS = ("hooks.slack.com/services/T0/B0/zzSECRETzz", "ntn_SECRETnotion", "ICSSECRET", "pw0rd")


def daemon_with_things(tmp_path: Path, monkeypatch):
    daemon = service(tmp_path, monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    recordings = data_dir() / "recordings"
    recordings.mkdir(parents=True, exist_ok=True)

    def sound(name: str) -> Path:
        path = recordings / name
        path.write_bytes(b"RIFF" + name.encode() * 50)
        return path

    def add(mode="dictation", text="Hello there.", **more):
        return daemon.store.save(
            mode=mode,
            text=text,
            audio_path=more.pop("audio", None),
            note_path=None,
            metadata=more.pop("metadata", {}),
            status=more.pop("status", "pasted"),
            **more,
        )

    daemon.config.replacements = {"Priya": "Priya", "tomash": "Tomasz"}
    daemon.config.snippets = {"sign off": "Best,\nSam\n~~~\n# not a heading"}
    add(app_name="Slack")
    add(app_name="Slack", text="नमस्ते / hello")
    add(
        "meeting",
        "Hi.\nGo.",
        audio=sound("m.wav"),
        metadata={
            "title": "Plans: a/b",
            "notes": "ask about June",
            "summary": "**In short:** Go.",
            "segments": [
                {"start": 0, "end": 1, "text": "Hi.", "speaker": "you"},
                {"start": 65, "end": 66, "text": "Go.", "speaker": "them", "voice": "them-1"},
            ],
            "voices": {"them-1": {"name": "Priya", "seconds": 1, "embedding": [0.123456]}},
            "calendar": {"title": "x", "join": "https://meet.example/?pwd=pw0rd"},
        },
        status="saved",
    )
    add(text="Between us.", metadata={"private": True}, audio=sound("p.wav"))
    add(text="Never mind.", status="cancelled")
    add(text="", audio=sound("f.wav"), status="failed")
    return daemon, out


def finished(daemon) -> dict:
    for _ in range(200):
        state = daemon.handle({"command": "take_out_state"})
        if state["state"] != "working":
            return state
        time.sleep(0.02)
    raise AssertionError("It never ended")


def take(daemon, out: Path, **more) -> tuple[dict, Path]:
    answer = daemon.handle({"command": "take_out", "folder": str(out), **more})
    assert answer["ok"], answer
    return finished(daemon), out / f"Talkies, {datetime.now().day} {datetime.now():%B %Y}"


def everything(folder: Path) -> str:
    texts = [str(path) for path in folder.rglob("*")]
    return "\n".join(
        texts
        + [
            path.read_text()
            for path in folder.rglob("*")
            if path.suffix != ".wav" and path.is_file()
        ]
    )


def test_all_of_it_can_be_read_without_talkies(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    state, folder = take(daemon, out)
    assert state["state"] == "done", state
    assert state["left"] == ["1 private item", "1 discarded recording"]
    assert [path.name for path in out.iterdir()] == [folder.name]
    month = folder / f"{datetime.now():%Y}" / f"{datetime.now():%m %B}"
    names = sorted(path.name[8:] for path in month.iterdir())
    assert names == [
        "Dictation.md",
        "Dictation.wav",
        "Plans a b.md",
        "Plans a b.wav",
        "Slack (2).md",
        "Slack.md",
    ]
    meeting = next(month.glob("*Plans a b.md")).read_text()
    for part in ("# Plans: a/b", "**In short:** Go.", "ask about June", "[01:05] Priya: Go."):
        assert part in meeting
    assert "Plans%20a%20b.wav)" in meeting
    assert "couldn’t write this one down" in next(month.glob("*Dictation.md")).read_text()
    assert "- Tomasz, when it hears “tomash”" in (folder / "Dictionary.md").read_text()
    assert "~~~~\nBest,\nSam\n~~~\n# not a heading\n~~~~" in (folder / "Snippets.md").read_text()
    kept = json.loads((folder / "Everything.json").read_text())
    assert len(kept["recordings"]) == 4 and kept["words"] == ["Priya"]
    line = next(one for one in kept["recordings"] if one["kind"] == "meeting")["lines"][1]
    assert line == {"start": 65, "end": 66, "speaker": "Priya", "text": "Go."}
    read_me = (folder / "Read me.txt").read_text()
    assert "1 private item" in read_me and "isn't protected" in read_me
    for path in [folder, *folder.rglob("*")]:
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600)


def test_no_key_or_address_that_lets_anybody_in_is_written(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    from talkies import destinations

    slack = {"kind": "slack", "name": "Team", "url": f"https://{SECRETS[0]}"}
    destinations.save(slack)
    daemon.config.behavior.calendar_ics = "https://calendar.example/ICSSECRET/basic.ics"
    daemon.config.behavior.notes_model_url = "http://sam:pw0rd@localhost:1234/v1"
    (state_dir() / "dashboard-token").write_text("TOKENSECRET")
    _, folder = take(daemon, out, private=True)
    text = everything(folder)
    assert "Team (Slack)" in text and "Between us." in text
    for secret in (*SECRETS, "TOKENSECRET", "0.123456", "embedding"):
        assert secret not in text


def test_what_is_private_goes_only_when_it_is_ticked(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    look = daemon.handle({"command": "your_things"})["takeout"]
    assert look["items"] == 4 and look["private"]["items"] == 1 and look["sounds"] == 2
    _, folder = take(daemon, out, sound=False)
    assert "Between us." not in everything(folder)
    assert not list(folder.rglob("*.wav"))
    # The next one never writes over the last.
    state, _ = take(daemon, out, private=True)
    assert state["folder"].endswith("(2)")
    assert "Between us." in everything(out / f"{folder.name} (2)")
    assert "Between us." not in everything(folder)


def test_to_dos_added_by_hand_go_too_a_private_meetings_only_when_ticked(
    tmp_path: Path, monkeypatch
) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    hidden = next(row for row in daemon.store.recent(20) if row["text"] == "Between us.")
    with daemon.store._connect() as connection:
        connection.execute("UPDATE transcripts SET mode = 'meeting' WHERE id = ?", (hidden["id"],))
    add = {"command": "own_todo_add"}
    daemon.handle(add | {"text": "Call the bank", "day": "2026-12-31"})
    daemon.handle(add | {"text": "Order paper", "done_at": "2026-12-24T09:00:00+00:00"})
    assert daemon.handle(add | {"text": "Between two", "meeting_id": hidden["id"]})["ok"]
    _, folder = take(daemon, out, sound=False)
    page = (folder / "To-dos.md").read_text()
    assert "- [ ] Call the bank (" in page and "- [x] Order paper (" in page
    assert "Between two" not in everything(folder)
    kept = json.loads((folder / "Everything.json").read_text())
    assert [one["text"] for one in kept["own_todos"]] == ["Order paper", "Call the bank"]
    take(daemon, out, private=True)
    assert "Between two" in (out / f"{folder.name} (2)" / "To-dos.md").read_text()


def test_one_made_private_on_the_way_stays_out(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    plan = daemon.takeout._plan(private=False)
    daemon.store.update_metadata(plan.rows[0]["id"], {"private": True})
    monkeypatch.setattr(daemon.takeout, "_plan", lambda **_: plan)
    state, folder = take(daemon, out)
    assert len(json.loads((folder / "Everything.json").read_text())["recordings"]) == 3
    assert "2 private items" in state["left"]


def _changed_once_written(daemon, monkeypatch, change) -> None:
    """``change`` is done to the first recording once its page is in the folder."""

    recording, changed = takeout._Writer._recording, []

    def changing(writer, row, with_sound):
        entry = recording(writer, row, with_sound)
        if not changed:
            changed.append(row["id"])
            change(row["id"])
        return entry

    monkeypatch.setattr(takeout._Writer, "_recording", changing)


def _make_private(daemon):
    return lambda number: daemon.set_private(True, transcript_id=number)


def _discard(daemon):
    return lambda number: daemon.store.set_status(number, "cancelled")


@pytest.mark.parametrize(
    ("change", "said"), [(_make_private, "made private"), (_discard, "discarded")]
)
def test_one_that_is_in_it_already_ends_it(tmp_path: Path, monkeypatch, change, said) -> None:
    """A folder without private items is the one somebody hands over: it kept a meeting made
    private while it was written, and its Read me gave the old number of those left out."""

    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    _changed_once_written(daemon, monkeypatch, change(daemon))
    state, _ = take(daemon, out)
    assert state["state"] == "failed" and said in state["error"]
    assert not list(out.iterdir())


def test_a_private_one_may_become_private_where_those_go_too(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    _changed_once_written(daemon, monkeypatch, _make_private(daemon))
    assert take(daemon, out, private=True)[0]["state"] == "done"


def test_nothing_is_deleted_for_good_while_it_is_written(tmp_path: Path, monkeypatch) -> None:
    """Talkies said "Deleted permanently", and the words were in the folder a moment later."""

    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    gone = daemon.store.save(
        mode="dictation", text="Old.", audio_path=None, note_path=None, metadata={}
    )
    daemon.store.set_status(gone, "cancelled")
    refused = []

    def delete(_number) -> None:
        for command in (
            lambda: daemon.delete_permanently(gone),
            lambda: daemon._remove_imported("synthetic"),
        ):
            with pytest.raises(ValueError, match="taking everything out") as why:
                command()
            refused.append(str(why.value))
        daemon.config.behavior.dictation_text_retention_days = 1
        monkeypatch.setattr(daemon.store, "old_dictations", lambda _days: [gone])
        assert daemon.prune_words() == 0
        daemon.config.behavior.dictation_text_retention_days = 0

    _changed_once_written(daemon, monkeypatch, delete)
    assert take(daemon, out)[0]["state"] == "done"
    assert len(refused) == 2 and daemon.store.get(gone) and not daemon._deleting
    assert daemon.delete_permanently(gone)["deleted"]


def test_stopped_or_out_of_room_it_leaves_nothing(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    copy = takeout._Writer._copy

    def stopping(self, *args):
        daemon.handle({"command": "take_out_stop"})
        return copy(self, *args)

    monkeypatch.setattr(takeout._Writer, "_copy", stopping)
    assert take(daemon, out)[0]["state"] == "stopped" and not list(out.iterdir())

    def full(self, *_args):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(takeout._Writer, "_copy", full)
    state, _ = take(daemon, out)
    assert state["state"] == "failed" and "disk filled up" in state["error"]
    assert not list(out.iterdir())


def test_what_is_in_the_way_is_said_before(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)

    def refused(folder: object) -> str:
        answer = daemon.handle({"command": "take_out", "folder": str(folder)})
        assert not answer["ok"] and not list(out.iterdir())
        return answer["error"]

    assert "no folder" in refused(tmp_path / "gone")
    assert "whole path" in refused("Documents")
    assert "own folder" in refused(data_dir() / "recordings")
    usage = shutil.disk_usage(out)._replace(free=1_000_000)
    monkeypatch.setattr(takeout.shutil, "disk_usage", lambda _path: usage)
    assert "isn’t room" in refused(out)


def test_show_in_finder_takes_no_path(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    shown = []
    monkeypatch.setattr(companion, "show_file", shown.append)
    assert daemon.handle({"command": "show_things", "what": "sound"})["ok"]
    assert not daemon.handle({"command": "show_things", "what": "/etc"})["ok"]
    assert not daemon.handle({"command": "show_things", "what": "takeout"})["ok"]
    _, folder = take(daemon, out)
    assert daemon.handle({"command": "show_things", "what": "takeout"})["ok"]
    assert shown == [data_dir() / "recordings", folder]


@pytest.mark.parametrize("macos", [True, False])
def test_a_folder_is_shown_on_both_systems(tmp_path: Path, monkeypatch, macos: bool) -> None:
    ran = []
    monkeypatch.setattr(companion.subprocess, "Popen", lambda command, **_: ran.append(command))
    monkeypatch.setattr(companion.shutil, "which", lambda name: f"/usr/bin/{name}")
    file = tmp_path / "a.txt"
    file.write_text("x")
    companion.show_file(file, macos=macos)
    expected = ["/usr/bin/open", "-R", str(file)] if macos else ["/usr/bin/xdg-open", str(tmp_path)]
    assert ran == [expected]


def test_there_and_back_again(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    daemon.modes.update("Tidy", {"instruction": "Make it short", "apps": ["Slack"]}, adding=True)
    daemon.update_named_transform("Shorter", "Halve it")
    daemon.set_option("spoken_code", True)
    daemon.set_option("typing_wpm", 71)
    _, folder = take(daemon, out)
    given = json.loads((folder / takeout.WORDS_FILE).read_text())
    assert not bring.look(daemon, given)["items"]  # the same Talkies: nothing to bring

    other = service(tmp_path / "other", monkeypatch)
    # What this one has: the same name for something else, and an app another mode is used in.
    other.update_replacement("tomash", "Tomáš")
    other.modes.update("Mine", {"apps": ["Slack"]}, adding=True)
    other.set_option("typing_wpm", 55)
    look = other.handle({"command": "bring_look", "given": given})
    items = {one["id"]: one for one in look["items"]}
    assert items["words:tomash"]["here"] == "Tomáš" and "here" not in items["words:priya"]
    assert items["settings:typing_wpm"]["here"] == "55"
    assert "here" not in items["settings:spoken_code"]
    new = [one["id"] for one in look["items"] if "here" not in one]
    done = other.handle({"command": "bring_in", "given": given, "ids": new})
    assert not done["refused"], done
    assert {one["id"] for one in done["done"]} == set(new)
    assert other.config.replacements == {"tomash": "Tomáš", "Priya": "Priya"}
    assert other.config.snippets == daemon.config.snippets
    assert other.config.modes["Tidy"]["instruction"] == "Make it short"
    assert "apps" not in other.config.modes["Tidy"] and other.config.modes["Mine"]["apps"]
    assert "Slack stays" in next(one for one in done["done"] if one["group"] == "modes")["note"]
    assert other.config.named_transforms["Shorter"] == "Halve it"
    assert other.config.behavior.spoken_code and other.config.behavior.typing_wpm == 55
    # What differs comes when it is ticked, and only that.
    done = other.handle({"command": "bring_in", "given": given, "ids": ["words:tomash"]})
    assert [one["name"] for one in done["done"]] == ["tomash"]
    assert other.config.replacements["tomash"] == "Tomasz"


def test_a_file_can_not_turn_on_what_sends_or_listens(tmp_path: Path, monkeypatch) -> None:
    daemon = service(tmp_path, monkeypatch)
    given = {
        "settings": {
            "never_send": False,
            "mcp_allow_changes": True,
            "meeting_detection": "auto",
            "screen_ocr": True,
            "notes_model_url": "https://elsewhere.example",
            "microphone": "x",
            "dictation_audio_retention_days": 1,
            "context_awareness": True,
            "typing_wpm": "fast",
        }
    }
    look = daemon.handle({"command": "bring_look", "given": given})
    assert look["items"] == [] and look["left"] == ["1 setting Talkies can’t read"]
    for nothing in ({}, None, [], {"recordings": [1]}):
        answer = daemon.handle({"command": "bring_look", "given": nothing})
        assert "nothing for Talkies in that file" in answer["error"]


def test_talkies_ending_leaves_no_half_folder(tmp_path: Path, monkeypatch) -> None:
    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    begun = threading.Event()

    def slow(self, *_args):
        begun.set()
        while True:
            self._check()
            time.sleep(0.01)

    monkeypatch.setattr(takeout._Writer, "_copy", slow)
    assert daemon.handle({"command": "take_out", "folder": str(out)})["ok"]
    assert begun.wait(5)
    assert "(not finished)" in next(out.iterdir()).name
    assert "taking everything out" in window_home.busy_with(daemon)
    assert "already" in daemon.handle({"command": "take_out", "folder": str(out)})["error"]
    daemon.takeout.close()
    assert not list(out.iterdir()) and not window_home.busy_with(daemon)


def test_a_picture_in_a_meetings_chat_is_fetched_by_nobody(tmp_path: Path, monkeypatch) -> None:
    from talkies.chat import Thread

    daemon, out = daemon_with_things(tmp_path, monkeypatch)
    meeting = next(row for row in daemon.store.search(limit=9) if row["mode"] == "meeting")
    thread = Thread.new()
    thread.add("you", "What about ![June](https://example.com/q.png)?")
    thread.add(
        "assistant", "**Go.** ![](https://example.com/a.png?said=Go) See [this](https://x.y)."
    )
    daemon.chats.save(thread)
    daemon.store.update_metadata(meeting["id"], {"chat_thread": thread.id})
    _state, folder = take(daemon, out)
    page = next(folder.rglob("*Plans a b.md")).read_text()
    assert "**Answer:** **Go.**  See [this](https://x.y)." in page
    assert "**You asked:** What about !\\[June\\](https" in page and "![" not in page
