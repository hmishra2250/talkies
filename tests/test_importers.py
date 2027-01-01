"""Moving to Talkies from another dictation app (importers): what is found, shown, brought over
and taken out again, from invented data folders laid out as each app documents its own."""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import stat
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import import_profiles as profiles
import pytest
from import_profiles import put, wav

from talkies import importers, modes, wispr
from talkies.config import Config, data_dir, load_config, state_dir
from talkies.importers import base, dictionary_file, move, superwhisper, to_modes
from talkies.importers.base import ImportProblem, Left, Settings
from talkies.store import TranscriptStore

ALL = list(move.KINDS)


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    place = tmp_path / "home"
    place.mkdir()
    monkeypatch.setenv("HOME", str(place))
    return place


@pytest.fixture
def store() -> TranscriptStore:
    return TranscriptStore()


def folder_of(tmp_path: Path, key: str) -> tuple[Path, object]:
    """An invented data folder of this app, and what keeps its databases open."""

    root = tmp_path / key
    return root, getattr(profiles, key)(root)


def shown(found: dict, kind: str) -> dict:
    return next((one for one in found["kinds"] if one["key"] == kind), {"new": 0, "already": 0})


def counts(found: dict) -> dict[str, int]:
    return {one["key"]: one["new"] for one in found["kinds"]}


def everything(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# ---- looking ---------------------------------------------------------------------------------


def test_apps_are_found_by_folder_name_and_nothing_is_opened(home: Path, monkeypatch) -> None:
    profiles.superwhisper(home / "superwhisper")
    (home / "Library/Containers/com.goodsnooze.MacWhisper").mkdir(parents=True)

    def refuse(*args, **_kwargs):
        raise AssertionError(f"opened {args[0]}")

    for name in ("open", "listdir", "scandir"):
        monkeypatch.setattr(os, name, refuse)
    monkeypatch.setattr(sqlite3, "connect", refuse)
    asked: list[Path] = []
    is_dir = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda self: asked.append(self) or is_dir(self))

    found = {app["key"] for app in importers.found() if app["found"]}

    assert found == {"superwhisper", "macwhisper"}
    # Looking in Documents makes macOS ask for permission.
    assert not any("Documents" in path.parts for path in asked)


def test_nothing_is_found_on_a_computer_with_none_of_them(home: Path) -> None:
    assert [app["key"] for app in importers.found()] == list(move.APPS)
    assert not any(app["found"] for app in importers.found())
    with pytest.raises(ImportProblem, match="isn’t on this computer"):
        importers.preview("superwhisper", Config(), TranscriptStore())


def test_superwhisper_is_read_from_the_folder_its_own_settings_name(home: Path) -> None:
    moved = home / "Elsewhere"
    profiles.superwhisper(moved / "superwhisper")
    base.support_folder("superwhisper").mkdir(parents=True)
    profiles.preferences(home, appFolderDirectory=str(moved))
    assert superwhisper.APP.folder() == moved / "superwhisper"
    # Older versions keep it in Documents.
    profiles.preferences(home, appFolderDirectory=7)
    assert superwhisper.APP.folder() is None
    profiles.superwhisper(home / "Documents" / "superwhisper")
    assert superwhisper.APP.folder() == home / "Documents" / "superwhisper"


# ---- each app --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (
            "superwhisper",
            {
                "words": 2,
                "replacements": 2,
                "snippets": 1,
                "styles": 2,
                "modes": 3,
                "apps": 2,
                "dictations": 2,
                "meetings": 1,
                "audio": 2,
            },
        ),
        ("voiceink", {"words": 2, "replacements": 2, "dictations": 2, "audio": 1}),
        ("macwhisper", {"dictations": 1, "notes": 1, "meetings": 1}),
        ("handy", {"words": 2, "dictations": 2, "notes": 1, "audio": 1}),
        ("aqua", {"words": 1, "replacements": 1, "dictations": 1}),
        ("wispr", {"words": 1, "replacements": 1, "snippets": 1, "dictations": 1}),
    ],
)
def test_an_app_is_shown_imported_once_and_taken_out_whole(
    key: str, expected: dict[str, int], tmp_path: Path, store: TranscriptStore
) -> None:
    root, _open = folder_of(tmp_path, key)
    theirs = everything(root)
    config = load_config()
    config.replacements = {"mine": "Mine"}
    move.save_replacements(config.replacements)
    own = store.save(mode="dictation", text="my own", audio_path=None, note_path=None, metadata={})
    before = load_config()

    found = importers.preview(key, config, store, root)
    assert counts(found) == expected
    assert load_config() == before and not (state_dir() / "imports.json").exists()

    done = importers.carry(key, ALL, config, store, root)
    assert {kind: n for kind, n in done["added"].items() if n} == expected
    saved = load_config()
    assert saved.replacements == config.replacements and saved.replacements["mine"] == "Mine"
    assert len(saved.replacements) == 1 + expected.get("words", 0) + expected.get("replacements", 0)
    past = sum(expected.get(kind, 0) for kind in move.PAST)
    assert len(store.recent(100)) == 1 + past

    again = importers.preview(key, config, store, root)
    assert not any(counts(again).values())
    assert not any(importers.carry(key, ALL, config, store, root)["added"].values())
    assert len(store.recent(100)) == 1 + past and load_config() == saved

    out = importers.undo(key, config, store)
    assert out["removed"]["history"] == past and out["kept"] == 0
    assert load_config() == before
    assert [row["id"] for row in store.recent(100)] == [own]
    assert not list((data_dir() / "recordings").glob("*"))
    with pytest.raises(ImportProblem, match="Nothing from"):
        importers.undo(key, config, store)

    assert everything(root) == theirs  # nothing written, moved or added in the app's folder
    assert not list((state_dir() / "importing").glob("*"))  # and no copy of it left behind


def test_a_superwhisper_meeting_keeps_its_speakers_notes_and_summary(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    importers.carry("superwhisper", ["meetings"], Config(), store, root)
    (row,) = store.recent(10)
    metadata = json.loads(row["metadata_json"])
    assert row["mode"] == "meeting" and row["duration_seconds"] == 61
    assert row["text"] == "Shall we start?\nYes."
    assert row["created_at"][:4] == "2026"
    assert metadata["title"] == "Crate planning"
    assert metadata["notes"] == "Ask about the lids"
    assert metadata["summary"] == "They planned the crates."
    assert [segment["voice"] for segment in metadata["segments"]] == ["them-1", "them-2"]
    assert [voice["name"] for voice in metadata["voices"].values()] == ["Ilse", ""]
    assert row["audio_path"] is None  # audio was not chosen


def test_a_superwhisper_dictation_has_its_final_and_raw_words(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    importers.carry("superwhisper", ["dictations"], Config(), store, root)
    row = store.recent(10)[-1]
    assert row["text"] == "Tell Ilse the crates are here."
    assert row["raw_text"] == "um tell ilse the crates are here"
    assert row["app_name"] == "Mail" and row["duration_seconds"] == 4.2
    assert row["status"] == "pasted"
    assert store.last_dictation() is None  # Paste Last is only for what was said here


def test_modes_come_over_only_where_talkies_does_the_same(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    found = importers.preview("superwhisper", config, store, root)
    assert {one["key"] for one in found["kinds"] if not one["on"]} == {
        "modes",
        "apps",
        "audio",
    }
    left = "\n".join(found["left"])
    assert "Mode “Haiku”" in left and "its script" in left
    assert "Mode “Chat”: its message formatting" in left  # semi-casual is not casual
    assert "switching by website" in left
    # Whole or not at all: never cut to fit.
    assert (
        "Mode “Long”: the instruction must be at most 4,000 characters, and this is 4,499" in left
    )
    assert "Mode “Voice to text”: switching on in Notes, which has a mode already" in left
    assert "leave this computer" in shown(found, "modes")["note"]
    assert "Notes → Haiku" in shown(found, "apps")["samples"]

    done = importers.carry("superwhisper", ["styles", "modes"], config, store, root)
    assert done["added"]["modes"] == 3 and done["added"]["apps"] == 0
    saved = load_config()
    assert saved.styles["Mail"] == saved.styles["Microsoft Outlook"] == "formal"
    assert "Slack" not in saved.styles
    # Each waits to be picked: on for no app, no shortcut, and not the default. A prompt keeps
    # its lines, and is not a transform as well.
    assert saved.modes == {
        "Voice to text": {"level": "none"},
        "Haiku": {"level": "settings", "instruction": "Rewrite it as a haiku.\nKeep the names."},
        "Voice to text (Superwhisper)": {
            "level": "none",
            "language": "en",
            "spoken_commands": True,
        },
    }
    assert saved.behavior.default_mode == modes.EVERYDAY
    assert saved.named_transforms == Config().named_transforms
    assert saved.transforms == saved.transform_keys == {}
    assert (
        "do shell script"
        not in (Path(os.environ["XDG_CONFIG_HOME"]) / "talkies/config.toml").read_text()
    )


def test_a_modes_apps_come_only_when_asked_for_and_never_from_the_users_own(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    config.modes, _mode = modes.changed({}, "Mine", {"apps": ["terminal"]}, adding=True)
    with pytest.raises(ImportProblem, match="choose modes too"):
        importers.carry("superwhisper", ["apps", "words"], config, store, root)
    importers.carry("superwhisper", ["modes", "apps"], config, store, root)
    saved = load_config().modes
    assert saved["Haiku"]["apps"] == ["Notes"] and saved["Mine"]["apps"] == ["terminal"]
    assert "apps" not in saved["Voice to text (Superwhisper)"]


def test_names_and_room_are_settled_before_any_mode_is_saved() -> None:
    def draft(id: str, name: str, **fields) -> to_modes.Draft:
        return to_modes.Draft(id, name, {"level": "none", **fields})

    long = "Notes for the people at the harbour office"  # 42 characters
    left = Left()
    ready = to_modes.fit(
        [draft("1", long), draft("2", long), draft("3", long), draft("4", "exact")], {}, "App", left
    )
    names = [mode.name for mode in ready]
    assert len({name.casefold() for name in names}) == 4
    assert all(len(name) <= modes.MAX_NAME_CHARS for name in names)
    assert names[1].endswith("(App)") and names[2].endswith("(App 2)")
    assert names[3] == "exact (App)"  # Exact is Talkies' own
    assert left.lines() == []

    full = {f"Mode {n}": {} for n in range(modes.MAX_MODES - 1)}
    ready = to_modes.fit([draft("1", "a"), draft("2", "b"), draft("3", "c")], full, "App", left)
    assert [mode.name for mode in ready] == ["a"] and len(full) == modes.MAX_MODES - 1
    assert left.lines() == ["2 modes past the 30 of your own that Talkies keeps"]


def test_a_modes_name_and_prompt_are_only_text(tmp_path: Path, store: TranscriptStore) -> None:
    root = profiles.superwhisper(tmp_path / "superwhisper")
    name = 'a"] = {}\n[behavior]\nhold_key = "x'
    prompt = 'Say "\\u0041".\n\n[modes]\n  - keep this\u202e\x07 indent\n"""'
    put(root / "modes" / "zz.json", {"name": name, "type": "custom", "prompt": prompt})
    before = load_config().behavior
    importers.carry("superwhisper", ["modes"], load_config(), store, root)
    saved = load_config()
    assert saved.behavior == before and len(saved.modes) == 4
    called = 'a"] = {} [behavior] hold_key = "x'
    assert saved.modes[called]["instruction"] == (
        'Say "\\u0041".\n\n[modes]\n  - keep this indent\n"""'
    )


@pytest.mark.parametrize(
    ("prompt", "switches", "expected"),
    [
        ("Turn the User Message into Spanish.", [], ()),
        ("Copy the tone of the selection committee.", [], ()),
        ("Reply to the Selected Text.", [], ("the selected text",)),
        ("<rules>Use <user_selected_text>.</rules>", [], ("the selected text",)),
        ("Prefer selection_context when there is one.", [], ("the selected text",)),
        ("Match the style of Clipboard Context.", [], ("the clipboard",)),
        ("Read USER CLIPBOARD CONTENT first.", [], ("the clipboard",)),
        ("If Application Context shows an editor, write code.", [], ("the app in front",)),
        ("Sign off as in USER INFORMATION.", [], ("the date and your name",)),
        ("Leave out any user information.", [], ()),
        # Sent with it, though the prompt never says so.
        ("Fix the grammar.", ["contextFromClipboard"], ("the clipboard",)),
        (
            "Selected Text, then <clipboard-context>.",
            ["contextFromSelection", "contextFromActiveApplication"],
            ("the selected text", "the clipboard", "the app in front"),
        ),
    ],
)
def test_what_a_prompt_would_not_get_here_is_found(
    prompt: str, switches: list[str], expected: tuple[str, ...]
) -> None:
    mode = dict.fromkeys(switches, True) | {"contextTemplate": "Copied text: "}
    assert superwhisper._unfilled(mode, prompt) == expected


def test_the_preview_says_what_talkies_does_not_fill_in_and_the_prompt_stays_as_it_is(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root = profiles.superwhisper(tmp_path / "superwhisper")
    prompt = "<task>\nAnswer the Selected Text, as in <clipboard_context>.\n</task>"
    put(root / "modes" / "reply.json", {"name": "Reply", "type": "custom", "prompt": prompt})
    config = load_config()
    found = importers.preview("superwhisper", config, store, root)
    assert shown(found, "modes")["note"].endswith(
        "The prompt of “Reply” uses the selected text or the clipboard, which Talkies doesn’t "
        "fill in"
    )
    assert (
        "Mode “Reply” can come over as it is, but its prompt uses the selected text and the "
        "clipboard, which Talkies doesn’t fill in"
    ) in found["left"]
    put(
        root / "modes" / "tidy.json",
        {"name": "Tidy", "type": "custom", "prompt": "Tidy.", "contextFromActiveApplication": True},
    )
    said = shown(importers.preview("superwhisper", config, store, root), "modes")["note"]
    assert "2 prompts use the selected text, the clipboard or the app in front, which" in said

    importers.carry("superwhisper", ["modes"], config, store, root)
    assert load_config().modes["Reply"] == {"level": "settings", "instruction": prompt}


def test_a_mode_changed_since_or_made_the_default_stays(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    importers.carry("superwhisper", ["modes"], config, store, root)
    config = load_config()  # as after a restart
    config.behavior.default_mode = "voice to TEXT"  # as config.toml may have it
    config.modes, _mode = modes.changed(config.modes, "Haiku", {"instruction": "Shorter."})
    to_modes.save_modes(config.modes)

    out = importers.undo("superwhisper", config, store)
    assert out["removed"]["settings"] == 1 and out["kept"] == 2
    assert list(load_config().modes) == ["Voice to text", "Haiku"]
    assert config.behavior.default_mode == "voice to TEXT"


def test_a_mode_that_could_not_be_saved_is_not_taken_for_one_already_here(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    add = to_modes.updater(config)

    def fails(name: str, fields, **how) -> None:
        if name == "Haiku":
            raise OSError("disk full")
        add(name, fields, **how)

    with pytest.raises(OSError):
        importers.carry("superwhisper", ["modes"], config, store, root, fails)
    assert list(load_config().modes) == ["Voice to text"]
    assert shown(importers.preview("superwhisper", config, store, root), "modes")["new"] == 2


def test_a_prompt_brought_over_as_a_transform_is_here_already_and_can_be_taken_out(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    prompts = {"Haiku": "Rewrite it as a haiku. Keep the names.", "Kept": "Mine by now."}
    config.named_transforms = dict(prompts)
    config.transform_keys = {"Kept": "Ctrl+Alt+H"}  # in use
    move.save_named_transforms(prompts, config.transform_keys)
    entry = {"at": "2026-12-22T10:00:00+00:00", "transforms": prompts}
    state_dir().mkdir(parents=True, exist_ok=True)
    (state_dir() / "imports.json").write_text(
        json.dumps({"version": 1, "apps": {"superwhisper": entry}})
    )
    found = importers.preview("superwhisper", config, store, root)
    assert shown(found, "modes")["new"] == 2 and shown(found, "modes")["already"] == 1

    out = importers.undo("superwhisper", config, store)
    assert out["removed"]["settings"] == 1 and out["kept"] == 1
    assert list(load_config().named_transforms) == ["Kept"]


def test_a_style_never_changes_a_whole_kind_of_app() -> None:
    settings = Settings(Left())
    for name in ("code", "email", "Code", "x" * 80):
        settings.style(name, "formal")
    settings.style("Mail", "shouting")
    assert settings.styles == {"Code": "formal"}


def test_handys_keys_and_prompts_are_never_shown_or_kept(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _open = folder_of(tmp_path, "handy")
    found = importers.preview("handy", Config(), store, root)
    importers.carry("handy", ALL, Config(), store, root)
    kept = b"".join(
        path.read_bytes() for path in state_dir().parent.parent.rglob("*") if path.is_file()
    )
    assert "sk-invented" not in json.dumps(found) and b"sk-invented" not in kept
    assert "1 post-processing prompt" in found["left"]


def test_macwhispers_deleted_rows_stay_deleted(tmp_path: Path, store: TranscriptStore) -> None:
    root, _open = folder_of(tmp_path, "macwhisper")
    importers.carry("macwhisper", ALL, Config(), store, root)
    rows = {row["mode"]: row for row in store.recent(10)}
    assert len(rows) == 3
    assert rows["meeting"]["text"] == "Good morning.\nMorning."  # in the order it was said
    meeting = json.loads(rows["meeting"]["metadata_json"])
    assert meeting["title"] == "Stand-up" and meeting["voices"]["them-1"]["name"] == "Ada"
    assert rows["meeting"]["duration_seconds"] == 90
    assert rows["note"]["text"] == "A whole lecture."
    assert rows["dictation"]["app_name"] == "Slack"


def test_macwhisper_dictations_without_a_date_are_counted_not_guessed(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root = tmp_path / "macwhisper"
    (root / "Database").mkdir(parents=True)
    with sqlite3.connect(root / "Database" / "main.sqlite") as connection:
        connection.execute("CREATE TABLE dictation (id INTEGER, transcribedText TEXT)")
        connection.execute("INSERT INTO dictation VALUES (1, 'when was this')")
    connection.close()
    found = importers.preview("macwhisper", Config(), store, root)
    assert found["kinds"] == []
    assert any("without a date" in line for line in found["left"])


# ---- the write-ahead log ---------------------------------------------------------------------


def test_rows_still_in_the_write_ahead_log_are_read(tmp_path: Path) -> None:
    root, _open = folder_of(tmp_path, "wispr")
    database = root / "flow.sqlite"
    # How it was read before: the log is ignored, and so is everything in it.
    live = sqlite3.connect(f"file:{database}?immutable=1", uri=True)
    assert live.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)
    live.close()
    assert [past.text for past in wispr.read_history(database)] == ["See you at Tamsin."]
    assert wispr.read_dictionary(database).vocabulary == ["Tamsin"]


def test_the_copy_is_private_and_deleted_however_reading_ends(tmp_path: Path) -> None:
    root, _open = folder_of(tmp_path, "wispr")
    connection = base.open_copy(root / "flow.sqlite")
    (folder,) = (state_dir() / "importing").iterdir()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in folder.iterdir())
    with pytest.raises(sqlite3.Error):
        connection.execute("DELETE FROM History")
    connection.close()
    assert not folder.exists()

    damaged = put(tmp_path / "damaged.sqlite", b"not a database at all " * 400)
    with pytest.raises(sqlite3.Error):
        base.open_copy(damaged)
    assert not list((state_dir() / "importing").iterdir())


def test_a_copy_left_by_an_import_that_was_killed_is_cleared(tmp_path: Path) -> None:
    root, _open = folder_of(tmp_path, "wispr")
    left = state_dir() / "importing" / "copy-old"
    put(left / "flow.sqlite", b"someone's words")
    under_way = state_dir() / "importing" / "copy-now"
    under_way.mkdir()
    old = time.time() - 86400
    os.utime(left, (old, old))
    base.open_copy(root / "flow.sqlite").close()
    assert not left.exists() and under_way.exists()


def test_a_database_that_keeps_changing_is_refused(tmp_path: Path, monkeypatch) -> None:
    root, connection = folder_of(tmp_path, "wispr")
    copy = base.copy_file

    def while_writing(source: Path, target: Path) -> None:
        copy(source, target)
        connection.execute("INSERT INTO Dictionary (phrase) VALUES ('more')")
        connection.commit()

    monkeypatch.setattr(base, "copy_file", while_writing)
    monkeypatch.setattr(base.time, "sleep", lambda _seconds: None)
    with pytest.raises(ImportProblem, match="quit the app"):
        base.open_copy(root / "flow.sqlite")
    assert not list((state_dir() / "importing").iterdir())


def test_a_disk_that_cannot_share_blocks_gets_a_plain_copy(tmp_path: Path, monkeypatch) -> None:
    root, _open = folder_of(tmp_path, "wispr")
    monkeypatch.setattr(base, "_clone", lambda _source, _target: False)
    assert len(wispr.read_history(root / "flow.sqlite")) == 1
    monkeypatch.setattr(base.shutil, "disk_usage", lambda _path: type("Disk", (), {"free": 10}))
    with pytest.raises(ImportProblem, match="free disk space"):
        wispr.read_history(root / "flow.sqlite")


# ---- untrusted content -----------------------------------------------------------------------


def test_an_audio_name_never_leads_out_of_its_folder(tmp_path: Path) -> None:
    folder = tmp_path / "recordings"
    inside = put(folder / "a.wav", wav())
    put(tmp_path / "secret.wav", wav())
    (folder / "link.wav").symlink_to(tmp_path / "secret.wav")
    (folder / "dir.wav").mkdir()
    assert base.inside(folder, "a.wav") == inside
    for name in (
        "../secret.wav",
        str(tmp_path / "secret.wav"),
        "link.wav",
        "dir.wav",
        "..",
        ".",
        "",
        "a.wav\0",
        "..\\secret.wav",
        "a.txt",
        None,
        7,
        "x" * 300 + ".wav",
    ):
        assert base.inside(folder, name) is None, name


def test_audio_is_copied_only_when_chosen_and_only_if_it_would_be_kept(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    put(root / "recordings" / "1700000003" / "output.wav", b"not a recording" * 50)
    put(data_dir() / "recordings" / "half.importing", b"RIFF")  # left by an import cut short
    config = Config()
    done = importers.carry("superwhisper", ["dictations", "meetings", "audio"], config, store, root)
    assert done["added"]["audio"] == 1
    # The March dictation is older than the 14 days Talkies keeps audio for.
    (row,) = [row for row in store.recent(10) if row["audio_path"]]
    copied = Path(row["audio_path"])
    assert row["text"] == "Recent words." and copied.read_bytes() == wav()
    assert copied.parent == data_dir() / "recordings" and copied.name.endswith("-dictation.wav")
    assert store.recover_orphaned_audio(copied.parent) == []
    assert len(list(copied.parent.iterdir())) == 1
    importers.undo("superwhisper", config, store)
    assert not copied.exists()


def test_a_recording_older_than_its_kind_is_kept_is_not_copied(
    tmp_path: Path, store: TranscriptStore
) -> None:
    config = Config()
    recording = tmp_path / "output.wav"
    recording.write_bytes(wav())
    for mode in ("dictation", "note", "meeting"):
        old = SimpleNamespace(
            audio=recording, mode=mode, created_at=datetime.now().astimezone() - timedelta(days=40)
        )
        setattr(config.behavior, f"keep_{mode}_audio", True)
        setattr(config.behavior, f"{mode}_audio_retention_days", 0)
        assert move._audio_bytes(old, config.behavior) == len(wav())
        setattr(config.behavior, f"{mode}_audio_retention_days", 30)
        assert move._audio_bytes(old, config.behavior) == 0


def test_values_no_one_could_type_are_cleaned_or_left(store: TranscriptStore, tmp_path) -> None:
    root = tmp_path / "aqua"
    put(
        root / "settings.json",
        '{"dictionary": ["Bell\\u0007ows", "\\ud800Lone", "abc\\u202egnp.exe", 7, null, ["x"], "'
        + "w" * 101
        + '", "De\\u007fl"], "replacements": [{"from": "a [b]\\n= 1", "to": "quo\\"te\\\\"},'
        ' {"from": 3, "to": 4}, "text"], "history": [{"sessionId": {"a": 1}, "timestamp":'
        ' "2026-04-01T12:00:00Z", "content": "odd id"}, {"sessionId": "ok", "timestamp":'
        ' "2026-04-01T12:00:00Z", "content": "fine\\u0000 text"}, {"sessionId": "f",'
        ' "timestamp": "9999-12-31T23:59:59Z", "content": "from the future"}]}',
    )
    config = load_config()
    importers.carry("aqua", ALL, config, store, root)
    saved = load_config().replacements  # reads back, so config.toml is whole
    assert saved == {
        "Bellows": "Bellows",
        "Lone": "Lone",
        "abcgnp.exe": "abcgnp.exe",
        "Del": "Del",
        "a [b] = 1": 'quo"te\\',
    }
    assert [row["text"] for row in store.recent(10)] == ["fine text"]


@pytest.mark.parametrize("content", ["", "{", "[" * 200_000, '"text"', b"\xff\xfe\x00", "[1, 2]"])
def test_a_damaged_settings_file_is_an_error_not_a_crash(
    content, tmp_path: Path, store: TranscriptStore
) -> None:
    for key, name in (
        ("aqua", "settings.json"),
        ("handy", "settings_store.json"),
        ("superwhisper", "settings/settings.json"),
    ):
        put(tmp_path / key / name, content)
        with pytest.raises(ImportProblem, match="JSON|expected"):
            importers.preview(key, Config(), store, tmp_path / key)


def test_a_damaged_database_is_an_error_not_a_crash(tmp_path: Path, store: TranscriptStore) -> None:
    for key, name in (("voiceink", "default.store"), ("handy", "history.db")):
        put(tmp_path / key / name, b"SQLite format 3\0" + b"\x07" * 5000)
        with pytest.raises(ImportProblem, match="couldn’t be read"):
            importers.preview(key, Config(), store, tmp_path / key)


def test_files_too_large_or_not_files_are_not_read(tmp_path: Path) -> None:
    with pytest.raises(ImportProblem, match="over"):
        base.read_file(put(tmp_path / "big.json", b"x" * 2_000_001), 2_000_000)
    os.mkfifo(tmp_path / "pipe.json")
    with pytest.raises(ImportProblem, match="isn’t a file"):
        base.read_file(tmp_path / "pipe.json")


def test_a_dictionary_too_large_to_be_quick_is_cut_and_said() -> None:
    left = Left()
    settings = Settings(left)
    for number in range(base.MAX_DICTIONARY + 5):
        settings.word(f"word{number}")
    assert len(settings.words) == base.MAX_DICTIONARY
    assert left.lines() == ["5 words past the first 2,000 dictionary entries"]


# ---- what is the user's own ------------------------------------------------------------------


def test_the_users_own_entries_win_and_changed_ones_stay(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    config.replacements = {"OMW": "oh my word"}
    move.save_replacements(config.replacements)
    found = importers.preview("superwhisper", config, store, root)
    assert shown(found, "replacements")["already"] == 1

    importers.carry("superwhisper", ["words", "replacements", "modes"], config, store, root)
    assert config.replacements["OMW"] == "oh my word" and "omw" not in config.replacements

    config.replacements["kestrel works"] = "Kestrel Works Ltd"  # changed since
    del config.replacements["Ilse Brandt"]  # and removed since
    config.modes["Haiku"]["key"] = "Ctrl+Alt+H"  # and given a shortcut
    to_modes.save_modes(config.modes)
    move.save_replacements(config.replacements)
    assert not importers.carry("superwhisper", ["words", "replacements"], config, store, root)[
        "added"
    ]["words"]
    assert "Ilse Brandt" not in config.replacements

    # Saved by a command in the terminal, which the settings in use don't know of yet.
    move.save_replacements({**config.replacements, "talkie": "Talkies"}, was=config.replacements)
    out = importers.undo("superwhisper", config, store)
    assert out["kept"] == 2 and out["removed"]["settings"] == 3
    assert load_config().replacements == {
        "OMW": "oh my word",
        "kestrel works": "Kestrel Works Ltd",
        "talkie": "Talkies",
    }
    assert list(load_config().modes) == ["Haiku"]


def test_a_transcript_deleted_since_does_not_come_back(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    importers.carry("superwhisper", ["dictations"], Config(), store, root)
    gone = store.recent(10)[0]["id"]
    store.set_status(gone, "cancelled")
    store.delete_discarded(gone)
    assert shown(importers.preview("superwhisper", Config(), store, root), "dictations") == {
        **shown(importers.preview("superwhisper", Config(), store, root), "dictations"),
        "new": 0,
        "already": 2,
    }


def test_an_import_that_fails_can_be_run_again_or_undone(
    tmp_path: Path, store: TranscriptStore, monkeypatch
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    kinds = ["words", "dictations", "meetings"]

    def fail(*_args, **_was) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(move, "save_replacements", fail)
        with pytest.raises(OSError, match="disk full"):
            importers.carry("superwhisper", kinds, config, store, root)
    assert config.replacements == {} and store.recent(9) == []
    with pytest.raises(ImportProblem, match="Nothing from"):
        importers.undo("superwhisper", config, store)

    with monkeypatch.context() as patch:  # the words are in, and the snippet is not
        patch.setattr(move, "save_snippets", fail)
        with pytest.raises(OSError, match="disk full"):
            importers.carry("superwhisper", ["words", "snippets"], config, store, root)
    assert shown(importers.preview("superwhisper", config, store, root), "snippets")["new"] == 1
    assert importers.undo("superwhisper", config, store)["removed"]["settings"] == 2

    save_many = store.save_many
    with monkeypatch.context() as patch:  # the words are in, and one transcript of three
        patch.setattr(store, "save_many", lambda items: save_many(items[:1]) and fail())
        with pytest.raises(OSError, match="disk full"):
            importers.carry("superwhisper", kinds, config, store, root)
    assert len(store.recent(9)) == 1

    # Run again, it brings what was missed, and only that.
    done = importers.carry("superwhisper", kinds, config, store, root)
    assert done["added"]["dictations"] + done["added"]["meetings"] == 2
    assert done["added"]["words"] == 0 and len(store.recent(9)) == 3
    assert importers.undo("superwhisper", config, store)["removed"] == {"history": 3, "settings": 2}
    assert load_config().replacements == {}


def _file(store: TranscriptStore, row: int) -> None:
    store.move_to_folder([row], int(store.create_folder("Crates")["id"]))


WORK = {
    "corrected": lambda store, row: store.update_text(row, "Tell Ilse the crates are late."),
    "titled": lambda store, row: store.update_metadata(row, {"title": "Crates"}),
    "untitled": lambda store, row: store.update_metadata(row, {}, drop=("title",)),
    "filed in a folder": _file,
    "given notes": lambda store, row: store.update_metadata(row, {"notes": "Ring back."}),
    "written up": lambda store, row: store.update_metadata(row, {"summary": "Crates are late."}),
    "made private": lambda store, row: store.update_metadata(row, {"private": True}),
    "talked about": lambda store, row: store.update_metadata(row, {"chat_thread": "a1"}),
    "sent on": lambda store, row: store.update_metadata_entry(row, "sends", "x", {"at": "now"}),
    "speakers named": lambda store, row: store.update_metadata(row, {"speakers": {"1": "Ilse"}}),
    "changed in a way of a later Talkies": lambda store, row: store.update_metadata(row, {"z": 1}),
    "worked on, then discarded": lambda store, row: (
        store.update_text(row, "Mine."),
        store.set_status(row, "cancelled"),
    ),
}


@pytest.mark.parametrize("change", WORK)
def test_remove_keeps_a_transcript_the_user_has_worked_on(
    tmp_path: Path, store: TranscriptStore, change: str
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    kinds = ["words", "dictations", "meetings", "audio"]
    importers.carry("superwhisper", kinds, config, store, root)
    (meeting,) = [row for row in store.recent(9) if row["mode"] == "meeting"]
    assert Path(meeting["audio_path"]).is_file()
    WORK[change](store, meeting["id"])
    before = store.get(meeting["id"])
    assert move.worked_on("superwhisper", store)["worked_on"] == {"meetings": 1}

    out = importers.undo("superwhisper", config, store)
    assert out["removed"] == {"history": 2, "settings": 2}
    assert out["worked_on"] == {"meetings": 1} and out["older"] == 0
    # As it was, with its recording, and it isn't imported a second time.
    assert store.get(meeting["id"]) == before and Path(meeting["audio_path"]).is_file()
    assert shown(importers.preview("superwhisper", config, store, root), "meetings")["new"] == 0

    # The list says so from what was written down, without reading History.
    listed = {app["key"]: app for app in importers.found()}
    assert listed["superwhisper"]["worked_on"] == {"meetings": 1}
    assert listed["superwhisper"]["imported"] is None and listed["handy"]["worked_on"] == {}

    # Asked for again, Remove still leaves it; deleting it is a choice of its own.
    assert importers.undo("superwhisper", config, store)["removed"]["history"] == 0
    out = importers.undo("superwhisper", config, store, worked_on=True)
    assert out["removed"]["history"] == 1 and out["worked_on"] == {}
    assert store.get(meeting["id"]) is None and not Path(meeting["audio_path"]).exists()
    with pytest.raises(ImportProblem, match="Nothing from"):
        importers.undo("superwhisper", config, store, worked_on=True)


@pytest.mark.parametrize(
    "change",
    [
        lambda store, row: None,
        lambda store, row: store.set_status(row, "cancelled"),  # discarded, and nothing else
        lambda store, row: (
            store.update_metadata(row, {"private": True}),
            store.update_metadata(row, {"private": False}),
        ),
        lambda store, row: store.prune_audio(1),  # Talkies' own doing
    ],
    ids=["untouched", "discarded", "private and back", "audio pruned"],
)
def test_remove_takes_out_a_transcript_that_is_as_it_was_imported(
    tmp_path: Path, store: TranscriptStore, change
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    importers.carry("superwhisper", ["dictations", "audio"], config, store, root)
    for row in store.recent(9):
        change(store, row["id"])
    out = importers.undo("superwhisper", config, store)
    assert out["removed"]["history"] == 2 and out["worked_on"] == {}
    assert store.imported_rows("superwhisper") == []


def test_what_stayed_can_be_deleted_one_by_one_or_added_to_by_a_new_import(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()

    def listed() -> dict:
        return next(app for app in importers.found() if app["key"] == "superwhisper")

    for _ in range(2):
        importers.carry("superwhisper", ["words", "dictations"], config, store, root)
        assert listed()["imported"]["counts"]["words"] == 2 and listed()["worked_on"] == {}
        store.update_text(store.recent(9)[0]["id"], "Corrected.")
        assert importers.undo("superwhisper", config, store)["worked_on"] == {"dictations": 1}
        assert listed()["imported"] is None and listed()["worked_on"] == {"dictations": 1}
    (row,) = store.recent(9)
    store.set_status(row["id"], "cancelled")
    store.delete_discarded(row["id"])
    # The list is as it was then; asking to delete it counts afresh, and finds none.
    assert listed()["worked_on"] == {"dictations": 1}
    assert move.worked_on("superwhisper", store)["worked_on"] == {}
    assert listed()["worked_on"] == {} and listed()["imported"] is None


def test_a_change_made_as_remove_runs_is_kept(tmp_path: Path, store: TranscriptStore) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    importers.carry("superwhisper", ["dictations"], load_config(), store, root)
    ids = {row.id for row in store.imported_rows("superwhisper") if not row.worked_on}
    late, other = sorted(ids)
    store.update_text(late, "Corrected just now.")
    assert [row["id"] for row in store.delete_imported("superwhisper", ids)] == [other]
    assert store.get(late)["text"] == "Corrected just now."


def test_undo_leaves_another_apps_import_and_an_earlier_import_wispr(
    tmp_path: Path, store: TranscriptStore
) -> None:
    root, _open = folder_of(tmp_path, "wispr")
    other, _ = folder_of(tmp_path, "aqua")
    config = load_config()
    assert wispr.import_history(store, root / "flow.sqlite") == (1, 0)
    importers.carry("aqua", ALL, config, store, other)
    # What `talkies import-wispr --history` brought is known, and isn't brought twice.
    assert importers.carry("wispr", ALL, config, store, root)["added"]["dictations"] == 0
    out = importers.undo("wispr", config, store)
    assert out["removed"] == {"history": 0, "settings": 3} and out["older"] == 1
    assert {row["text"] for row in store.recent(10)} == {"See you at Tamsin.", "To Brightmere."}
    assert config.replacements == {"Brightmere": "Brightmere", "bright mere": "Brightmere"}


def test_only_the_chosen_kinds_come_over(tmp_path: Path, store: TranscriptStore) -> None:
    root, _ = folder_of(tmp_path, "superwhisper")
    config = load_config()
    done = importers.carry("superwhisper", ["words"], config, store, root)
    assert {kind for kind, n in done["added"].items() if n} == {"words"}
    assert store.recent(10) == [] and config.snippets == {}
    # The rest is still there to bring over later.
    later = importers.preview("superwhisper", config, store, root)
    assert shown(later, "dictations")["new"] == 2 and shown(later, "words")["already"] == 2
    for kinds in ([], ["audio"], ["scripts"]):
        with pytest.raises(ImportProblem):
            importers.carry("superwhisper", kinds, config, store, root)


def test_an_unknown_app_or_action_is_refused(store: TranscriptStore) -> None:
    for request in (
        {"action": "preview", "app": "../etc"},
        {"action": "preview", "app": "aqua", "folder": "relative"},
        {"action": "apply", "app": "aqua"},
        {"action": "erase", "app": "aqua"},
    ):
        with pytest.raises(ImportProblem):
            importers.handle(request, Config(), store)


def test_times_are_read_as_the_apps_write_them() -> None:
    utc = base.when("2026-01-02T03:04:05")
    assert utc is not None and utc.utcoffset() is not None and utc.timestamp() == 1767323045
    for same in ("2026-01-02 03:04:05.000 +00:00", "2026-01-02T05:04:05+02:00", 1767323045):
        assert base.when(same) == utc
    assert base.apple_time(1767323045 - 978307200) == utc
    for wrong in ("soon", "", None, True, float("nan"), 1e30, -5, 10**400, [], "1980-01-01"):
        assert base.when(wrong) is None
    assert base.when((utc + timedelta(days=9000)).isoformat()) is None


# ---- a dictionary in a file ------------------------------------------------------------------


def read_file(tmp_path: Path, name: str, content) -> Settings:
    return dictionary_file.read(put(tmp_path / name, content), Left())


@pytest.mark.parametrize("kind", dictionary_file.FORMATS)
def test_the_dictionary_goes_out_and_comes_back_the_same(kind: str, tmp_path: Path) -> None:
    words = {"Zetta": "Zetta", "zeta, inc": 'Zetta "Inc"', "нет": "Нет", "two lines": "a\nb"}
    snippets = {"my address": "4 Invented Row\nLane;End"}
    out = read_file(tmp_path, f"words.{kind}", dictionary_file.write(words, snippets, kind))
    assert out.words | out.replacements == words and out.snippets == snippets


def test_a_spreadsheet_works_nothing_out_in_a_dictionary_somebody_else_shared(
    tmp_path: Path,
) -> None:
    web = '=HYPERLINK("https://example.com/?"&B2,"Totals")'
    words = {"totals": web, "@ada": "Ada", "-rf": "-rf", "tick": "'", "said": "'=1", "o": "'tis"}
    snippets = {"my list": "- one\n- two", "+one": "Me too"}
    text = dictionary_file.write(words, snippets)
    cells = [cell for row in csv.reader(io.StringIO(text)) for cell in row]
    assert f"'{web}" in cells and not [cell for cell in cells if cell[:1] in tuple("=+-@")]
    out = read_file(tmp_path, "words.csv", text)
    assert out.words | out.replacements == words and out.snippets == snippets
    # Another app's file is read as it is.
    assert read_file(tmp_path, "a.csv", "heard,write\nx,'-y\n").replacements == {"x": "'-y"}


@pytest.mark.parametrize(
    ("name", "content", "words", "replacements"),
    [
        ("a.txt", "Zetta\n\nAda Quill\r\nZETTA\n", ["Zetta", "Ada Quill"], {}),
        ("a.csv", "zeta,Zetta\nAda,\n", ["Ada"], {"zeta": "Zetta"}),
        ("a.csv", "\ufefforiginal;replacement\nzeta;Zetta\n", [], {"zeta": "Zetta"}),
        ("a.csv", "Word\nZetta\n", ["Zetta"], {}),
        ("a.tsv", "with\tfrom\nZetta\tzeta\n", [], {"zeta": "Zetta"}),
        ("a.csv", "heard,write\nzeta,Zetta\n".encode("utf-16"), [], {"zeta": "Zetta"}),
        ("a.csv", "", [], {}),
        (
            "a.txt",
            "@version=Plato-UTF8\r\nMB\\\\megabyte\r\nSmith, Jones\\\\smith jones\r\nKubernetes",
            ["Kubernetes"],
            {"megabyte": "MB", "smith jones": "Smith, Jones"},
        ),
        ("a.txt", "MB\\\\megabyte\nZetta\n", ["Zetta"], {"megabyte": "MB"}),
        ("a.csv", "share,\\\\host\\docs\n", [], {"share": "\\\\host\\docs"}),
        (
            "a.txt",
            'team share,\\\\host\\docs\nold share,"\\\\host\\old"\nacme corp,Acme Corp.\n',
            [],
            {
                "team share": "\\\\host\\docs",
                "old share": "\\\\host\\old",
                "acme corp": "Acme Corp.",
            },
        ),
        ("a.txt", "share\t\\\\host\\docs\n", [], {"share": "\\\\host\\docs"}),
        (
            "a.json",
            ["Zetta", {"word": "Ada"}, ["zeta", "Zetta"]],
            ["Zetta", "Ada"],
            {"zeta": "Zetta"},
        ),
        ("a.json", {"zeta": "Zetta"}, [], {"zeta": "Zetta"}),
        (
            "a.json",
            {"vocabularyWords": [{"word": "Ada"}], "wordReplacements": {"zeta": "Zetta"}},
            ["Ada"],
            {"zeta": "Zetta"},
        ),
    ],
)
def test_dictionary_files_of_other_shapes(name, content, words, replacements, tmp_path) -> None:
    out = read_file(tmp_path, name, content)
    assert list(out.words) == words and out.replacements == replacements


@pytest.mark.parametrize(
    ("name", "content"), [("a.json", "{"), ("a.csv", b"\x80\x81"), ("a.json", "7")]
)
def test_a_file_that_is_no_dictionary_says_so(name, content, tmp_path: Path) -> None:
    with pytest.raises(ImportProblem):
        read_file(tmp_path, name, content)


def test_dictations_older_than_talkies_keeps_them_are_not_brought_in(
    store: TranscriptStore, tmp_path: Path
) -> None:
    """They come with their own dates: brought in, they were gone within the hour."""

    root, _open = folder_of(tmp_path, "wispr")
    config = Config()
    assert counts(importers.preview("wispr", config, store, root))["dictations"] == 1
    config.behavior.dictation_text_retention_days = 1
    found = importers.preview("wispr", config, store, root)
    assert not counts(found).get("dictations")
    assert any("older than Talkies keeps them" in line for line in found["left"])


@pytest.mark.parametrize("header", ["Term (required)", "TERM"])
def test_hex_vocabulary_csv_keeps_terms_and_corrects_their_spellings(
    tmp_path: Path, header: str
) -> None:
    data = (
        f"\ufeff{header},Sounds like,"
        "Long form of the term (for acronyms),Definition and context\r\n"
        'Talkies,"talk keys, talk ease, Talkies, Tawk",,a note\r\n'
        "Tawk,,,\r\n"
        '"Quill, Inc.",quill ink,,ignored\r\n'
        ",no target,,\r\n"
        "Amélie,,,\r\n"
    )
    out = read_file(tmp_path, "vocabulary.csv", data)
    assert list(out.words) == ["Talkies", "Tawk", "Quill, Inc.", "Amélie"]
    assert out.replacements == {
        "talk keys": "Talkies",
        "talk ease": "Talkies",
        "quill ink": "Quill, Inc.",
    }
    assert not out.snippets


def test_a_term_without_a_sounds_like_header_is_still_a_plain_pair(tmp_path: Path) -> None:
    out = read_file(tmp_path, "pairs.csv", "term,terminal\ntalk keys,Talkies\n")
    assert out.replacements == {"term": "terminal", "talk keys": "Talkies"}


def test_hexwords_extension_never_falls_back_to_plain_text(tmp_path: Path) -> None:
    with pytest.raises(ImportProblem):
        read_file(tmp_path, "broken.HEXWORDS", "term,whatever\n")


@pytest.mark.parametrize("name", ["names.json", "names.HEXWORDS"])
def test_hex_file_format_preserves_aliases_in_both_extensions(tmp_path: Path, name: str) -> None:
    file = {
        "format": "hex.words",
        "version": 1,
        "vocabulary": [{"term": "Amélie", "soundsLike": ["amelie"]}],
    }
    out = read_file(tmp_path, name, file)
    assert list(out.words) == ["Amélie"]
    assert out.replacements == {"amelie": "Amélie"}


def test_oversize_hex_words_file_is_refused_before_reading(tmp_path: Path) -> None:
    file = tmp_path / "large.hexwords"
    with file.open("wb") as stream:
        stream.truncate(8 * 1024 * 1024 + 1)
    with pytest.raises(ImportProblem, match="over 8 MB"):
        dictionary_file.read(file, Left())
