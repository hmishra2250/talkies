"""Settings, Recordings from your phone: the folders looked through by themselves
(recording_inbox.py), and their rows in the window (web/js/recording-folders.js)."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from test_recording_inbox import inbox, scan  # noqa: F401
from test_web_app import NODE, run_page
from test_web_help import READY

from talkies import cli, recording_inbox
from talkies.config import load_config
from talkies.mcp import is_private

WALK = "Talkies_20260305T111000Z_e3494821-df91-4c8b-bb58-e0b05a9f8310.wav"


def ask(t, action, **more):
    return t.handle({"command": "recording_inbox", "action": action, **more})


def choose(t, folder, rule):
    answer = ask(t, "choose", folder=str(folder), rule=rule)
    assert answer["ok"], answer
    return answer["folders"]


def look(t):
    t.recording_inbox.check_folders()
    return ask(t, "folders")["folders"]


def test_nothing_is_looked_at_until_a_folder_is_chosen(inbox):  # noqa: F811
    t, folder = inbox
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    assert look(t) == [] and not t.store.recent()
    seen = ask(t, "look", folder=str(folder))
    assert (seen["count"], seen["names"], seen["rule"]) == (1, ["walk.wav"], None)
    assert look(t) == [] and not t.store.recent()  # a look brings nothing in
    assert not ask(t, "choose", folder=str(folder), rule="everything")["ok"]
    assert not t.config.recording_folders


def test_conversations_come_in_as_private_meetings_and_only_once(inbox):  # noqa: F811
    t, folder = inbox
    (folder / "Site visit.wav").write_bytes(b"sound of a visit")
    (folder / "broken.wav").write_bytes(b"bad audio")
    choose(t, folder, "private")
    assert load_config().recording_folders == t.config.recording_folders
    [shown] = look(t)
    [row] = t.store.recent()
    assert row["mode"] == "meeting" and is_private(row)
    assert shown["came"] == [{"id": row["id"], "title": "Site visit"}]
    assert [one["name"] for one in shown["failed"]] == ["broken.wav"] and shown["failed"][0][
        "error"
    ]
    assert shown["here"] == 1 and shown["checked"] and not shown["running"]
    [again] = look(t)
    assert len(t.store.recent()) == 1 and again["came"] == shown["came"]


def test_own_thoughts_come_in_as_voice_notes_that_assistants_may_read(inbox):  # noqa: F811
    t, folder = inbox
    (folder / "Before.wav").write_bytes(b"sound before")
    scan(t, folder, True)
    (folder / WALK).write_bytes(b"sound of a walk")
    choose(t, folder, "mine")
    look(t)
    rows = {json.loads(row["metadata_json"])["file"]["name"]: row for row in t.store.recent()}
    assert is_private(rows["Before.wav"]) and rows["Before.wav"]["mode"] == "meeting"  # as it was
    walk = rows[WALK]
    assert walk["mode"] == "note" and not is_private(walk)
    assert json.loads(walk["metadata_json"])["title"].startswith("This is piece")
    assert datetime.fromisoformat(walk["created_at"]) == datetime.fromisoformat(
        "2026-03-05T11:10:00+00:00"
    )
    assert Path(walk["note_path"]).parent.name == "notes"
    choose(t, folder, "private")  # from now on
    (folder / "Later.wav").write_bytes(b"sound later")
    look(t)
    later = next(row for row in t.store.recent() if "Later.wav" in row["metadata_json"])
    assert is_private(later) and not is_private(t.store.get(walk["id"]))


def test_a_rule_nobody_knows_is_private(inbox):  # noqa: F811
    t, folder = inbox
    t.config.recording_folders = {str(folder): "Mine"}
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    look(t)
    assert is_private(t.store.recent()[0])


def test_a_folder_that_is_gone_is_said_and_looked_for_again(inbox):  # noqa: F811
    t, folder = inbox
    away = folder.with_name("unplugged")
    choose(t, folder, "private")
    folder.rename(away)
    [shown] = look(t)
    assert "There is no folder at" in shown["problem"]
    away.rename(folder)
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    [shown] = look(t)
    assert shown["problem"] == "" and shown["here"] == 1


def test_a_recording_under_way_comes_first(inbox, monkeypatch):  # noqa: F811
    t, folder = inbox
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    choose(t, folder, "private")
    t._ending = True
    [shown] = look(t)
    assert "recording" in shown["waits"] and not t.store.recent()
    t._ending = False
    monkeypatch.setattr(t, "model_ready", lambda: False)
    assert "speech model" in look(t)[0]["waits"] and not t.store.recent()
    monkeypatch.setattr(t, "model_ready", lambda: True)
    assert look(t)[0]["waits"] == "" and len(t.store.recent()) == 1


def test_look_now_tries_what_failed_again(inbox, monkeypatch):  # noqa: F811
    t, folder = inbox
    (folder / "silent.wav").write_bytes(b"bad audio")
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    added, add = [], t.files.add
    monkeypatch.setattr(t.files, "add", lambda *a, **k: added.append(a[0]) or add(*a, **k))
    choose(t, folder, "private")
    look(t)
    [before] = look(t)
    assert sorted(added) == ["silent.wav", "walk.wav"]  # not every minute
    ask(t, "check", folder=str(folder))
    look(t)
    [after] = look(t)
    assert sorted(added) == ["silent.wav", "silent.wav", "walk.wav"]
    assert after["came"] == before["came"] != []  # with its Open button
    assert after["here"] == 1


def test_undo_brings_back_a_folder_that_is_not_there_now(inbox):  # noqa: F811
    t, folder = inbox
    choose(t, folder, "private")
    folder.rename(folder.with_name("unplugged"))
    choose(t, folder, None)
    assert not ask(t, "choose", folder=str(folder), rule="private")["ok"]  # typed, it is a slip
    assert ask(t, "choose", folder=str(folder), rule="private", back=True)["ok"]
    [shown] = look(t)
    assert shown["rule"] == "private" and "There is no folder at" in shown["problem"]
    own = recording_inbox.data_dir() / "nowhere"
    assert not ask(t, "choose", folder=str(own), rule="private", back=True)["ok"]


def test_one_folder_under_two_names_has_one_answer(inbox):  # noqa: F811
    """As ~/Phone and ~/phone are on a Mac; here by a link above it, which any system has."""

    t, folder = inbox
    (folder.parent / "link").symlink_to(folder.parent)
    other = folder.parent / "link" / folder.name
    choose(t, folder, "private")
    assert ask(t, "look", folder=str(other))["rule"] == "private"
    [shown] = choose(t, other, "mine")
    assert shown["rule"] == "mine" and len(t.config.recording_folders) == 1
    assert choose(t, other, None) == []
    # Written twice in config.toml, with both answers: the private one counts.
    t.config.recording_folders = {str(other): "mine", str(folder): "private"}
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    look(t)
    [row] = t.store.recent()
    assert is_private(row)


def test_a_recording_known_already_is_not_read_again_after_a_restart(  # noqa: F811
    inbox,  # noqa: F811
    monkeypatch,
):
    t, folder = inbox
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    (folder / "copy.wav").write_bytes(b"sound of a walk")
    choose(t, folder, "private")
    look(t)
    read, digest = [], recording_inbox.hashlib.file_digest
    monkeypatch.setattr(
        recording_inbox.hashlib, "file_digest", lambda *a: read.append(1) or digest(*a)
    )
    t.recording_inbox = recording_inbox.RecordingInbox(t)
    [shown] = look(t)
    assert not read and shown["here"] == 2
    with t.store._connect() as connection:
        kept = connection.execute("SELECT * FROM recording_inbox_files").fetchall()
    assert len(kept) == 2 and "walk" not in str([tuple(row) for row in kept])
    (folder / "walk.wav").write_bytes(b"sound of another walk")
    t.recording_inbox = recording_inbox.RecordingInbox(t)
    look(t)
    assert len(read) == 1 and len(t.store.recent()) == 2


def test_the_command_says_what_the_recordings_of_a_folder_become(inbox, capsys):  # noqa: F811
    t, folder = inbox
    (folder / "walk.wav").write_bytes(b"sound of a walk")
    args = cli.build_parser().parse_args(["inbox", "scan", str(folder)])
    assert recording_inbox.run(args, t.handle) == 0
    assert json.loads(capsys.readouterr().out)["arrive_as"] == "private meetings"
    choose(t, folder, "mine")
    assert recording_inbox.run(args, t.handle) == 0
    assert "assistants may read" in json.loads(capsys.readouterr().out)["arrive_as"]
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["inbox", "scan", "--help"])
    assert "unless Settings says" in " ".join(capsys.readouterr().out.split())


def test_a_folder_taken_out_brings_in_nothing_more(inbox, monkeypatch):  # noqa: F811
    t, folder = inbox
    for name in ("a", "b"):
        (folder / f"{name}.wav").write_bytes(b"sound " + name.encode())
    choose(t, folder, "private")
    one = t.recording_inbox._one

    def first(path, *args, **how):
        came = one(path, *args, **how)
        choose(t, folder, None)
        return came

    monkeypatch.setattr(t.recording_inbox, "_one", first)
    assert look(t) == [] and len(t.store.recent()) == 1
    assert load_config().recording_folders == {}


def test_the_watch_looks_at_once_and_ends_with_talkies(inbox, monkeypatch):  # noqa: F811
    t, _folder = inbox
    looks = []
    monkeypatch.setattr(t.recording_inbox, "check_folders", lambda: looks.append(1) or 1 / 0)
    monkeypatch.setattr(recording_inbox, "CHECK_SECONDS", 0.01)
    t.recording_inbox.watch(lambda: len(looks) < 3)  # and whatever goes wrong, it goes on
    assert len(looks) == 3


def test_it_warns_where_far_more_than_recordings_arrives(tmp_path, monkeypatch):
    home = tmp_path / "home" / "asha"
    (home / ".config").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    (home / ".config" / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Hämtningar"\n')
    for place in (home, home.parent, home.with_name("ben"), home / "Downloads", home / "Documents"):
        assert recording_inbox.holds_more(place, home), place
    assert recording_inbox.holds_more(home / "Hämtningar", home)
    for place in (home / "Phone-recordings", home / "Downloads" / "Walks"):
        assert not recording_inbox.holds_more(place, home), place


PAGE = (
    READY
    + """
let folders = [];
const one = (folder, rule, more = {}) => ({
  folder, rule, checked: "2026-03-05T11:10:00+00:00", running: false, waits: "", problem: "",
  holds_more: false, here: 0, arriving: 0, came: [], failed: [], ...more });
let holds = false;
H.routes["/api/recording-folders"] = ({ body }) => {
  if (!body) return { ok: true, folders };
  if (body.action === "look") {
    return { ok: true, folder: body.folder, count: 7, names: ["a.m4a", "<b>.m4a"],
      holds_more: holds, rule: null };
  }
  folders = folders.filter((had) => had.folder !== body.folder);
  if (body.rule) folders.push(one(body.folder, body.rule));
  return { ok: true, folders };
};
const settle = async () => { await H.advance(0); await H.advance(0); };
const press = async (dataset) => {
  const closest = (sel) => (sel === "[data-action]" ? { dataset } : null);
  await onClick({ target: { closest } });
  await settle();
};
const html = () => recordingFoldersGroup()[1].join("");
go("settings");
await settle();
"""
)
needs_node = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


@needs_node
def test_the_window_asks_once_what_the_recordings_are(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const off = html();
await lookInFolder("~/Walks");
const asked = html();
const before = H.sent("/api/recording-folders").filter((r) => r.body?.action === "choose").length;
await press({ action: "inbox-choose", rule: "private" });
const on = html();
await takeBack("undo");
await settle();
const undone = folders.length;
folders = [one("/Volumes/Card", "private")];
await loadRecordingFolders();
await press({ action: "inbox-remove", folder: "/Volumes/Card" });
await takeBack("undo");
await settle();
const back = H.sent("/api/recording-folders").filter((r) => r.body).at(-1).body;
folders = [];
await loadRecordingFolders();
holds = true;
await lookInFolder("~/Downloads");
const warned = html();
await press({ action: "inbox-choose", rule: "mine" });
await takeBack("undo");
const now = folders.map((had) => [had.folder, had.rule]);
return { off, asked, before, on, undone, back, warned, last: now };
""",
    )
    assert "Off until you choose one" in result["off"]
    assert "7 recordings in it now: a.m4a, &lt;b&gt;.m4a and others" in result["asked"]
    assert "my assistants may read them" in result["asked"] and "podcast" not in result["asked"]
    assert result["before"] == 0  # a look chooses nothing
    assert "What are the recordings" not in result["on"] and "~/Walks" in result["on"]
    assert result["undone"] == 0
    # Its disk may be unplugged meanwhile, which a folder brought back may be.
    assert result["back"] == {
        "action": "choose", "folder": "/Volumes/Card", "rule": "private", "back": True,
    }  # fmt: skip
    assert "podcast" in result["warned"]
    # Who may read your words is never changed by Undo.
    assert result["last"] == [["~/Downloads", "mine"]]


@needs_node
def test_the_window_shows_what_came_in_and_what_did_not(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
folders = [one("~/Walks", "mine", { here: 3, came: [{ id: 8, title: "So I think" }],
  failed: [{ name: "x.m4a", error: "No speech was heard in this file" }] }),
  one("/Volumes/Card", "private", { problem: "There is no folder at /Volumes/Card" })];
await loadRecordingFolders();
const rows = html();
const found = findSettings("voice memos").map((row) => row.id);
return { rows, found };
""",
    )
    rows = result["rows"]
    assert "3 recordings in it are in Talkies. 1 couldn’t be brought in" in rows
    assert "Came in: So I think" in rows and "x.m4a: No speech was heard in this file" in rows
    assert "There is no folder at /Volumes/Card. Talkies looks again every minute" in rows
    assert "recording_folders" in result["found"]


@needs_node
def test_a_sent_forms_button_is_found_again_without_a_name_of_its_own(tmp_path: Path) -> None:
    """Else the cursor went to the folder's field when "Look in it" was pressed, and the page
    said "Looking…" until that field was left."""
    asked = run_page(
        tmp_path,
        READY
        + """
const button = (type) => ({ dataset: {}, name: "", type,
  closest: () => ({ dataset: { form: "inbox-folder" } }) });
const root = { querySelector: (selector) => selector };
return [sameControl(root, button("submit")), sameControl(root, button("button"))];
""",
    )
    assert asked == ['[data-form="inbox-folder"] [type="submit"]', None]
