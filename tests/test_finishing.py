"""What happens to a recording from the key's release on, step by step (finishing.py): what is
saved, pasted, said and deleted, in which order, and the ways it can end early."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from test_service import EmptyRecorder, FakeInjector, SilentTranscriber, _write_wav, service

from talkies import finishing
from talkies.cleanup import CLEANUP_SWITCHES, LEVEL_SWITCHES, CleanupProfile
from talkies.config import Config
from talkies.injector import PASTE_UNCERTAIN, InjectionError
from talkies.store import recording_sidecar


class Steps(list):
    """The side effects of stopping a recording, in order. Each says whether the service still
    held the recording as active or finishing (typed notes reach it only then)."""

    def names(self) -> list[str]:
        return [step for step, _state in self]

    def state(self, name: str) -> str:
        return next(state for step, state in self if step.startswith(name))


def _follow(instance, monkeypatch) -> Steps:
    steps = Steps()

    def add(step: str) -> None:
        taking = instance._taking_notes(lambda _recording: True)
        held = "active" if instance.active else "finishing" if taking else "let go"
        steps.append((step, held))

    def wrap(owner, name: str, label) -> None:
        real = getattr(owner, name)

        def call(*args, **kwargs):
            add(label(*args, **kwargs) if callable(label) else label)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    unlink = Path.unlink

    def deleted(path: Path, missing_ok: bool = False) -> None:
        if path.parent.name == "recordings":
            add(f"delete {path.suffix}")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", deleted)
    wrap(instance.recorder, "stop", "stop recorder")
    wrap(instance.transcriber, "transcribe", "transcribe")
    wrap(instance.store, "save", lambda **row: f"save {row['status']}")
    wrap(instance.store, "set_delivery", lambda _id, status: f"status {status}")
    wrap(instance.store, "update_metadata", lambda _id, new, **_: f"metadata {'+'.join(new)}")
    wrap(instance.injector, "inject", lambda _text, **how: f"inject submit={how['submit']}")
    wrap(instance.injector, "press_return", "press return")
    wrap(instance.shadow, "submit", "shadow")
    wrap(instance, "_watch_edits", "watch edits")
    wrap(instance, "_file_meeting", "file meeting")
    monkeypatch.setattr(
        "talkies.daemon.publish",
        lambda state: add(f"pill {state['message']}") if state.get("message") else None,
    )
    monkeypatch.setattr("talkies.daemon.notify", lambda title, *_a, **_k: add(f"notify {title}"))
    return steps


def _start(instance, mode: str = "dictation", said: str | None = None) -> Path:
    if said is not None:
        instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": mode})
    return instance.active.path


def _row(instance, transcript_id: int) -> tuple[dict, dict]:
    row = instance.store.get(transcript_id)
    return row, json.loads(row["metadata_json"])


# ---- the whole way, in order -----------------------------------------------------------------


def test_a_dictation_is_saved_then_pasted_and_its_sidecar_goes_last(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.keep_dictation_audio = False
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Mail")
    _start(instance)
    steps = _follow(instance, monkeypatch)
    assert instance.handle({"command": "stop"})["status"] == "pasted"
    assert steps.names() == [
        "stop recorder",
        "pill Transcribing",
        "notify Transcribing locally…",
        "transcribe",
        "save saved",
        "inject submit=False",
        "status pasted",
        "watch edits",
        "metadata timing",
        "shadow",
        "delete .wav",
        "delete .json",  # last: a quit before here still finds what the recording was set to
        "notify Dictation pasted",
        "pill 2 words",
    ]
    assert steps.state("stop recorder") == "active"
    assert steps.state("transcribe") == "finishing"
    assert steps.state("save") == "let go"


def test_a_note_is_saved_and_never_pasted(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    path = _start(instance, "note")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert steps.names() == [
        "stop recorder",
        "pill Transcribing",
        "notify Transcribing locally…",
        "transcribe",
        "save saved",
        "metadata timing",
        "delete .json",
        "notify Transcript saved",
        "pill Note saved",
    ]
    assert finished["status"] == "saved" and finished["audio_path"] == str(path)
    assert Path(finished["note_path"]).exists() and instance.injector.value == ""


def test_a_meeting_without_kept_audio_loses_it_once_it_is_saved(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.keep_meeting_audio = False
    path = _start(instance, "meeting")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert steps.names()[4:] == [
        "save saved",
        "file meeting",
        "metadata timing",
        "delete .wav",
        "delete .json",
        "notify Transcript saved",
        "pill Meeting saved",
    ]
    assert finished["audio_path"] is None and not path.exists()


def test_a_meeting_whose_voices_are_told_apart_keeps_its_audio_until_then(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.keep_meeting_audio = False
    monkeypatch.setattr(instance, "_can_separate_voices", lambda _segments: True)
    later: list[tuple] = []
    monkeypatch.setattr(
        instance,
        "_separate_voices_later",
        lambda key, audio, *, delete_audio: later.append((key, audio, delete_audio)),
    )
    path = _start(instance, "meeting")
    finished = instance.handle({"command": "stop"})
    assert later == [(finished["transcript_id"], path, True)]
    assert path.exists() and not recording_sidecar(path).exists()
    row, metadata = _row(instance, finished["transcript_id"])
    # The row names it, so a restart meanwhile doesn't take it for a recording never saved.
    assert row["audio_path"] is None and metadata["voices_audio"] == str(path)
    assert "voices_audio" not in finished["metadata"]


@pytest.mark.parametrize("voices", [False, True])
def test_new_meeting_analysis_is_queued_after_voice_processing_starts(
    tmp_path, monkeypatch, voices
) -> None:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(instance, "_can_separate_voices", lambda _segments: voices)
    events = []
    monkeypatch.setattr(
        instance,
        "_separate_voices_later",
        lambda key, *_args, **_kwargs: events.append(("voices", key)),
    )
    monkeypatch.setattr(
        instance,
        "_auto_analyze_meeting",
        lambda key: events.append(("analysis", key)),
        raising=False,
    )
    path = _start(instance, "meeting")
    finished = instance.handle({"command": "stop"})
    key = finished["transcript_id"]
    assert events == ([("voices", key)] if voices else []) + [("analysis", key)]
    assert not recording_sidecar(path).exists()


@pytest.mark.parametrize("mode,cancel", [("dictation", False), ("note", False), ("meeting", True)])
def test_other_recordings_and_cancelled_meetings_do_not_queue_analysis(
    tmp_path, monkeypatch, mode, cancel
) -> None:
    instance = service(tmp_path, monkeypatch)
    queued = []
    monkeypatch.setattr(instance, "_auto_analyze_meeting", queued.append, raising=False)
    _start(instance, mode)
    instance.handle({"command": "cancel" if cancel else "stop"})
    assert queued == []


def test_failed_analysis_enqueue_does_not_lose_a_saved_meeting(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)

    def fails(_key):
        raise RuntimeError("Queue unavailable")

    monkeypatch.setattr(instance, "_auto_analyze_meeting", fails, raising=False)
    _start(instance, "meeting")
    result = instance.handle({"command": "stop"})
    assert result["ok"] and result["status"] == "saved"
    assert instance.store.get(result["transcript_id"])["status"] == "saved"


def test_the_log_follows_a_dictation_without_its_words(tmp_path, monkeypatch, caplog) -> None:
    instance = service(tmp_path, monkeypatch)
    # Each logs a line of its own, sooner or later.
    instance.config.behavior.context_awareness = False
    instance.config.behavior.learn_from_edits = False
    with caplog.at_level(logging.INFO, logger="talkies.daemon"):
        _start(instance)
        caplog.clear()
        instance.handle({"command": "stop"})
    said = [record.getMessage() for record in caplog.records if record.name == "talkies.daemon"]
    begun = [
        "Capture stop requested",
        "Capture stopped",
        "Recognition finished",
        "Cleanup finished",
        "Capture saved",
        "Dictation of",
    ]
    assert [line[: len(start)] for line, start in zip(said, begun, strict=True)] == begun
    assert "audio" in said[-1] and "transcribe" in said[-1] and "paste" in said[-1]


# ---- cancelled -------------------------------------------------------------------------------


def test_a_cancelled_dictation_presses_and_pastes_nothing_and_keeps_its_audio(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    instance.config.behavior.keep_dictation_audio = False  # kept all the same: Undo needs it
    path = _start(instance, said="See you at 3. Press enter.")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "cancel"})
    assert finished["ok"] and finished["status"] == "cancelled"
    assert finished["text"] == "See you at 3." and finished["audio_path"] == str(path)
    assert steps.names()[4:] == [
        "save cancelled",
        "metadata timing",
        "delete .json",
        "notify Recording cancelled",
        "pill Cancelled",
    ]
    assert instance.injector.value == "" and instance.injector.returns == 0
    metadata = _row(instance, finished["transcript_id"])[1]
    assert "submitted" not in metadata and set(metadata["timing"]) == {
        "audio",
        "transcribe",
        "total",
    }


def test_a_cancelled_silent_dictation_is_no_failure(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SilentTranscriber()
    _start(instance)
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "cancel"})
    assert finished["ok"] and finished["status"] == "cancelled" and finished["text"] == ""
    assert steps.names()[-2:] == ["notify No speech detected", "pill Didn’t catch that"]
    assert _row(instance, finished["transcript_id"])[0]["status"] == "cancelled"


def test_a_cancelled_capture_with_no_audio_leaves_nothing(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.recorder = EmptyRecorder()
    path = _start(instance, "meeting")
    instance.active.started_at -= timedelta(seconds=60)
    instance.active.notes = "typed meanwhile"
    finished = instance.handle({"command": "cancel"})
    assert finished == {"ok": False, "error": "The recording was empty"}
    assert instance.store.search() == [] and not path.exists()
    assert not recording_sidecar(path).exists()
    assert instance.active is None and instance._finishing == []


# ---- nothing captured ------------------------------------------------------------------------


def test_a_long_dictation_with_no_audio_is_reported_in_history(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.recorder = EmptyRecorder()
    path = _start(instance)
    instance.active.started_at -= timedelta(seconds=5)
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and finished["status"] == "failed"
    assert finished["error"] == "No audio captured. Check the microphone before recording again."
    assert steps.names() == [
        "stop recorder",
        "save failed",
        "delete .json",
        "delete .wav",
        "pill No audio captured",
        "notify No audio captured",
    ]
    row, metadata = _row(instance, finished["transcript_id"])
    assert row["audio_path"] is None and not path.exists()
    assert metadata["recovery"]["reason"] == "empty_capture"


def test_a_recorder_that_will_not_stop_leaves_the_recording_active(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    path = _start(instance)
    instance.recorder.process = object()  # still running

    def stuck() -> Path:
        raise RuntimeError("the recorder did not answer")

    monkeypatch.setattr(instance.recorder, "stop", stuck)
    assert instance.handle({"command": "stop"})["ok"] is False
    assert instance.active is not None and path.exists()  # Stop can be asked for again
    assert instance.store.search() == []


# ---- nothing to paste ------------------------------------------------------------------------


@pytest.mark.parametrize("keep", [False, True])
def test_words_taken_back_leave_no_trace_unless_audio_is_kept(tmp_path, monkeypatch, keep) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.keep_dictation_audio = keep
    path = _start(instance, said="Lunch at noon. Never mind.")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert finished["ok"] and finished["status"] == "empty" and finished["text"] == ""
    assert steps.names()[4:] == [
        "save cancelled" if keep else "delete .wav",
        "delete .json",
        "pill Taken back",
    ]
    assert path.exists() is keep
    assert finished["audio_path"] == (str(path) if keep else None)
    assert (finished["transcript_id"] is not None) is keep


def test_a_note_that_takes_everything_back_is_kept_to_look_at(tmp_path, monkeypatch) -> None:
    # Only a dictation is withdrawn without a word: a note's audio stays, to transcribe again.
    instance = service(tmp_path, monkeypatch)
    path = _start(instance, "note", said="Lunch at noon. Never mind.")
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and "Cleanup returned no text" in finished["error"]
    assert path.exists()
    row, metadata = _row(instance, finished["transcript_id"])
    assert row["status"] == "failed" and row["raw_text"] == "Lunch at noon. Never mind."
    assert metadata["recovery"]["reason"] == "no_output"


def test_press_enter_alone_presses_return_and_keeps_nothing(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    instance.config.behavior.keep_dictation_audio = True  # a keypress, not something to keep
    _start(instance, said="Press enter.")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert finished["ok"] and finished["status"] == "empty"
    assert finished["metadata"]["submitted"] is True and finished["transcript_id"] is None
    assert steps.names()[4:] == [
        "delete .wav",
        "delete .json",
        "press return",
        "pill Pressed Return",
    ]

    instance.injector.focus_moved = True
    _start(instance, said="Press enter.")
    steps.clear()
    instance.handle({"command": "stop"})
    assert steps.names()[-2:] == ["press return", "pill Return not pressed"]
    assert instance.injector.returns == 1


def test_a_return_that_cannot_be_pressed_is_said_not_raised(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True

    def refuse(_target=None) -> bool:
        raise InjectionError("no access")

    monkeypatch.setattr(instance.injector, "press_return", refuse)
    _start(instance, said="Press enter.")
    steps = _follow(instance, monkeypatch)
    assert instance.handle({"command": "stop"})["ok"] is True
    assert steps.names()[-1] == "notify Couldn’t press Return"


def test_press_enter_without_pasting_presses_nothing(tmp_path, monkeypatch) -> None:
    # Copied, not pasted: there is nothing in the app to send.
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    instance.config.behavior.paste = False
    _start(instance, said="See you at 3. Press enter.")
    finished = instance.handle({"command": "stop"})
    assert finished["text"] == "See you at 3." and finished["status"] == "saved"
    assert instance.injector.submitted == 0 and instance._last_paste is None
    assert "submitted" not in _row(instance, finished["transcript_id"])[1]


# ---- the rewrite -----------------------------------------------------------------------------


def test_a_rewrite_with_no_text_keeps_the_audio_and_pastes_nothing(tmp_path, monkeypatch) -> None:
    from talkies.transforms import Rewrite

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(
        instance, "_rewrite_for_app", lambda *_a, **_k: Rewrite("  ", {"seconds": 0.1}, None)
    )
    path = _start(instance)
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and "Rewrite returned no text" in finished["error"]
    assert instance.injector.value == "" and path.exists()
    (row,) = instance.store.search()
    assert row["status"] == "failed" and row["raw_text"] == "hello new line world"


# ---- saving and pasting go wrong ---------------------------------------------------------------


def test_a_dictation_that_cannot_be_saved_is_not_pasted(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    path = _start(instance)
    save = instance.store.save

    def once(**_row):
        monkeypatch.setattr(instance.store, "save", save)
        raise RuntimeError("disk full")

    monkeypatch.setattr(instance.store, "save", once)
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and "Its sound is kept" in finished["error"]
    assert instance.injector.value == ""
    (row,) = instance.store.search()
    assert row["status"] == "failed" and row["audio_path"] == str(path) and path.exists()
    assert json.loads(row["metadata_json"])["recovery"]["reason"] == "processing_error"


def test_a_failed_paste_keeps_the_text_and_forgets_the_last_one(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    _start(instance)
    instance.handle({"command": "stop"})
    assert instance._typed is not None

    class Refusing(FakeInjector):
        def inject(self, text: str, **_kwargs) -> bool:
            raise InjectionError("no access")

    instance.injector = Refusing()
    _start(instance)
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert not finished["ok"] and finished["error"] == "no access"
    assert finished["status"] == "failed" and finished["text"] == "hello\nworld"
    assert steps.names()[4:] == [
        "save saved",
        "inject submit=False",
        "status failed",
        "notify Couldn’t paste",
        "metadata timing",
        "delete .json",
        "pill Couldn’t paste",
    ]
    assert instance._typed is None and instance._last_paste is None
    row, metadata = _row(instance, finished["transcript_id"])
    assert row["status"] == "failed" and row["text"] == "hello\nworld"
    assert set(metadata["timing"]) == {"audio", "transcribe", "paste", "total"}


def test_an_unexpected_error_after_saving_makes_no_second_row(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    path = _start(instance)

    def broken(_text: str, **_kwargs) -> bool:
        raise RuntimeError("something else")

    monkeypatch.setattr(instance.injector, "inject", broken)
    assert instance.handle({"command": "stop"}) == {"ok": False, "error": "something else"}
    (row,) = instance.store.search()
    assert row["status"] == "saved" and row["text"] == "hello\nworld" and path.exists()
    assert instance.active is None and instance._finishing == []


def test_focus_moved_before_return_is_said_and_nothing_can_be_edited(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    instance.injector.focus_moved = True
    _start(instance, said="See you at 3. Press enter.")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert steps.names()[4:] == [
        "save saved",
        "inject submit=True",
        "metadata submitted",
        "notify Return not pressed",
        "status pasted",
        "watch edits",  # still in the field, to be fixed before it is sent
        "metadata timing",
        "shadow",
        "delete .json",
        "notify Dictation pasted",
        "pill 4 words",
    ]
    assert finished["metadata"]["submitted"] is False
    assert instance._typed is None and instance._last_paste is not None


def test_a_message_sent_leaves_nothing_to_watch_or_edit(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    _start(instance, said="See you at 3. Press enter.")
    steps = _follow(instance, monkeypatch)
    finished = instance.handle({"command": "stop"})
    assert finished["metadata"]["submitted"] is True and instance.injector.submitted == 1
    assert "watch edits" not in steps.names() and instance._typed is None


def test_the_paste_is_told_where_the_dictation_began(tmp_path, monkeypatch) -> None:
    # Return goes only there. Undo goes by what is in front after the paste, and a spoken edit
    # by where the paste was really sent.
    instance = service(tmp_path, monkeypatch)
    instance.injector.pasted_into = "77"
    _start(instance)
    monkeypatch.setattr(instance.injector, "capture_target", lambda: "99")
    finished = instance.handle({"command": "stop"})
    assert instance.injector.target == "42"
    assert instance._last_paste.target == "99"
    assert instance._typed.target == "77" and instance._typed.versions == ["hello\nworld"]
    assert instance._typed.transcript_id == finished["transcript_id"]


# ---- private, notes and retention ------------------------------------------------------------


@pytest.mark.parametrize("mode", ["note", "meeting"])
def test_private_and_typed_notes_are_saved_with_the_recording(tmp_path, monkeypatch, mode) -> None:
    instance = service(tmp_path, monkeypatch)
    path = _start(instance, mode)
    instance.handle({"command": "set_private", "private": True})
    instance.handle({"command": "meeting_notes", "text": "  ask about dates  "})
    assert recording_sidecar(path).exists()
    finished = instance.handle({"command": "stop"})
    metadata = _row(instance, finished["transcript_id"])[1]
    assert metadata["private"] is True and metadata["notes"] == "ask about dates"
    assert finished["metadata"]["private"] is True
    assert not recording_sidecar(path).exists()


@pytest.mark.parametrize("mode", ["dictation", "note", "meeting"])
@pytest.mark.parametrize("keep", [True, False])
def test_each_kind_of_audio_is_kept_by_its_own_setting(tmp_path, monkeypatch, mode, keep) -> None:
    instance = service(tmp_path, monkeypatch)
    for other in ("dictation", "note", "meeting"):
        setattr(instance.config.behavior, f"keep_{other}_audio", keep == (other == mode))
    path = _start(instance, mode)
    _write_wav(path, 2)  # silent, and too long to be taken for a key touched (heard.py)
    finished = instance.handle({"command": "stop"})
    assert finished["ok"] and path.exists() is keep
    assert _row(instance, finished["transcript_id"])[0]["audio_path"] == (
        str(path) if keep else None
    )


# ---- the cleanup profile and the route ---------------------------------------------------------


def test_a_profile_follows_settings_and_the_kind_of_recording() -> None:
    config = Config()
    config.behavior.spoken_edits = True
    config.behavior.press_enter_command = True
    config.behavior.cleanup_level = "polished"
    config.replacements = {"sam": "Samira"}
    config.snippets = {"my link": "https://cal.example/me"}
    config.transforms = {"Slack": "Make it short"}
    dictation = CleanupProfile.from_config(config, "dictation")
    assert dictation.spoken_edits and dictation.press_enter_command and dictation.polish
    assert dictation.styles == config.styles and dictation.transforms == config.transforms
    note = CleanupProfile.from_config(config, "note")
    assert note.backtrack and note.spoken_commands and note.snippets == config.snippets
    meeting = CleanupProfile.from_config(config, "meeting")
    # What someone said in a meeting stays as they said it, but for fillers and spelling.
    assert meeting.remove_fillers and meeting.replacements == config.replacements
    assert not (meeting.backtrack or meeting.spoken_commands or meeting.spoken_lists)
    assert meeting.snippets == {}
    for other in (note, meeting):
        assert not (other.spoken_edits or other.press_enter_command or other.polish)
        assert other.styles is None and other.transforms == {}


def test_every_switch_a_level_sets_is_in_the_profile() -> None:
    profile = CleanupProfile()
    for switches in LEVEL_SWITCHES.values():
        chosen = replace(profile, **switches)
        assert {key: getattr(chosen, key) for key in CLEANUP_SWITCHES} == switches


def test_a_dictation_is_cleaned_as_its_profile_says_not_as_settings_do(
    tmp_path, monkeypatch
) -> None:
    # Settings has everything on; this recording's profile has it all off.
    instance = service(tmp_path, monkeypatch)
    behavior = instance.config.behavior
    behavior.press_enter_command = behavior.spoken_edits = True
    instance.config.replacements = {"sam": "Samira"}
    instance.config.snippets = {"my link": "https://cal.example/me"}
    instance.config.transforms = {"Mail": "Make it short"}
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Mail")
    exact = CleanupProfile(context_awareness=False)
    monkeypatch.setattr(CleanupProfile, "from_config", lambda _config, _mode: exact)

    def no_model(*_args, **_kwargs):
        raise AssertionError("no model is asked")

    monkeypatch.setattr("talkies.daemon.find_model", no_model)
    said = "Um, tell sam comma my link. Scratch that. Press enter."
    _start(instance, said=said)
    assert instance.handle({"command": "stop"})["text"] == said
    assert instance.injector.value == said and instance.injector.submitted == 0


@pytest.mark.parametrize(
    ("mode", "cancelled", "text", "goes"),
    [
        ("dictation", False, "hello", True),
        ("dictation", True, "hello", False),
        ("dictation", False, "", False),
        ("note", False, "hello", False),
        ("meeting", False, "hello", False),
    ],
)
def test_only_a_dictation_with_words_goes_anywhere(
    tmp_path, monkeypatch, mode, cancelled, text, goes
) -> None:
    instance = service(tmp_path, monkeypatch)
    _start(instance, mode)

    def let_go() -> finishing.Finish:
        return finishing.Finish(
            instance, instance.active, cancelled, lambda _state: None, lambda *_a, **_k: None
        )

    run = let_go()
    words = finishing.Words("hello", {}, text=text, submit=True)
    route = finishing.choose_route(run, words)
    assert route == (finishing.Route("42", paste=True, submit=True) if goes else None)
    instance.config.behavior.paste = False
    route = finishing.choose_route(let_go(), replace(words, submit=False))
    assert route == (finishing.Route("42", paste=False) if goes else None)


def test_a_paste_that_may_have_gone_elsewhere_isnt_called_pasted(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    pills: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", pills.append)

    def moved(*_args, **_kwargs):
        raise InjectionError(PASTE_UNCERTAIN)

    monkeypatch.setattr(instance.injector, "inject", moved)
    instance.handle({"command": "start", "mode": "dictation"})
    done = instance.handle({"command": "stop"})
    assert done["status"] == "failed" and pills[-1]["message"] == "Check it was pasted"
    assert instance._last_paste is None
