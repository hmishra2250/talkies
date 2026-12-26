"""`talkies doctor` and its report for support: there with damaged files and with Talkies down, and
without a word that was said or a name."""

from __future__ import annotations

import os
import platform
import sqlite3

import pytest

from talkies import build, cli, support, why_not
from talkies.config import config_dir, data_dir, ensure_user_dirs, state_dir
from talkies.store import TranscriptStore

# Each stands where somebody's words or names can be: none may be in the report.
MARKS = [f"Zebrafinch{number}" for number in range(12)]
(SAID, HEARD, TITLE, PERSON, CLIENT, WORD, MODE, FOLDER, FILE, MINE, APP, PROMPT) = MARKS

CONFIG = f"""[behavior]
your_name = "{MINE}"
separate_speakers = false
notes_model_url = "http://127.0.0.1:9/{CLIENT}"
app_aliases = "{APP} = Slack"
paste_where = "{MODE}"
[transcription]
initial_prompt = "{PROMPT}"
[replacements]
"{WORD.lower()}" = "{WORD}"
[dictionaries."{CLIENT}"]
"a" = "{WORD}"
[modes]
"{MODE}" = {{ apps = ["{APP}"] }}
"""

LOG = f"""2026-12-20 10:00:00,123 INFO talkies.daemon: Heard {SAID}
2026-12-20 10:00:01,123 ERROR talkies.daemon: Request failed: {SAID}
Traceback (most recent call last):
  File "/opt/x/talkies/daemon.py", line 2071, in _start
    self.save("{SAID}")
  File "/usr/lib/python3.12/wave.py", line 5, in open
    raise ValueError(f)
ValueError: {FILE} isn't a sound
{HEARD}: and a second line
2026-12-20 10:00:02,123 ERROR talkies.daemon: {HEARD} in a message nobody foresaw
2026-12-20 10:00:03,123 ERROR talkies.{PERSON}: {PERSON}
2026-12-20 10:00:04,123 WARNING talkies.store: {TITLE}
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "kim-the-owner"))
    for name in ("CONFIG", "STATE", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / "kim-the-owner" / name.lower()))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "kim-the-owner" / "run"))
    monkeypatch.setenv("TALKIES_LOG_DIR", str(tmp_path / "kim-the-owner" / "run" / "talkies"))
    monkeypatch.setattr(support, "JOURNAL", ("no-such-program",))
    monkeypatch.setattr("talkies.writeup.find_model", lambda *_a, **_k: None)
    ensure_user_dirs()


def planted() -> None:
    (config_dir() / "config.toml").write_text(CONFIG, encoding="utf-8")
    store = TranscriptStore()
    folder = store.create_folder(FOLDER)
    sound = data_dir() / "recordings" / f"{FILE}.wav"
    sound.parent.mkdir(parents=True)
    sound.write_bytes(b"RIFF")
    voices = {"1": {"name": PERSON}}
    row = store.save(
        mode="meeting",
        text=SAID,
        raw_text=HEARD,
        audio_path=sound,
        note_path=None,
        metadata={"title": TITLE, "voices": voices, "calendar": {"title": TITLE}},
        app_name=APP,
    )
    assert row and folder
    (config_dir().parent.parent / "run" / "talkies" / "daemon.log").write_text(LOG, "utf-8")


def spoil_settings() -> None:
    path = config_dir() / "config.toml"
    path.write_text(path.read_text("utf-8") + f'"{SAID}" = "{HEARD}\n', encoding="utf-8")


def spoil_history() -> None:
    path = state_dir() / "history.sqlite3"
    path.write_bytes(bytes(100) + path.read_bytes()[100:])


@pytest.mark.parametrize("damage", ["none", "settings", "history", "both"])
def test_the_report_has_no_word_and_no_name(tmp_path, capsys, damage) -> None:
    planted()
    why_not.note(ValueError(f"{SAID} by {PERSON}"))
    if damage in {"settings", "both"}:
        spoil_settings()
    if damage in {"history", "both"}:
        spoil_history()
    file = tmp_path / "report.txt"
    cli.main(["doctor", "--report", str(file)])
    report = file.read_text("utf-8")
    out, err = capsys.readouterr()
    assert report == out and "Read it before you send it" in err
    assert file.stat().st_mode & 0o777 == 0o600
    for mark in (*MARKS, "kim-the-owner"):
        assert mark.casefold() not in report.casefold(), mark

    assert f"Talkies {build()}" in report
    assert platform.machine() in report and "GB of memory" in report
    assert "Speech models here:" in report and "Logs: " in report
    assert "Daemon: not running" in report, report
    assert "Last start: failed (ValueError)" in report
    assert ("Settings file: fine" in report) is False  # paste_where has a value nobody knows
    assert ("can’t read line" in report) is (damage in {"settings", "both"})
    assert ("History: damaged" in report) is (damage in {"history", "both"})


def test_the_errors_are_talkies_own_words_and_where_they_happened(capsys) -> None:
    planted()
    cli.main(["doctor"])
    lines = capsys.readouterr().out.splitlines()
    errors = lines[lines.index("Last errors:") + 1 :]
    assert errors == [
        "  2026-12-20 10:00:01  daemon: Request failed: … (ValueError at daemon.py:2071 _start)",
        "  2026-12-20 10:00:02  daemon: …",
        "  2026-12-20 10:00:03  talkies: …",
    ]


def test_a_start_that_failed_before_any_line_is_there() -> None:
    log = (
        "Traceback (most recent call last):\n"
        '  File "/x/talkies/config.py", line 896, in load_config\n    raw = tomllib.load(handle)\n'
        f"tomllib.TOMLDecodeError: {SAID}\n"
    )
    (one,) = support.failures(log)
    assert one.what == "Talkies ended (tomllib.TOMLDecodeError at config.py:896 load_config)"


def test_the_same_error_again_is_there_once_and_the_last_ten_are_kept(monkeypatch) -> None:
    head = "2026-12-20 10:00:{:02d},000 ERROR talkies.daemon: Request failed: x\n"
    monkeypatch.setattr(support, "_log_texts", lambda: ["".join(map(head.format, range(30)))])
    assert list(support._errors()) == [
        "Last errors:",
        "  2026-12-20 10:00:29  daemon: Request failed: …",
    ]


def test_a_part_that_cant_be_looked_at_doesnt_keep_the_others(monkeypatch, capsys) -> None:
    def broken(*_args):
        raise RuntimeError(SAID)

    monkeypatch.setattr(support, "_models", broken)
    monkeypatch.setattr(support, "_chip", broken)
    monkeypatch.setattr(cli, "_checks", broken)
    assert cli.main(["doctor"]) == 1
    said = capsys.readouterr().out
    assert "Speech models here: couldn't be looked at (RuntimeError)" in said
    assert "The checks stopped: RuntimeError" in said and "History: none yet" in said
    assert SAID not in said


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("gemma3:12b", True),
        ("llama3.2:3b", True),
        ("qwen/qwen3-vl-30b-a3b-instruct-q4_K_M", True),
        ("gpt-oss:20b", True),
        ("mlx-community/Mistral-Small-3.2-24B-Instruct-4bit", True),
        (f"{CLIENT}-merger:7b", False),
        (f"gemma3-{CLIENT}:latest", False),
        (f"/models/{CLIENT}/gemma3.gguf", False),
    ],
)
def test_the_model_that_writes_up_is_named_only_if_anybody_may_have_it(
    monkeypatch, name, shown
) -> None:
    from talkies.config import Config
    from talkies.writeup import LocalModel

    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", name)
    monkeypatch.setattr("talkies.writeup.find_model", lambda *_a, **_k: local)
    said = name if shown else "one of your own"
    line = f"Meeting write-ups: on this computer with {said} (Ollama)"
    assert cli._write_up_line(Config()) == line


def test_a_model_that_is_refused_is_named_no_more_than_one_in_use(monkeypatch) -> None:
    from talkies.config import Config

    monkeypatch.undo()
    config = Config()
    config.behavior.notes_model = f"{CLIENT}:7b-cloud"
    line = cli._write_up_line(config)
    assert "one of your own" in line and CLIENT not in line


def test_a_report_is_never_written_over_a_file(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli, "_checks", lambda: 0)
    file = tmp_path / "mine.txt"
    file.write_text("mine")
    assert cli.main(["doctor", "--report", str(file)]) == 2
    assert file.read_text() == "mine" and "is there already" in capsys.readouterr().err


def test_looking_changes_nothing(monkeypatch) -> None:
    planted()
    monkeypatch.setattr(cli, "_checks", lambda: 0)
    spoil_history()
    before = {path: path.stat().st_mtime_ns for path in state_dir().iterdir()}
    cli.main(["doctor"])
    assert {path: path.stat().st_mtime_ns for path in state_dir().iterdir()} == before
    assert os.listdir(config_dir()) == ["config.toml"]
    with pytest.raises(sqlite3.DatabaseError):
        TranscriptStore()


@pytest.mark.parametrize(
    "lines",
    [
        f'[modes]\n"{MODE}" = 5\n',
        f'[modes."{MODE}"]\napps = 5\nformatter = "{CLIENT}"\n',
        f'[dictionaries]\n"{CLIENT}" = 5\n',
        f'[dictionaries."{CLIENT}"]\n"{WORD}" = 5\n',
        f'[replacements]\n"{WORD}" = 5\n',
        f'[snippets]\n"{WORD}" = [1]\n',
        f'"{PERSON}" = 5\n["{CLIENT}"]\na = 1\n',
        f'[behavior]\nyour_name = ["{MINE}"]\nnotes_provider = "{CLIENT}"\nformatter = "{MODE}"\n',
        f'[transcription]\nmodel = "/srv/{CLIENT}/{FILE}"\nlanguage = "{PERSON}"\n',
        f'[behavior]\nnotes_provider = "local"\nnotes_model = "{CLIENT}"\n',
        f'[behavior]\nnotes_provider = "local"\nnotes_model_url = "http://{CLIENT}.example/"\n',
        f'[modes."{MODE}"]\nx = "{SAID}\n',
        f'[modes."{MODE}"]\n[modes."{MODE}"]\n',
    ],
)
def test_no_name_from_a_settings_file_with_mistakes_in_it(capsys, lines) -> None:
    (config_dir() / "config.toml").write_text(lines, encoding="utf-8")
    cli.main(["doctor"])
    said = capsys.readouterr().out
    assert "Settings file:" in said and "Daemon: not running" in said
    told = [line for line in said.splitlines() if "zebrafinch" in line.casefold()]
    assert told == []
