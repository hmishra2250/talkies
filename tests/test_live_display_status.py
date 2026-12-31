"""The UI can keep its last stable view while a meeting saves, without widening live APIs."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import _live_meeting

from talkies import parakeet
from talkies.recording import ActiveRecording


def queue_stop(instance, monkeypatch, *, cancelled=False):
    pending = []
    monkeypatch.setattr(instance._turns, "add", lambda call: pending.append(call) or {"ok": True})
    instance.stop(cancelled=cancelled)
    return pending[0]


def test_live_display_names_the_meeting_engine_only_when_known(tmp_path: Path, monkeypatch):
    instance = _live_meeting(tmp_path, monkeypatch)
    active = instance.active
    original = active.transcriber
    try:
        instance.transcriber.config = SimpleNamespace(model="dictation-only-model")
        active.transcriber = SimpleNamespace(
            config=SimpleNamespace(model=parakeet.DEFAULT), loaded=False
        )
        view = instance.live_transcript(include_partial=True)
        assert view["speech_model"] == "Parakeet v3"
        assert view["speech_model_ready"] is False
        assert view["draft_captions"] == active.live.preview_status()["enabled"]
        assert "draft_captions" not in instance.live_transcript()
        active.transcriber.loaded = True
        assert instance.live_transcript(include_partial=True)["speech_model_ready"] is True
        assert "speech_model" not in instance.live_transcript()
        active.transcriber = SimpleNamespace()
        assert "speech_model" not in instance.live_transcript(include_partial=True)
    finally:
        active.transcriber = original
        instance.stop(cancelled=True)


def test_only_full_ui_reads_keep_the_stable_snapshot_while_finishing(tmp_path: Path, monkeypatch):
    instance = _live_meeting(tmp_path, monkeypatch)
    active = instance.active
    active.calendar = {"title": "Launch", "guests": ["Private"]}
    stable = instance.live_transcript(include_partial=True)
    finish = queue_stop(instance, monkeypatch)
    try:
        # Neither a disposed live worker nor a speaker tracker is queried while saving.
        worker, speakers = active.live, active.speakers
        active.live = active.speakers = object()
        try:
            finishing = instance.live_transcript(include_partial=True)
        finally:
            active.live, active.speakers = worker, speakers
        assert not finishing["active"] and finishing["finishing"]
        assert finishing["started_at"] == stable["started_at"]
        assert finishing["segments"] == stable["segments"]
        assert finishing["text"] == stable["text"]
        assert finishing["calendar"] == {"title": "Launch"}
        assert {"partial_segments", "brief", "notes", "draft_captions", "voice_hints"}.isdisjoint(
            finishing
        )
        for options in (
            {},
            {"include_partial": True, "since_seconds": 5},
            {"include_partial": True, "after_segment": 0},
        ):
            ordinary = instance.live_transcript(**options)
            assert not ordinary["active"] and "finishing" not in ordinary
            assert not ordinary["segments"]
    finally:
        finish()
    assert "finishing" not in instance.live_transcript(include_partial=True)


def test_a_new_recording_prevents_the_previous_finishing_view(tmp_path: Path, monkeypatch):
    instance = _live_meeting(tmp_path, monkeypatch)
    active = instance.active
    instance.live_transcript(include_partial=True)
    finish = queue_stop(instance, monkeypatch)
    try:
        instance.active = ActiveRecording("dictation", active.started_at, active.path)
        view = instance.live_transcript(include_partial=True)
        assert view["mode"] == "dictation"
        assert "finishing" not in view and not view["segments"]
    finally:
        instance.active = None
        finish()


@pytest.mark.parametrize("read_display", [False, True])
def test_cancelled_or_unobserved_meetings_have_no_finishing_snapshot(
    tmp_path: Path, monkeypatch, read_display: bool
):
    instance = _live_meeting(tmp_path, monkeypatch)
    if read_display:
        instance.live_transcript(include_partial=True)
    finish = queue_stop(instance, monkeypatch, cancelled=read_display)
    try:
        view = instance.live_transcript(include_partial=True)
        assert "finishing" not in view and not view["segments"]
    finally:
        finish()
