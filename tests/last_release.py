"""The history and settings of the last release, for test_last_release.py.

tests/fixtures/release-0.2.1 was written by 0.2.1's own code (main at 0386fdb8) with this file, from
invented words.
For the next release, in a folder with its code in RELEASE/src:

    PYTHONPATH=RELEASE/src python tests/last_release.py make FOLDER      its history and settings
    PYTHONPATH=src python tests/last_release.py newer FOLDER             this version's settings
    PYTHONPATH=RELEASE/src python tests/last_release.py change FOLDER    changed by the release
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from talkies import config, modes
from talkies.store import TranscriptStore

WHEN = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
# What this version has and 0.2.1 doesn't know.
CLIENTS = {
    "Atlas": {"atlas kit": "AtlasKit", "line “x”": 'a\\b "c"\nd'},
    "Birla": {"be la": "Birla"},
}
CLIENT_MODE = {
    "sites": ["mail.example.com"],
    "dictionaries": ["Atlas"],
    "personal_dictionary": False,
    "local_model": "qwen3:4b",
    "speech_source": "meeting",
}


def history(path: Path) -> None:
    store = TranscriptStore(path)

    def save(mode: str, text: str, **more: object) -> int:
        row = {"metadata": {}, "audio_path": None, "note_path": None, **more}
        at = WHEN + timedelta(minutes=len(store.recent(limit=50)))
        return store.save(mode=mode, text=text, created_at=at, **row)  # type: ignore[arg-type]

    first = save(
        "dictation", "Ask Kriya about it.", raw_text="um ask Kriya about it", app_name="Slack"
    )
    store.update_text(first, "Ask Priya about it.")
    save("dictation", "", status="failed", audio_path=Path("/invented/lost.wav"))
    save("note", "Naïve “quotes” and अलग words", metadata={"title": "A note", "language": "en"})
    lines = [
        {"start": 0.0, "end": 2.5, "speaker": "you", "text": "We ship on Friday."},
        {"start": 2.5, "end": 4.0, "speaker": "them", "text": "Good."},
    ]
    told = {"title": "Weekly", "segments": lines, "notes": "bring the plan"}
    told["summary"] = "## Decisions\n- Ship on Friday\n\n## Action items\n- [ ] You: tell Ana"
    meeting = save("meeting", "We ship on Friday. Good.", metadata=told, duration_seconds=4.0)
    save("meeting", "Only for us.", metadata={"title": "Pay", "private": True})
    folder = store.create_folder("Atlas", "weekly")
    store.move_to_folder([meeting], int(str(folder["id"])))
    with sqlite3.connect(path) as connection:
        connection.execute("VACUUM")


def settings(path: Path) -> None:
    path.write_text(config.DEFAULT_CONFIG, encoding="utf-8")
    config.save_replacements({"talkys": "Talkies", "line “x”": 'a\\b "c"\nd'}, path)
    config.save_snippets({"my address": "1 Invented Road\nNowhere"}, path)
    config.save_styles({"messages": "casual", "Notes": "formal"}, path)
    config.save_transforms({"Slack": "Make it friendly"}, path)
    config.save_named_transforms({"Shorter": "Make it shorter"}, {"Shorter": "Control+Alt+s"}, path)
    config.save_project_folders({"atlas": "/invented/atlas"}, path)
    config.save_background("off", path)
    config.save_setting("behavior", "never_send", True, path)
    config.save_setting("transcription", "language", "hi", path)
    config.save_setting("audio", "microphone", "Invented mic", path)
    config.save_modes(
        modes.changed({}, "Client", {"instruction": "Write as an email"}, adding=True)[0], path
    )


def newer(path: Path) -> None:
    """What only this version can set, on top of ``settings``."""

    settings(path)
    config.save_dictionaries(CLIENTS, path)
    config.save_setting("audio", "system_audio_app", "com.example.calls", path)
    kept = config.load_config(path).modes
    config.save_modes(modes.changed(kept, "Client", CLIENT_MODE)[0], path)


def change(path: Path) -> None:
    """What a person changes in Settings and Modes, with whichever version runs this."""

    now = config.load_config(path)
    config.save_setting("behavior", "paste", False, path)
    config.save_replacements({**now.replacements, "foo bar": "FooBar"}, path)
    fields = {"instruction": "Write as a short email"}
    config.save_modes(
        modes.changed(now.modes, "Client mail", fields, previous="Client")[0],
        path,
    )


if __name__ == "__main__":
    what, folder = sys.argv[1], Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    if what == "make":
        history(folder / "history.sqlite3")
        settings(folder / "config.toml")
    elif what == "newer":
        newer(folder / "config-changed-by-it.toml")
    else:
        change(folder / "config-changed-by-it.toml")
