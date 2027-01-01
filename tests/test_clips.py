"""Only the requested recording samples and transcript passage leave a meeting."""

from __future__ import annotations

import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies import cli, clips, companion, window_home
from talkies.store import TranscriptStore


@pytest.fixture
def meeting(tmp_path):
    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio = tmp_path / "meeting.wav"
    with wave.open(str(audio), "wb") as out:
        out.setparams((1, 2, 100, 0, "NONE", "not compressed"))
        out.writeframes(struct.pack("<1000h", *range(1000)))
    item = store.save(
        mode="meeting",
        text="Secret before. Agreed Friday. Secret after.",
        audio_path=audio,
        note_path=None,
        metadata={
            "notes": "Private planning",
            "summary": "Whole-call summary",
            "segments": [
                {"start": 0, "end": 2, "text": "Secret before.", "speaker": "you"},
                {
                    "start": 3,
                    "end": 5,
                    "text": "Agreed Friday.",
                    "speaker": "them",
                    "voice": "them-1",
                },
                {"start": 6, "end": 9, "text": "Secret after.", "speaker": "you"},
            ],
            "voices": {"them-1": {"name": "Asha"}},
        },
    )
    return store, item, tmp_path / "export"


def test_exports_exact_audio_and_matching_words(meeting):
    store, item, output = meeting
    clips.export(store, item, 2.5, 5.5, output)
    with wave.open(str(output / "clip.wav")) as sound:
        assert sound.getnframes() == 300
        assert struct.unpack("<300h", sound.readframes(300)) == tuple(range(250, 550))
    text = (output / "transcript.md").read_text()
    assert "[00:03] Asha: Agreed Friday." in text
    assert all(s not in text for s in ["Secret", "Private planning", "Whole-call summary"])
    assert (output / "clip.srt").read_text() == (
        "1\n00:00:00,500 --> 00:00:02,500\nAgreed Friday.\n\n"
    )
    assert output.stat().st_mode & 0o077 == 0
    assert {file.name: file.stat().st_mode & 0o777 for file in output.iterdir()} == dict.fromkeys(
        ("clip.wav", "transcript.md", "clip.srt"), 0o600
    )
    assert store.get(item)["text"] == "Secret before. Agreed Friday. Secret after."


@pytest.mark.parametrize(
    "start,end",
    [(3.1, 4.9), (9, 10), (10, 11), (-1, 4), (0, float("nan")), (0, float("inf")), (5, 3)],
)
def test_invalid_or_partial_range_creates_nothing(meeting, start, end):
    store, item, output = meeting
    with pytest.raises(clips.ClipError):
        clips.export(store, item, start, end, output)
    assert not output.exists()


def test_never_overwrites_an_existing_export(meeting):
    store, item, output = meeting
    output.mkdir()
    marker = output / "clip.wav"
    marker.write_text("Keep this")
    with pytest.raises(FileExistsError):
        clips.export(store, item, 3, 5, output)
    assert marker.read_text() == "Keep this"


def test_private_recording_needs_explicit_choice(meeting):
    store, item, output = meeting
    original = store.get(item)
    original["metadata_json"] = json.dumps(
        {**json.loads(original["metadata_json"]), "private": True}
    )

    class Private:
        def get(self, _):
            return dict(original)

    with pytest.raises(clips.ClipError, match="private"):
        clips.export(Private(), item, 3, 5, output)
    assert not output.exists()
    clips.export(Private(), item, 3, 5, output, include_private=True)
    assert (output / "clip.wav").exists()


@pytest.mark.parametrize(
    "change",
    [{"status": "discarded"}, {"audio_path": None}, {"mode": "dictation"}, {"edited_at": "today"}],
)
def test_discarded_missing_audio_and_unaligned_edits_cannot_export(meeting, change):
    store, item, output = meeting
    row = {**store.get(item), **change}

    class Changed:
        def get(self, _):
            return row

    with pytest.raises(clips.ClipError):
        clips.export(Changed(), item, 3, 5, output)
    assert not output.exists()


def test_change_during_export_removes_partial_copy(meeting):
    store, item, output = meeting
    row = store.get(item)

    class Changed:
        reads = 0

        def get(self, _):
            self.reads += 1
            return row if self.reads == 1 else {**row, "text": "A later correction"}

    with pytest.raises(clips.ClipError, match="changed"):
        clips.export(Changed(), item, 3, 5, output)
    assert not output.exists()


def test_cli_exports_without_daemon(meeting, monkeypatch, capsys):
    store, item, output = meeting
    monkeypatch.setattr(cli, "TranscriptStore", lambda: store)
    monkeypatch.setattr(cli, "_first_run", lambda *_: pytest.fail("local export needs no setup"))
    assert cli.main(["clip", str(item), str(output), "--start", "3", "--end", "5"]) == 0
    assert str(output) in capsys.readouterr().out
    assert (output / "clip.wav").exists()


def test_partial_line_never_adds_words_outside_the_audio(meeting):
    store, item, output = meeting
    clips.export(store, item, 1, 6.5, output)
    text = (output / "transcript.md").read_text()
    assert "Agreed Friday." in text
    assert "Secret" not in text
    assert "Other speech inside the audio may be absent" in text


def test_write_failure_removes_only_the_new_folder(meeting, monkeypatch):
    store, item, output = meeting
    original = clips._new

    def fail(path):
        if path.name == "clip.srt":
            raise OSError("disk full")
        return original(path)

    monkeypatch.setattr(clips, "_new", fail)
    with pytest.raises(OSError, match="disk full"):
        clips.export(store, item, 3, 5, output)
    assert not output.exists()
    assert Path(store.get(item)["audio_path"]).is_file()


def test_a_folder_that_is_there_or_a_parent_that_is_not_is_said_in_words(meeting, capsys):
    store, item, output = meeting
    output.mkdir()
    for place in (output, output.parent / "nowhere" / "clip"):
        args = cli.build_parser().parse_args(
            ["clip", str(item), str(place), "--start", "3", "--end", "5"]
        )
        assert clips.run(args, open_store=lambda: store) == 1
    assert capsys.readouterr().err.splitlines() == [
        f"talkies: There is already something at {output}. Choose a new name",
        f"talkies: There is no folder at {output.parent / 'nowhere'}",
    ]


# ---- from a meeting's page ----


@pytest.fixture
def window(meeting, tmp_path, monkeypatch):
    """The service's part, with the folder to save in."""

    store, item, _output = meeting
    for name in ("CONFIG", "STATE", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    into = tmp_path / "Downloads"
    into.mkdir()
    store.update_metadata(item, {"title": "Pilot review: Priya/Leo"})
    service = SimpleNamespace(store=store, last_clip=None)

    def ask(command, **more):
        return window_home.run(service, {"command": command, "id": item, **more})

    return ask, into, store, item


def test_the_page_cuts_a_clip_into_a_folder_of_its_own(window, monkeypatch):
    ask, into, _store, _item = window
    shown = []
    monkeypatch.setattr(companion, "show_file", shown.append)
    assert "any more" in ask("clip_show")["error"]
    about = ask("clip_look")
    assert (about["seconds"], about["bytes_a_second"], about["private"]) == (10, 200, False)
    first = ask("clip_save", start=3, end=5, folder=str(into))
    again = ask("clip_save", start=3, end=5, folder=str(into))
    assert first["name"] == "Pilot review Priya Leo, 0.03 to 0.05"
    assert again["name"] == "Pilot review Priya Leo, 0.03 to 0.05 (2)"
    for made in (first, again):
        files = {path.name for path in Path(made["folder"]).iterdir()}
        assert files == {"clip.wav", "transcript.md", "clip.srt"}
    assert ask("clip_show")["ok"]
    assert shown == [Path(again["folder"])]


def test_the_page_copies_a_private_meeting_only_when_that_is_ticked(window):
    ask, into, store, item = window
    store.update_metadata(item, {"private": True})
    assert ask("clip_look")["private"]
    refused = ask("clip_save", start=3, end=5, folder=str(into))
    assert not refused["ok"] and "private" in refused["error"]
    assert list(into.iterdir()) == []
    assert ask("clip_save", start=3, end=5, folder=str(into), private=True)["ok"]


def test_no_clip_where_there_is_no_room_or_in_talkies_own_folder(window, monkeypatch, tmp_path):
    ask, into, store, item = window
    own = tmp_path / "data" / "talkies"
    own.mkdir(parents=True)
    assert "own folder" in ask("clip_save", start=3, end=5, folder=str(own))["error"]
    assert "whole path" in ask("clip_save", start=3, end=5, folder="Downloads")["error"]
    assert "starts and ends" in ask("clip_save", start="3", end=5, folder=str(into))["error"]
    monkeypatch.setattr(clips.shutil, "disk_usage", lambda _path: SimpleNamespace(free=1_000_000))
    assert "isn’t room" in ask("clip_save", start=3, end=5, folder=str(into))["error"]
    with pytest.raises(clips.ClipError, match="room"):  # the command says so too
        clips.export(store, item, 3, 5, into / "clip")
    assert list(into.iterdir()) == []


def test_a_line_timed_a_moment_past_the_sound_is_still_in_the_clip(meeting):
    """Its end is rounded, or a model heard it to a little after the recording stopped."""

    store, item, output = meeting
    lines = [{"start": 6.004, "end": 10.3, "text": "Until Friday.", "speaker": "you"}]
    store.update_metadata(item, {"segments": lines})
    clips.export(store, item, 6.01, 10, output)
    assert "Until Friday." in (output / "transcript.md").read_text()
    assert "00:00:00,000 --> 00:00:03,990" in (output / "clip.srt").read_text()


def test_a_clip_says_when_the_meeting_began(meeting, monkeypatch):
    store, item, output = meeting
    monkeypatch.setattr("talkies.meeting_time.chosen_zone", lambda: "UTC")
    store.update_metadata(item, {"meeting_started_at": "2026-12-30T10:00:00+00:00"})
    clips.export(store, item, 2.5, 5.5, output)
    assert f"Meeting {item} · Wed 30 Dec 2026, 10:00 UTC" in (output / "transcript.md").read_text()
