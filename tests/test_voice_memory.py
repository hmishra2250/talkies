"""Turning voice memory off stops recognition and saved voiceprints, not speaker labels."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_service import _meeting_with_voices, _per_channel, service

from talkies.finishing import follow_up
from talkies.live_speakers import LiveSpeakers, carry_live_names
from talkies.recording import ActiveRecording


@pytest.mark.parametrize("method", ["_your_voice", "_your_voice_known"])
def test_memory_off_never_reads_or_enrols_the_users_voice(tmp_path, monkeypatch, method):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = False

    def unexpected(*_args, **_kwargs):
        pytest.fail("Voice memory is off")

    monkeypatch.setattr(instance.store, "voice_samples", unexpected)
    monkeypatch.setattr(instance.store, "search", unexpected)
    monkeypatch.setattr("talkies.daemon.diarize.run_enroll", unexpected)
    assert not getattr(instance, method)()


@pytest.mark.parametrize("remember", [False, True])
def test_live_speakers_use_the_users_profile_only_with_memory_on(tmp_path, monkeypatch, remember):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = remember
    sample = {"name": "You", "seconds": 40, "embedding": [1.0, 0.0], "transcript_id": 1}
    looked = []

    def samples(side):
        looked.append(side)
        return [sample] if side == "you" else []

    monkeypatch.setattr(instance.store, "voice_samples", samples)
    monkeypatch.setattr(instance, "_live_speakers_on", lambda: True)
    speakers = SimpleNamespace(you=None, start=lambda: None)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", lambda _path: speakers)
    active = SimpleNamespace(path=tmp_path / "meeting.wav", known_voices=None, speakers=None)
    instance._tell_apart_live(active)
    assert active.speakers is speakers
    assert speakers.you == ([1.0, 0.0] if remember else None)
    assert ("you" in looked) == remember


def test_forgetting_a_person_during_live_start_does_not_keep_a_stale_profile(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    meeting = _meeting_with_voices(instance)
    instance.name_voice("them-1", "Priya", meeting)
    active = SimpleNamespace(path=tmp_path / "meeting.wav", known_voices=None, speakers=None)
    instance.active = active

    def start():
        assert instance.forget_person("Priya")["people"] == []

    speakers = SimpleNamespace(you=None, start=start)
    monkeypatch.setattr(instance, "_live_speakers_on", lambda: True)
    monkeypatch.setattr("talkies.daemon.live_speakers.LiveSpeakers", lambda _path: speakers)
    instance._tell_apart_live(active)
    assert active.speakers is speakers
    assert active.known_voices == {}
    assert instance.store.voice_samples("them") == []


@pytest.mark.parametrize("remember", [False, True])
def test_saved_live_labels_keep_names_without_prints_when_memory_is_off(
    tmp_path, monkeypatch, remember
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = remember
    lines = [{"start": 0, "end": 4, "text": "Hello", "speaker": "them", "voice": "them-1"}]
    voices = {"them-1": {"name": "Priya", "seconds": 4, "embedding": [1.0, 0.0]}}
    speakers = SimpleNamespace(
        stop=lambda: None,
        seal=lambda: None,
        steps=1,
        step_seconds=0.1,
        label=lambda *_a, **_kw: (lines, voices),
    )
    active = SimpleNamespace(speakers=speakers, known_voices=None)
    kept = instance._live_voices(active, {"segments": lines})
    assert kept["segments"] == lines
    assert kept["voices"]["them-1"]["name"] == "Priya"
    assert ("embedding" in kept["voices"]["them-1"]) == remember
    assert "embedding" in voices["them-1"]  # the in-call result isn't changed


@pytest.mark.parametrize("remember", [False, True])
def test_offline_separation_saves_labels_but_no_prints_with_memory_off(
    tmp_path, monkeypatch, remember
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = remember
    meeting = _meeting_with_voices(instance)
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    found = {
        "turns": [[2, 4, 1], [4, 6, 2]],
        "voices": {
            "1": {"seconds": 40, "embedding": [1.0, 0.0]},
            "2": {"seconds": 20, "embedding": [0.0, 1.0]},
        },
    }
    assert instance._label_voices(meeting, found, None, None, time.perf_counter())["ok"]
    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["voices"]["them-1"]["name"] == "Priya"
    assert metadata["segments"][1]["voice"] == "them-1"
    assert all(("embedding" in voice) == remember for voice in metadata["voices"].values())
    assert "embedding" in found["voices"]["1"]


def test_switching_memory_off_while_learning_does_not_store_the_profile(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    audio = tmp_path / "dictation.wav"
    audio.touch()
    instance.store.save(
        mode="dictation", text="hello", audio_path=audio, note_path=None, metadata={}
    )

    def enrolled(_paths):
        instance.config.behavior.remember_voices = False
        return {"seconds": 40, "embedding": [1.0, 0.0]}

    monkeypatch.setattr("talkies.daemon.diarize.run_enroll", enrolled)
    assert instance._your_voice() is None
    assert instance.store.voice_samples("you") == []


def test_switching_off_stops_active_recognition_and_preserves_older_saved_data(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    meeting = _meeting_with_voices(instance)
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    before = instance.store.get(meeting)["metadata_json"]
    samples = instance.store.voice_samples("them")
    active = ActiveRecording("meeting", datetime.now().astimezone(), tmp_path / "live.wav")
    finishing = ActiveRecording("meeting", datetime.now().astimezone(), tmp_path / "old.wav")
    for recording in (active, finishing):
        recording.speakers = LiveSpeakers(recording.path)
        recording.speakers.you = [1.0, 0.0]
        recording.speakers.names["them-2"] = "Typed"
        recording.speakers.recognised["them-1"] = {"name": "Priya", "named_by": "voice"}
        recording.known_voices = {"priya": {"embedding": [1.0, 0.0]}}
    instance.active = active
    instance._finishing.append(finishing)
    assert instance.set_option("remember_voices", False)["ok"]
    for recording in (active, finishing):
        assert recording.known_voices is None and recording.speakers.you is None
        assert recording.speakers.named() == ["Typed"]
    assert instance.store.voice_samples("them") == samples
    assert instance.store.get(meeting)["metadata_json"] == before
    assert instance._known_voices() == {}
    instance._learn_voices(
        meeting,
        {"them-2": {"name": "New name", "embedding": [0.0, 1.0], "seconds": 60}},
        named={"them-2"},
    )
    assert instance.store.voice_samples("them") == samples


def test_voice_memory_off_keeps_manual_names_across_repeated_separation(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = False
    meeting = _meeting_with_voices(instance)
    found = {
        "turns": [[2, 4, 1], [4, 6, 2], [6, 8, 3]],
        "voices": {
            str(i): {"seconds": 20, "embedding": [float(k == i) for k in (1, 2, 3)]}
            for i in (1, 2, 3)
        },
    }
    assert instance._label_voices(meeting, found, None, None, time.perf_counter())["ok"]
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "Priya"})
    # No stored print to match against. The speaker still owns exactly the same lines.
    assert instance._label_voices(meeting, found, None, None, time.perf_counter())["ok"]
    result = json.loads(instance.store.get(meeting)["metadata_json"])
    assert result["voices"][result["segments"][1]["voice"]]["name"] == "Priya"
    assert all("embedding" not in value for value in result["voices"].values())
    assert instance.store.voice_samples("them") == []


def test_turning_memory_off_during_separation_drops_the_previously_loaded_profile(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    meeting = _meeting_with_voices(instance)
    monkeypatch.setattr(instance, "_your_voice", lambda: [1.0, 0.0])
    seen = []

    def separate(path, channels, progress):
        assert 0 in channels
        instance.set_option("remember_voices", False)
        return {i: {"turns": [], "voices": {}} for i in channels}

    def label_mic(segments, room, you, voices):
        seen.append(you)
        return segments, {}

    monkeypatch.setattr("talkies.daemon.diarize.run_channels", separate)
    monkeypatch.setattr("talkies.daemon.diarize.label_only_mic", label_mic)
    assert instance._separate_voices(meeting, tmp_path / "meeting.wav")["ok"]
    assert seen == [None]


def test_restore_without_voiceprints_never_guesses_a_split_or_enrols_a_name():
    previous = {"them-1": {"name": "Sam"}}
    old = [{"voice": "them-1", "speaker": "them", "start": 0, "end": 8}]
    new = [{"voice": "them-2", "speaker": "them", "start": 0, "end": 8}]
    voices, learn = carry_live_names(new, {"them-2": {}}, old, previous)
    assert voices["them-2"]["name"] == "Sam" and not learn
    split = [dict(new[0], end=4), dict(new[0], start=4, voice="them-3")]
    voices, learn = carry_live_names(split, {"them-2": {}, "them-3": {}}, old, previous)
    assert all(not voice.get("name") for voice in voices.values()) and not learn


@pytest.mark.parametrize("configured", [None, False, True])
def test_voice_memory_requires_an_explicit_choice_and_preserves_existing_choices(
    tmp_path, configured
):
    from talkies.config import DEFAULT_CONFIG, BehaviorConfig, load_config

    config = tmp_path / "config.toml"
    config.write_text(
        "[behavior]\n"
        + ("" if configured is None else f"remember_voices = {str(configured).lower()}\n")
    )
    assert load_config(config).behavior.remember_voices is (configured is True)
    assert BehaviorConfig().remember_voices is False
    config.write_text(DEFAULT_CONFIG)
    assert load_config(config).behavior.remember_voices is False


@pytest.mark.parametrize("remember", [False, True])
@pytest.mark.parametrize("preset", ["everything", "audio_days", "text_only"])
def test_audio_presets_preserve_the_independent_voice_memory_choice(
    tmp_path, monkeypatch, remember, preset
):
    from talkies.config import load_config

    instance = service(tmp_path, monkeypatch)
    assert instance.set_option("remember_voices", remember)["ok"]
    response = instance.handle({"command": "set_retention", "preset": preset, "days": 30})
    assert response["ok"] and response["saved"]
    assert response["retention"]["preset"] == preset
    assert response["retention"]["voices"] is remember
    assert instance.config.behavior.remember_voices is remember
    assert load_config().behavior.remember_voices is remember


def test_forgetting_the_owner_stops_relearning_and_keeps_named_people_and_meetings(
    tmp_path, monkeypatch
):
    from talkies.config import load_config

    instance = service(tmp_path, monkeypatch)
    instance.set_option("remember_voices", True)
    meeting = _meeting_with_voices(instance)
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "You"})
    metadata = instance.store.get(meeting)["metadata_json"]
    for status in ("saved", "cancelled"):
        row = instance.store.save(
            mode="dictation",
            text="hello",
            audio_path=None,
            note_path=None,
            metadata={},
            status=status,
        )
        instance.store.remember_voice(
            name="You",
            transcript_id=row,
            voice="you-self",
            seconds=40,
            embedding=[1.0, 0.0],
            source="dictation",
        )
    known = instance.people()
    assert known["your_voice"] == {"samples": 1, "seconds": 40}
    assert [p["name"] for p in known["people"]] == ["You"]
    response = instance.handle({"command": "forget_own_voice"})
    assert response["ok"] and response["forgotten"] == 2
    assert response["your_voice"] == {"samples": 0, "seconds": 0}
    assert [p["name"] for p in response["people"]] == ["You"]
    assert instance.store.get(meeting)["metadata_json"] == metadata
    assert load_config().behavior.remember_voices is False
    assert instance._your_voice() is None
    # Restoring discarded dictations cannot revive an enrollment.
    instance.store.set_status(row, "saved")
    assert instance.store.voice_samples("you") == []


def test_forgetting_own_voice_during_enrollment_drops_the_pending_result(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.set_option("remember_voices", True)
    instance.config.behavior.remember_voices = True
    audio = tmp_path / "dictation.wav"
    audio.touch()
    instance.store.save(
        mode="dictation", text="hello", audio_path=audio, note_path=None, metadata={}
    )

    def enrolled(_paths):
        assert instance.handle({"command": "forget_own_voice"})["ok"]
        return {"seconds": 40, "embedding": [1.0, 0.0]}

    monkeypatch.setattr("talkies.daemon.diarize.run_enroll", enrolled)
    assert instance._your_voice() is None
    assert instance.store.voice_samples("you") == []


def test_forgetting_a_person_named_you_preserves_the_owner_enrollment(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.set_option("remember_voices", True)
    _meeting_with_voices(instance)
    instance.handle({"command": "name_voice", "voice": "them-1", "name": "You"})
    dictation = instance.store.save(
        mode="dictation", text="hello", audio_path=None, note_path=None, metadata={}
    )
    instance.store.remember_voice(
        name="You",
        transcript_id=dictation,
        voice="you-self",
        seconds=40,
        embedding=[1.0, 0.0],
        source="dictation",
    )
    response = instance.handle({"command": "forget_person", "name": "you"})
    assert response["ok"] and response["forgotten"] == 1
    assert response["your_voice"] == {"samples": 1, "seconds": 40}
    assert response["people"] == [] and response["remember"] is True


def test_forgetting_a_person_waits_for_an_inflight_match_before_removing_samples(
    tmp_path, monkeypatch
):
    from talkies import diarize

    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    original = _meeting_with_voices(instance)
    instance.name_voice("them-1", "Priya", original)
    meeting = _meeting_with_voices(instance)
    recognised = threading.Event()
    finish_match = threading.Event()
    forget_checkpoint = threading.Event()
    forgetting = []
    lock = instance._voices_lock

    class ObservedLock:
        def __enter__(self):
            if forgetting and threading.get_ident() == forgetting[0]:
                forget_checkpoint.set()
            return lock.__enter__()

        def __exit__(self, *args):
            return lock.__exit__(*args)

    monkeypatch.setattr(instance, "_voices_lock", ObservedLock())
    recognise = diarize.recognise
    forget = instance.store.forget_person

    def recognise_after_loading(voices, known):
        assert "priya" in known
        recognised.set()
        assert finish_match.wait(5)
        return recognise(voices, known)

    def forget_samples(name):
        result = forget(name)
        forget_checkpoint.set()
        return result

    def forget_person():
        forgetting.append(threading.get_ident())
        return instance.forget_person("Priya")

    monkeypatch.setattr(diarize, "recognise", recognise_after_loading)
    monkeypatch.setattr(instance.store, "forget_person", forget_samples)
    found = {"turns": [[2, 4, 1]], "voices": {"1": {"seconds": 60, "embedding": [1.0, 0.0]}}}
    with ThreadPoolExecutor(max_workers=2) as pool:
        matching = pool.submit(
            instance._label_voices, meeting, found, None, None, time.perf_counter()
        )
        try:
            assert recognised.wait(5)
            removed = pool.submit(forget_person)
            assert forget_checkpoint.wait(5)
        finally:
            finish_match.set()
        assert matching.result(timeout=5)["ok"]
        assert removed.result(timeout=5)["ok"]

    assert instance.store.voice_samples("them") == []
    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["voices"]["them-1"]["name"] == "Priya"


def _typed_during_the_call(instance, **about) -> int:
    """A meeting just saved, its voices told apart live and "Priya" typed for the first."""

    meeting = _meeting_with_voices(instance)
    lines = [
        {"start": 0, "end": 60, "text": "Hi.", "speaker": "them", "voice": "them-1"},
        {"start": 60, "end": 120, "text": "Morning.", "speaker": "them", "voice": "them-2"},
    ]
    voices = {
        "them-1": {"name": "Priya", "seconds": 60, "embedding": [1.0, 0.0], "live": True},
        "them-2": {"name": None, "seconds": 60, "embedding": [0.0, 1.0], "live": True},
    }
    instance.store.update_metadata(meeting, {"segments": lines, "voices": voices, **about})
    return meeting


TOLD_APART = {
    "turns": [[0, 60, 1], [60, 120, 2]],
    "voices": {
        "1": {"seconds": 60, "embedding": [1.0, 0.0]},
        "2": {"seconds": 60, "embedding": [0.0, 1.0]},
    },
}


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("status", ["working", "failed"])
def test_a_person_forgotten_before_a_call_is_told_apart_is_not_learned_from_it(
    tmp_path, monkeypatch, status, known
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    if known:
        instance.name_voice("them-1", "Priya", _meeting_with_voices(instance))
    meeting = _typed_during_the_call(instance, voices_status=status)
    assert instance.forget_person(" priya ")["people"] == []
    assert instance._label_voices(meeting, TOLD_APART, None, None, time.perf_counter())["ok"]
    assert instance.store.voice_samples("them") == [] and instance.people()["people"] == []
    voices = json.loads(instance.store.get(meeting)["metadata_json"])["voices"]
    assert voices["them-1"]["name"] == "Priya"  # the meeting keeps the name
    # Named again by the user, she is known again.
    instance.name_voice("them-1", "Priya", meeting)
    assert [sample["name"] for sample in instance.store.voice_samples("them")] == ["Priya"]


def test_a_name_given_again_after_forgetting_is_learned_when_told_apart(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    meeting = _typed_during_the_call(instance)
    instance.forget_person("Priya")
    instance.name_voice("them-1", "Priya", meeting)
    assert instance._label_voices(meeting, TOLD_APART, None, None, time.perf_counter())["ok"]
    assert [sample["name"] for sample in instance.store.voice_samples("them")] == ["Priya"]


def test_a_person_forgotten_while_the_meeting_was_being_saved_is_marked_in_it(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    meeting = _typed_during_the_call(instance)
    speakers = LiveSpeakers(tmp_path / "meeting.wav")
    speakers.names["them-1"] = "Priya"
    speakers.forget("Priya")
    follow_up(
        SimpleNamespace(
            service=instance,
            mode="meeting",
            cancelled=True,
            active=SimpleNamespace(speakers=speakers),
        ),
        SimpleNamespace(path=tmp_path / "meeting.wav"),
        SimpleNamespace(text="Hi. Morning."),
        SimpleNamespace(transcript_id=meeting, separating=False, audio=tmp_path / "meeting.wav"),
        SimpleNamespace(route=None),
    )
    assert instance._label_voices(meeting, TOLD_APART, None, None, time.perf_counter())["ok"]
    assert instance.store.voice_samples("them") == []


def test_a_corrected_line_does_not_stop_its_speaker_being_recognised(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    instance.name_voice("them-1", "Priya", _meeting_with_voices(instance))
    meeting = _meeting_with_voices(instance)
    lines = [
        {"start": 0, "end": 60, "text": "Hi.", "speaker": "them", "voice": "them-1"},
        {"start": 60, "end": 120, "text": "Morning.", "speaker": "them", "voice": "them-2"},
        {"start": 120, "end": 125, "text": "Yes.", "speaker": "them", "voice": "them-1"},
    ]
    lines[2]["voice_corrected"] = True
    voices = {
        "them-1": {"name": None, "seconds": 60, "embedding": [1.0, 0.0]},
        "them-2": {"name": None, "seconds": 60, "embedding": [0.0, 1.0]},
    }
    instance.store.update_metadata(meeting, {"segments": lines, "voices": voices})
    assert instance._label_voices(meeting, TOLD_APART, None, None, time.perf_counter())["ok"]
    after = json.loads(instance.store.get(meeting)["metadata_json"])
    assert [line["voice"] for line in after["segments"]] == ["them-1", "them-2", "them-1"]
    assert after["voices"]["them-1"]["name"] == "Priya"
    assert after["voices"]["them-1"]["named_by"] == "voice"


def test_a_corrected_line_does_not_teach_one_persons_voice_as_anothers(tmp_path, monkeypatch):
    """Told apart again, only Bob is heard, and his print is like Priya's short one."""

    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = True
    voices = {
        "them-1": {"name": None, "seconds": 300, "embedding": [1.0, 0.0]},
        "them-2": {"name": None, "seconds": 35, "embedding": [0.85, 0.527]},
    }
    said = [("them-1", 0), ("them-2", 100), ("them-1", 110)]
    meeting = instance.store.save(
        mode="meeting",
        text="Words here. Words here. Words here.",
        audio_path=None,
        note_path=None,
        metadata={
            "segments": [
                {"start": at, "end": at + 9, "text": "Words here.", "speaker": "them"}
                | {"voice": voice}
                | ({"voice_corrected": True} if voice == "them-2" else {})
                for voice, at in said
            ],
            "voices": voices,
        },
    )
    instance.name_voice("them-1", "Bob", meeting)
    instance.name_voice("them-2", "Priya", meeting)
    found = {
        "turns": [[0, 120, 1]],
        "voices": {"1": {"seconds": 310, "embedding": [1.0, 0.0]}},
    }
    assert instance._label_voices(meeting, found, None, None, time.perf_counter())["ok"]
    saved = json.loads(instance.store.get(meeting)["metadata_json"])
    names = [saved["voices"][line["voice"]]["name"] for line in saved["segments"]]
    assert names == ["Bob", "Priya", "Bob"]
    learned = {one["name"]: one["embedding"] for one in instance.store.voice_samples("them")}
    assert learned["Bob"] == pytest.approx([1.0, 0.0])
    assert learned["Priya"] == pytest.approx([0.85, 0.527])


@pytest.mark.parametrize("remember", [True, False])
def test_a_person_named_in_one_file_is_known_in_the_next(tmp_path, monkeypatch, remember):
    """README.md says so, for those who turned voice memory on."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.remember_voices = remember
    monkeypatch.setattr("talkies.daemon.diarize.available", lambda **_: True)
    heard = {}
    monkeypatch.setattr(
        "talkies.daemon.diarize.run_channels", _per_channel(lambda _path, *, channel: heard)
    )

    def add(embedding):
        line = {"start": 4.0, "end": 7.0, "text": "Morning.", "speaker": None}
        number = instance.store.save(
            mode="meeting",
            text="Morning.",
            audio_path=None,
            note_path=None,
            metadata={"file": {"name": "site.m4a", "bytes": 9}, "segments": [line]},
        )
        voice = {"seconds": 90.0, "embedding": embedding}
        heard.update(turns=[[4.0, 7.0, 1]], voices={"1": voice})
        instance._separate_voices(number, tmp_path / "x.wav")
        return number

    first = add([1.0, 0.0, 0.0])
    name = {"command": "name_voice", "transcript_id": first, "voice": "them-1", "name": "Priya"}
    assert instance.handle(name)["ok"]
    metadata = json.loads(instance.store.get(add([0.96, 0.28, 0.0]))["metadata_json"])
    assert (metadata["voices"]["them-1"].get("name") == "Priya") is remember
