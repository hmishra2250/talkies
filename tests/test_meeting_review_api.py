"""Passage review crosses HTTP, the saved meeting and undo without restoring stale words."""

from __future__ import annotations

import json
import wave
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import numpy as np
import pytest
from test_dashboard import TOKEN, _read_json, _send_json
from test_redaction import apply as redact
from test_redaction import preview as redaction_preview
from test_service import service

from talkies.dashboard import start_dashboard

FIRST = "We should review the draft."
ORIGINAL = "The launch is on Mondey."
LAST = "I will send the notes."
CORRECTED = "The launch is on Monday, after the final review."


@pytest.fixture
def review_api(tmp_path: Path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    calls = []

    class Engine:
        loaded = True
        backend = "test/cpu"

        def transcribe_samples(self, samples):
            calls.append(("current", samples.copy()))
            return [(0.0, len(samples) / 16000, CORRECTED)]

    def large(samples, config, **_kwargs):
        calls.append(("large", samples.copy()))
        return {
            "text": CORRECTED,
            "model": "cohere-transcribe-2.0-4bit",
            "requested_model": "cohere-transcribe-2.0-4bit",
            "backend": "test/cpu",
            "fallback_used": False,
        }

    monkeypatch.setattr(instance, "_engine_for", lambda _row: (Engine(), ""))
    monkeypatch.setattr("talkies.meeting_review_model.unavailable", lambda *_a, **_k: None)
    monkeypatch.setattr("talkies.meeting_review_model.transcribe", large)
    handle = start_dashboard(instance, port=0, token=TOKEN)
    api = SimpleNamespace(instance=instance, calls=calls, root=handle.url, directory=tmp_path)
    try:
        yield api
    finally:
        handle.shutdown()


def _save(api, *, audio=True, segments=None):
    recording = api.directory / "meeting.wav"
    if audio:
        with wave.open(str(recording), "wb") as sound:
            sound.setnchannels(1)
            sound.setsampwidth(2)
            sound.setframerate(16000)
            sound.writeframes(np.tile(np.array([900, -900], dtype="<i2"), 32000).tobytes())
    if segments is None:
        segments = [
            {"start": 0, "end": 1, "text": FIRST, "speaker": "you"},
            {
                "start": 1,
                "end": 2,
                "text": ORIGINAL,
                "speaker": "them",
                "voice": "them-1",
            },
            {
                "start": 2,
                "end": 3,
                "text": LAST,
                "speaker": "them",
                "voice": "them-2",
            },
        ]
    return api.instance.store.save(
        mode="meeting",
        text=" ".join(segment["text"] for segment in segments),
        audio_path=recording if audio else None,
        note_path=None,
        status="saved",
        duration_seconds=4,
        metadata={
            "model": "test-current",
            "private": True,
            "segments": segments,
            "voices": {
                "them-1": {"name": "Ana", "seconds": 1},
                "them-2": {"name": "Bo", "seconds": 1},
            },
        },
    )


def _item(api, item_id):
    return _read_json(f"{api.root}api/transcripts/{item_id}")["item"]


def _post(api, item_id, **payload):
    return _send_json(f"{api.root}api/transcripts/{item_id}/meeting-review", "POST", payload)


def _options(api, item_id):
    return _post(api, item_id, do="options", shown=_item(api, item_id)["shown"], index=1)


def _from_options(api, item_id, options, **payload):
    return _post(
        api,
        item_id,
        shown=options["shown"],
        index=options["index"],
        review=options["review"],
        **payload,
    )


def _refused(operation):
    with pytest.raises(HTTPError) as refused:
        operation()
    assert refused.value.code in {400, 409}
    assert json.loads(refused.value.read())["ok"] is False


def test_options_describe_one_timed_passage_without_loading_or_saving(review_api):
    api = review_api
    item_id = _save(api)
    before = api.instance.store.get(item_id)
    options = _options(api, item_id)

    assert options["ok"] is True
    assert (options["index"], options["original"], options["start"], options["end"]) == (
        1,
        ORIGINAL,
        1,
        2,
    )
    assert options["shown"] == _item(api, item_id)["shown"]
    assert isinstance(options["review"], str) and options["review"]
    models = {model["value"]: model for model in options["models"]}
    assert {"current", "large"} <= models.keys()
    assert models["current"]["available"] and models["large"]["available"]
    assert options["voice"] == "them-1"
    assert {voice["value"] for voice in options["voices"]} >= {"them-1", "them-2"}
    assert api.calls == []
    assert api.instance.store.get(item_id) == before


@pytest.mark.parametrize("model", ["current", "large"])
def test_local_suggestion_does_not_overwrite_the_saved_meeting(review_api, model):
    api = review_api
    item_id = _save(api)
    before = api.instance.store.get(item_id)
    options = _options(api, item_id)

    proposal = _from_options(api, item_id, options, do="suggest", model=model)

    assert proposal["ok"] is True and proposal["text"] == CORRECTED
    assert isinstance(proposal["model"], str) and proposal["model"]
    assert len(api.calls) == 1 and api.calls[0][0] == model
    samples = api.calls[0][1]
    assert samples.dtype == np.float32 and samples.ndim == 1 and len(samples) > 0
    assert len(samples) < 4 * 16000  # selected passage, not the complete meeting
    assert api.instance.store.get(item_id) == before


@pytest.mark.parametrize("model", ["current", "large"])
def test_stereo_review_hears_only_the_selected_speakers_recording_side(review_api, model):
    api = review_api
    item_id = _save(api)
    left = np.tile(np.array([1000, -1000], dtype="<i2"), 32000)
    right = np.tile(np.array([3000, -3000], dtype="<i2"), 32000)
    with wave.open(str(api.directory / "meeting.wav"), "wb") as sound:
        sound.setnchannels(2)
        sound.setsampwidth(2)
        sound.setframerate(16000)
        sound.writeframes(np.column_stack((left, right)).tobytes())

    _from_options(api, item_id, _options(api, item_id), do="suggest", model=model)

    assert len(api.calls) == 1
    np.testing.assert_array_equal(api.calls[0][1], right[16000:32000].astype(np.float32) / 32768)


def test_join_suggests_only_punctuation_then_requires_confirmation(review_api, monkeypatch):
    api = review_api
    segments = [
        {"start": 0, "end": 1, "text": FIRST, "speaker": "you"},
        {
            "start": 1,
            "end": 2,
            "text": "We need the report.",
            "speaker": "them",
            "voice": "them-1",
        },
        {
            "start": 2,
            "end": 3,
            "text": "To finish this today.",
            "speaker": "them",
            "voice": "them-1",
        },
    ]
    item_id = _save(api, segments=segments)
    before = api.instance.store.get(item_id)

    class JoinedEngine:
        backend = "test/cpu"

        def transcribe_samples(self, samples):
            api.calls.append(("join", samples.copy()))
            # Extra decoder words cannot leak into either saved line.
            return [
                (0, 2, "Unrelated words. We need the report to finish this today. Extra words.")
            ]

    monkeypatch.setattr(api.instance, "_engine_for", lambda _row: (JoinedEngine(), ""))
    options = _options(api, item_id)
    assert any(model["value"] == "join" and model["available"] for model in options["models"])

    proposal = _from_options(api, item_id, options, do="suggest", model="join")

    assert proposal["text"] == "We need the report"
    assert proposal["notice"]
    assert api.instance.store.get(item_id) == before
    assert len(api.calls) == 1 and len(api.calls[0][1]) == 2 * 16000
    corrected = _from_options(api, item_id, options, do="apply", text=proposal["text"])["item"]
    assert corrected["metadata"]["segments"] == [
        segments[0],
        {**segments[1], "text": "We need the report"},
        segments[2],
    ]
    assert corrected["text"] == f"{FIRST} We need the report To finish this today."


def test_apply_changes_only_the_selected_passage_and_undo_restores_it(review_api):
    api = review_api
    item_id = _save(api)
    before = api.instance.store.get(item_id)
    original_metadata = json.loads(before["metadata_json"])

    applied = _from_options(api, item_id, _options(api, item_id), do="apply", text=CORRECTED)[
        "item"
    ]

    assert applied["text"] == " ".join((FIRST, CORRECTED, LAST))
    assert applied["edited"] is True
    segments = applied["metadata"]["segments"]
    assert segments[0] == original_metadata["segments"][0]
    assert segments[2] == original_metadata["segments"][2]
    assert segments[1] == {**original_metadata["segments"][1], "text": CORRECTED}
    assert api.instance.store.get(item_id)["audio_path"] == before["audio_path"]
    assert api.calls == []

    restored = _send_json(f"{api.root}api/undo", "POST", {"key": applied["undo"]})["item"]
    assert restored["text"] == before["text"]
    assert restored["metadata"]["segments"] == original_metadata["segments"]
    assert restored["edited"] is False
    again = _send_json(f"{api.root}api/undo", "POST", {"key": restored["undo"]})["item"]
    assert again["text"] == applied["text"]
    assert again["metadata"]["segments"] == applied["metadata"]["segments"]


def test_speaker_only_correction_can_be_undone_without_changing_words(review_api):
    api = review_api
    item_id = _save(api)
    before = _item(api, item_id)

    applied = _from_options(
        api, item_id, _options(api, item_id), do="apply", text=ORIGINAL, voice="them-2"
    )["item"]

    assert applied["text"] == before["text"]
    assert applied["metadata"]["segments"][1]["voice"] == "them-2"
    assert applied["metadata"]["segments"][1]["speaker"] == "them"
    restored = _send_json(f"{api.root}api/undo", "POST", {"key": applied["undo"]})["item"]
    assert restored["text"] == before["text"]
    assert restored["metadata"]["segments"] == before["metadata"]["segments"]


def test_manual_passage_correction_works_without_the_recording(review_api):
    api = review_api
    item_id = _save(api, audio=False)
    options = _options(api, item_id)
    models = {model["value"]: model for model in options["models"]}
    assert not models["current"]["available"] and not models["large"]["available"]

    corrected = _from_options(api, item_id, options, do="apply", text=CORRECTED)["item"]

    assert corrected["text"] == " ".join((FIRST, CORRECTED, LAST))
    assert api.instance.store.get(item_id)["audio_path"] is None
    assert api.calls == []


@pytest.mark.parametrize("operation", ["suggest", "apply"])
@pytest.mark.parametrize("change", ["text", "segments", "recording"])
def test_stale_passage_cannot_be_suggested_or_applied(review_api, change, operation):
    api = review_api
    item_id = _save(api)
    options = _options(api, item_id)
    if change == "text":
        api.instance.store.update_text(item_id, f"{FIRST} Updated elsewhere. {LAST}")
    elif change == "segments":
        metadata = json.loads(api.instance.store.get(item_id)["metadata_json"])
        segments = deepcopy(metadata["segments"])
        segments[1]["voice"] = "them-2"
        api.instance.store.update_metadata(item_id, {"segments": segments})
    else:
        with (api.directory / "meeting.wav").open("ab") as recording:
            recording.write(b"\x01\x00")
    changed = api.instance.store.get(item_id)

    _refused(
        lambda: _from_options(api, item_id, options, do=operation, model="current", text=CORRECTED)
    )

    assert api.instance.store.get(item_id) == changed
    assert api.calls == []


def test_a_known_voice_on_the_other_recording_side_cannot_be_assigned(review_api):
    api = review_api
    item_id = _save(api)
    metadata = json.loads(api.instance.store.get(item_id)["metadata_json"])
    api.instance.store.update_metadata(
        item_id, {"voices": {**metadata["voices"], "you-1": {"name": "Me", "seconds": 1}}}
    )
    options = _options(api, item_id)
    assert "you-1" not in {voice["value"] for voice in options["voices"]}
    before = api.instance.store.get(item_id)

    _refused(lambda: _from_options(api, item_id, options, do="apply", text=ORIGINAL, voice="you-1"))

    assert api.instance.store.get(item_id) == before


def test_passage_token_cannot_be_reused_for_an_identical_other_meeting(review_api):
    api = review_api
    first, second = _save(api), _save(api)
    options = _options(api, first)
    second_options = _options(api, second)
    before = api.instance.store.get(second)

    _refused(
        lambda: _from_options(
            api,
            second,
            {**second_options, "review": options["review"]},
            do="apply",
            text=CORRECTED,
        )
    )

    assert api.instance.store.get(second) == before
    assert api.calls == []


@pytest.mark.parametrize("operation", ["suggest", "apply"])
def test_redaction_invalidates_open_review_and_never_restores_removed_words(review_api, operation):
    api = review_api
    item_id = _save(api)
    options = _options(api, item_id)
    preview = redaction_preview(api.instance, item_id, phrase="Mondey")
    assert redact(api.instance, item_id, preview, phrase="Mondey")["redacted"]
    redacted = api.instance.store.get(item_id)
    assert "Mondey" not in redacted["text"]

    _refused(
        lambda: _from_options(api, item_id, options, do=operation, model="current", text=ORIGINAL)
    )

    assert api.instance.store.get(item_id) == redacted
    assert api.calls == []


def test_undo_of_an_applied_review_cannot_restore_a_later_redaction(review_api):
    api = review_api
    item_id = _save(api)
    applied = _from_options(api, item_id, _options(api, item_id), do="apply", text=CORRECTED)[
        "item"
    ]
    preview = redaction_preview(api.instance, item_id, phrase="Monday")
    assert redact(api.instance, item_id, preview, phrase="Monday")["redacted"]
    redacted = api.instance.store.get(item_id)

    _refused(lambda: _send_json(f"{api.root}api/undo", "POST", {"key": applied["undo"]}))

    assert api.instance.store.get(item_id) == redacted
    assert "Monday" not in _item(api, item_id)["text"]


@pytest.mark.parametrize(
    "headers", [{"X-Talkies-Token": "wrong"}, {"Origin": "https://untrusted.example"}]
)
def test_review_endpoint_rejects_an_untrusted_write_without_changing_history(review_api, headers):
    api = review_api
    item_id = _save(api)
    options = _options(api, item_id)
    before = api.instance.store.get(item_id)

    with pytest.raises(HTTPError) as refused:
        _send_json(
            f"{api.root}api/transcripts/{item_id}/meeting-review",
            "POST",
            {**options, "do": "apply", "text": CORRECTED},
            headers=headers,
        )

    assert refused.value.code == 403
    assert api.instance.store.get(item_id) == before
    assert api.calls == []
