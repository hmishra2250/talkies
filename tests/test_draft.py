"""A draft viewer has no authority to paste, stop or switch to another recording."""

import argparse
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import cli, draft
from talkies.live import Segment
from talkies.recording import ActiveRecording


def snapshot(**changes):
    return {
        "ok": True,
        "active": True,
        "started_at": "one",
        "committed": "Hello",
        "provisional": "world",
        "paused": False,
        **changes,
    }


def test_replacement_snapshots_never_duplicate_or_follow_a_second_note(capsys):
    results = iter(
        [
            snapshot(),
            snapshot(),
            snapshot(provisional="word"),
            snapshot(started_at="two", committed="Secret next note"),
        ]
    )
    calls = []

    def request(message):
        calls.append(message)
        return next(results)

    assert draft.run(argparse.Namespace(once=False), request, wait=lambda _: None) == 0
    rows = [json.loads(s) for s in capsys.readouterr().out.splitlines()]
    assert len(rows) == 3 and rows[-1]["event"] == "ended"
    assert rows[1]["provisional"] == "word" and rows[1]["committed"] == "Hello"
    assert "Secret" not in str(rows)
    assert calls[0] == {"command": "draft_snapshot"}
    assert calls[1:] == [{"command": "draft_snapshot", "started_at": "one"}] * 3


def test_control_characters_are_escaped_and_once_never_waits(capsys):
    def unexpected(_):
        pytest.fail("Once should not wait")

    assert (
        draft.run(
            argparse.Namespace(once=True), lambda _: snapshot(committed="\x1b[2J"), wait=unexpected
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "\x1b" not in output and "\\u001b" in output


def test_cancel_closes_view_without_sending_any_stop_or_cancel(capsys):
    calls = []

    def request(message):
        calls.append(message)
        return snapshot()

    def interrupt(_):
        raise KeyboardInterrupt

    assert draft.run(argparse.Namespace(once=False), request, wait=interrupt) == 130
    assert calls == [{"command": "draft_snapshot"}]
    assert "keeps recording" in capsys.readouterr().err


def test_request_error_does_not_print_or_recover_old_text(capsys):
    results = iter([snapshot(), {"ok": False, "error": "Disconnected"}])
    assert (
        draft.run(argparse.Namespace(once=False), lambda _: next(results), wait=lambda _: None) == 1
    )
    output = capsys.readouterr()
    assert len(output.out.splitlines()) == 1 and "Disconnected" in output.err


def test_no_note_does_not_start_recording(capsys):
    calls = []

    def request(message):
        calls.append(message)
        return {"ok": True, "active": False}

    assert draft.run(argparse.Namespace(once=False), request) == 1
    assert calls == [{"command": "draft_snapshot"}]
    assert "talkies note" in capsys.readouterr().err


def test_snapshot_only_leases_a_note_and_keeps_provisional_separate(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    read = []
    final = [Segment(0, 1, "Committed.")]
    partial = [Segment(1, 2, "maybe this")]
    live = SimpleNamespace(display_segments=lambda: (read.append(True) or final, partial))
    active = ActiveRecording(
        mode="note", started_at=datetime.now().astimezone(), path=tmp_path / "note.wav", live=live
    )
    instance.active = active
    result = instance.handle({"command": "draft_snapshot"})
    assert result["committed"] == "Committed." and result["provisional"] == "maybe this"
    assert final[0].text == "Committed." and instance.active is active
    assert instance.handle({"command": "draft_snapshot", "started_at": "earlier"}) == {
        "ok": True,
        "active": False,
    }
    assert len(read) == 1
    for mode in ["dictation", "command", "meeting"]:
        active.mode = mode
        assert instance.handle({"command": "draft_snapshot"}) == {"ok": True, "active": False}
    assert len(read) == 1
    instance.active = None


def test_cli_draft_never_sets_up_or_starts_a_daemon(monkeypatch, capsys):
    def unexpected(*_, **__):
        pytest.fail("Read-only draft must not set up or start Talkies")

    monkeypatch.setattr(cli, "_first_run", unexpected)
    monkeypatch.setattr(cli, "_start_daemon", unexpected)
    monkeypatch.setattr(cli, "ask_running", lambda _: {"ok": True, "active": False})
    assert cli.only_reads(cli.build_parser().parse_args(["draft"]))
    assert cli.main(["draft", "--once"]) == 1


def test_note_preview_is_display_only_before_its_final_chunk(tmp_path, monkeypatch):
    import wave

    import numpy as np

    from talkies.live import LiveTranscript

    instance = service(tmp_path, monkeypatch)
    path = tmp_path / "draft.wav"
    with wave.open(str(path), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
    calls = []
    engine = SimpleNamespace(
        transcribe_samples=lambda audio: (
            calls.append(len(audio)) or [(0, len(audio) / 16000, "provisional words")]
        )
    )
    monkeypatch.setattr(LiveTranscript, "start", lambda _self: None)
    live = instance._transcribe_live("note", path, engine)
    audio = (np.sin(np.arange(16000) * 0.08) * 4000).astype("<i2").tobytes()
    with path.open("ab") as target:
        target.write(audio)
    live.step()
    assert calls == []
    live.display_segments()
    live.step()
    assert calls and [s.text for s in live.preview_segments()] == ["provisional words"]
    assert live.segments() == [] and live.text == ""
    live.cancel()
