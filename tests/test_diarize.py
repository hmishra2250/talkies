import json
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from talkies import diarize


def test_padding_makes_the_windows_cover_the_audio_exactly() -> None:
    # 10 s windows moving by 1 s: sherpa-onnx never pads a last window itself (#4288).
    for seconds, padded in ((0.5, 10.0), (5.0, 10.0), (10.0, 10.0), (10.25, 11.0), (23.5, 24.0)):
        samples = np.ones(int(seconds * 16000), dtype=np.float32)
        out = diarize.padded(samples)
        assert len(out) == int(padded * 16000)
        assert out[: len(samples)].sum() == len(samples) and not out[len(samples) :].any()


def _segment(start: float, end: float, speaker: str | None = "them", **extra) -> dict:
    return {"start": start, "end": end, "text": "words", "speaker": speaker, **extra}


def test_each_line_from_the_call_takes_the_voice_heard_most() -> None:
    turns = [[0.0, 4.0, 1], [4.0, 5.0, 2], [9.0, 12.0, 2]]
    segments = [
        _segment(0.5, 4.5),  # mostly voice 1
        _segment(3.9, 5.0, "you"),  # the user: the channel already says who
        _segment(7.5, 8.2),  # no overlap, voice 2 starts 0.8 s later
        _segment(14.0, 15.0),  # nothing within a second
        _segment(9.5, 11.0, voice="them-7"),  # an old voice is replaced
    ]
    voices = [s.get("voice") for s in diarize.assign(segments, turns)]
    assert voices == ["them-1", None, "them-2", None, "them-2"]
    assert segments[4]["voice"] == "them-7"  # the input is left as it was


def test_voices_are_numbered_by_first_line_and_unused_ones_dropped() -> None:
    result = {
        "turns": [[0.0, 0.3, 1], [1.0, 3.0, 2], [4.0, 6.0, 3]],
        "voices": {
            "1": {"seconds": 0.3, "embedding": None},
            "2": {"seconds": 2.0, "embedding": [0.0, 1.0]},
            "3": {"seconds": 2.0, "embedding": [1.0, 0.0]},
        },
    }
    segments = [_segment(4.2, 5.9), _segment(1.1, 2.9), _segment(4.5, 5.0, "you")]
    labelled, voices = diarize.label(segments, result)
    assert [s.get("voice") for s in labelled] == ["them-1", "them-2", None]
    assert voices == {
        "them-1": {"name": None, "seconds": 2.0, "embedding": [1.0, 0.0]},
        "them-2": {"name": None, "seconds": 2.0, "embedding": [0.0, 1.0]},
    }


def test_one_person_split_in_two_is_merged_back_by_voiceprint() -> None:
    same = np.array([0.6, 0.8, 0.0])
    close = np.array([0.8, 0.6, 0.0])  # 0.96 alike
    other = np.array([0.0, 0.0, 1.0])
    result = {
        "turns": [[0, 5, 1], [5, 6, 2], [6, 9, 3], [9, 12, 1]],
        "voices": {
            "1": {"seconds": 8.0, "embedding": same.tolist()},
            "2": {"seconds": 1.0, "embedding": other.tolist()},
            "3": {"seconds": 3.0, "embedding": close.tolist()},
        },
    }
    merged = diarize.merge_similar(result, 0.6)
    assert sorted(merged["voices"]) == ["1", "2"]
    assert [turn[2] for turn in merged["turns"]] == [1, 2, 1, 1]
    vector = np.array(merged["voices"]["1"]["embedding"])
    assert merged["voices"]["1"]["seconds"] == 11.0
    assert abs(np.linalg.norm(vector) - 1) < 1e-3 and vector[0] < vector[1]  # weighted to "same"
    assert diarize.merge_similar(result, 0.99)["voices"].keys() == result["voices"].keys()


def test_reading_one_channel_resampled_to_16_khz(tmp_path: Path) -> None:
    path = tmp_path / "call.wav"
    left = np.full(48000, 1000, dtype="<i2")
    right = np.full(48000, -16384, dtype="<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes(np.stack([left, right], 1).tobytes())
    samples = diarize.read_channel(path, 1, pad=False)
    assert len(samples) == 16000 and samples.dtype == np.float32
    assert np.allclose(samples, -0.5)
    assert np.allclose(diarize.read_channel(path, 0, pad=False), 1000 / 32768)
    whole = diarize.read_channel(path, 1)  # padded to the 10 s analysis window
    assert len(whole) == 160000 and np.allclose(whole[:16000], -0.5) and not whole[16000:].any()


def test_reading_in_blocks_keeps_every_sample(tmp_path: Path) -> None:
    path = tmp_path / "long.wav"
    ramp = (np.arange(16000 * 130) % 30000).astype("<i2")  # 2 min 10 s: three blocks
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(np.stack([np.zeros_like(ramp), ramp], 1).tobytes())
    samples = diarize.read_channel(path, 1)
    assert len(samples) == 16000 * 130
    assert np.array_equal(samples, ramp.astype(np.float32) / 32768)


def test_silence_on_the_call_needs_no_models(monkeypatch) -> None:
    monkeypatch.setattr(diarize, "model_files", pytest.fail)
    assert diarize.separate(np.zeros(16000, np.float32)) == {"turns": [], "voices": {}}


def test_run_uses_a_process_of_its_own(tmp_path: Path, monkeypatch) -> None:
    seen = []

    def fake(command, **kwargs):
        seen.append(command)
        if "--speakers" in command:
            return subprocess.CompletedProcess(command, 255, "", "loading\nsegment too short")
        return subprocess.CompletedProcess(command, 0, json.dumps({"turns": [], "voices": {}}), "")

    monkeypatch.setattr(diarize.subprocess, "run", fake)
    assert diarize.run(tmp_path / "a.wav") == {"turns": [], "voices": {}}
    # Isolated (-I): the working directory can't put other code ahead of Talkies'.
    assert seen[0][1].startswith("-I")
    assert seen[0][2:5] == ["-m", "talkies.diarize", str(tmp_path / "a.wav")]
    with pytest.raises(RuntimeError, match="segment too short"):
        diarize.run(tmp_path / "a.wav", num_speakers=3)


@pytest.mark.skipif(not diarize.available(), reason="voice models not downloaded")
def test_two_different_voices_are_told_apart() -> None:
    # Two synthetic "voices": buzzy harmonics at different pitches, taking turns.
    rate, rng = 16000, np.random.default_rng(1)

    def voice(pitch: float, seconds: float) -> np.ndarray:
        t = np.arange(int(seconds * rate)) / rate
        wobble = 1 + 0.03 * np.sin(2 * np.pi * 5 * t)
        wave_ = sum(np.sin(2 * np.pi * pitch * k * wobble * t) / k for k in range(1, 12))
        syllables = (np.sin(2 * np.pi * 4 * t) > -0.3).astype(np.float32)
        return (0.1 * wave_ * syllables + 0.002 * rng.standard_normal(len(t))).astype(np.float32)

    gap = np.zeros(rate // 2, np.float32)
    samples = np.concatenate([voice(110, 6), gap, voice(260, 6), gap, voice(110, 6)])
    result = diarize.separate(samples)
    assert result["turns"], "no speech found"
    assert all(set(v) == {"seconds", "embedding"} for v in result["voices"].values())


def test_names_carry_over_to_matching_voices_when_told_apart_again() -> None:
    previous = {
        "them-1": {"name": "Priya", "embedding": [1.0, 0.0, 0.0]},
        "them-2": {"name": "Raj", "embedding": [0.0, 1.0, 0.0]},
        "them-3": {"name": None, "embedding": [0.0, 0.0, 1.0]},
    }
    voices = {
        "them-1": {"name": None, "embedding": [0.0, 0.99, 0.141]},  # Raj, numbered first now
        "them-2": {"name": None, "embedding": [0.6, 0.0, 0.8]},  # no good match
        "them-3": {"name": None, "embedding": [0.98, 0.0, 0.199]},  # Priya
    }
    named = diarize.carry_names(voices, previous)
    assert [named[key]["name"] for key in sorted(named)] == ["Raj", None, "Priya"]
    assert diarize.carry_names(voices, None) == voices


def test_two_voices_combined_add_talk_time_and_average_by_it() -> None:
    a = {"name": "Priya", "seconds": 30.0, "embedding": [1.0, 0.0]}
    b = {"name": None, "seconds": 10.0, "embedding": [0.0, 1.0]}
    both = diarize.combined(a, b)
    assert both["name"] == "Priya" and both["seconds"] == 40.0
    assert both["embedding"][0] > both["embedding"][1] > 0
    assert diarize.combined({"seconds": None}, {"seconds": 2.0}) == {"seconds": 2.0}
    assert diarize.similarity([1.0, 0.0], None) == 0.0


def test_a_persons_voice_is_the_average_of_their_samples_weighted_by_talk_time() -> None:
    samples = [
        {"name": "Priya", "transcript_id": 1, "seconds": 600.0, "embedding": [1.0, 0.0]},
        {"name": "priya", "transcript_id": 2, "seconds": 300.0, "embedding": [0.0, 1.0]},
        {"name": "Raj", "transcript_id": 2, "seconds": 40.0, "embedding": [0.0, 1.0]},
    ]
    people = diarize.profiles(samples)
    assert sorted(people) == ["priya", "raj"]
    assert people["priya"]["name"] == "priya" and people["priya"]["meetings"] == 2
    assert people["priya"]["seconds"] == 900.0
    # 600 s counts as 300: one long meeting doesn't drown out the other.
    assert np.allclose(people["priya"]["embedding"], [2**-0.5, 2**-0.5])


def test_recognising_names_each_person_once_and_only_when_sure() -> None:
    known = {
        "priya": {"name": "Priya", "embedding": [1.0, 0.0, 0.0]},
        "raj": {"name": "Raj", "embedding": [0.0, 1.0, 0.0]},
    }
    voices = {
        "them-1": {"name": None, "seconds": 90.0, "embedding": [0.8, 0.6, 0.0]},  # Priya 0.8
        "them-2": {"name": None, "seconds": 90.0, "embedding": [0.9, 0.0, 0.436]},  # Priya 0.9
        "them-3": {"name": None, "seconds": 90.0, "embedding": [0.0, 0.6, 0.8]},  # Raj 0.6
        "them-4": {"name": None, "seconds": 30.0, "embedding": [0.0, 1.0, 0.0]},  # too short
        "them-5": {"name": "Sam", "seconds": 90.0, "embedding": [1.0, 0.0, 0.0]},  # named
    }
    out = diarize.recognise(voices, known)
    assert out["them-2"]["name"] == "Priya" and out["them-2"]["match"] == 0.9
    assert out["them-1"]["name"] is None and "suggestion" not in out["them-1"]  # Priya is taken
    assert out["them-3"]["name"] is None and out["them-3"]["suggestion"]["name"] == "Raj"
    assert out["them-4"] == voices["them-4"]
    assert out["them-5"]["name"] == "Sam"
    assert voices["them-2"]["name"] is None  # the input is left as it was
    # Someone already called Priya in this meeting isn't recognised as Priya again.
    voices["them-5"]["name"] = "priya"
    assert diarize.recognise(voices, known)["them-2"]["name"] is None


def test_a_line_with_two_voices_is_split_where_the_voice_changes() -> None:
    turns = [[0.0, 6.2, 1], [6.2, 13.0, 2]]
    text = "so we agreed on Friday right yes Friday works for the whole team"
    words = [float(i) for i in range(13)]
    segments = [
        _segment(0.0, 13.0, text=text, words=words),
        _segment(14.0, 15.0, text="ok"),  # no word times: one voice for the line
    ]
    segments[0]["text"] = text
    out = diarize.assign(segments, turns + [[14.0, 15.0, 2]])
    assert [(s["text"].split()[0], s.get("voice")) for s in out] == [
        ("so", "them-1"),
        ("yes", "them-2"),
        ("ok", "them-2"),
    ]
    assert out[1]["start"] == 6.0 and out[1]["words"][0] == 6.0


def _mic(user=(1.0, 0.0, 0.0), other=(0.0, 1.0, 0.0), other_seconds=40.0) -> dict:
    return {
        "turns": [[0.0, 30.0, 1], [30.0, 30.0 + other_seconds, 2], [80.0, 90.0, 1]],
        "voices": {
            "1": {"seconds": 40.0, "embedding": list(user)},
            "2": {"seconds": other_seconds, "embedding": list(other)},
        },
    }


def _room_segments() -> list[dict]:
    return [
        _segment(0.0, 29.0, "you", text="mine"),
        _segment(30.5, 69.0, "you", text="theirs"),
        _segment(70.0, 75.0, "them", voice="them-1", text="call"),
        _segment(81.0, 89.0, "you", text="mine again"),
    ]


def test_someone_in_the_room_is_told_apart_from_the_user_by_the_users_voice() -> None:
    you = [0.95, 0.31, 0.0]  # from dictations: like voice 1
    labelled, voices = diarize.label_room(_room_segments(), _mic(), you)
    assert [(s["text"], s.get("voice")) for s in labelled] == [
        ("mine", None),
        ("theirs", "room-1"),
        ("call", "them-1"),  # the call's voices are left alone
        ("mine again", None),
    ]
    assert voices == {"room-1": {"name": None, "seconds": 40.0, "embedding": [0.0, 1.0, 0.0]}}


def test_the_microphone_is_left_alone_unless_the_user_is_surely_there() -> None:
    segments = _room_segments()
    plain = [{k: v for k, v in s.items()} for s in segments]
    # No print of the user's voice; one that matches no one; the user alone; a short voice.
    assert diarize.label_room(segments, _mic(), None) == (plain, {})
    assert diarize.label_room(segments, _mic(), [0.0, 0.0, 1.0]) == (plain, {})
    assert diarize.label_room(segments, _mic(other=(0.9, 0.44, 0.0)), [1.0, 0.0, 0.0])[1] == {}
    assert diarize.label_room(segments, _mic(other_seconds=10.0), [1.0, 0.0, 0.0])[1] == {}
    # A room voice from an earlier run goes when it no longer stands.
    stale = [{**segments[1], "voice": "room-1"}]
    assert "voice" not in diarize.label_room(stale, _mic(), None)[0][0]


def test_learning_a_voice_runs_in_a_process_of_its_own(tmp_path: Path, monkeypatch) -> None:
    seen = []

    def fake(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(
            command, 0, json.dumps({"seconds": 42.0, "embedding": [1.0]}), ""
        )

    monkeypatch.setattr(diarize.subprocess, "run", fake)
    assert diarize.run_enroll([tmp_path / "a.wav", tmp_path / "b.wav"]) == {
        "seconds": 42.0,
        "embedding": [1.0],
    }
    assert seen[0][1].startswith("-I")
    assert seen[0][2:5] == ["-m", "talkies.diarize", "--enroll"] and seen[0][-1].endswith("b.wav")


@pytest.mark.skipif(not diarize.available(), reason="voice models not downloaded")
def test_a_voice_is_learned_from_recordings_of_it(tmp_path: Path) -> None:
    rate = 16000
    t = np.arange(rate * 4) / rate
    buzz = sum(np.sin(2 * np.pi * 140 * k * t) / k for k in range(1, 10)) * 0.1
    paths = []
    for index in range(2):
        path = tmp_path / f"d{index}.wav"
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes((buzz * 32767).astype("<i2").tobytes())
        paths.append(path)
    (tmp_path / "short.wav").write_bytes(b"")
    learned = diarize.enroll([tmp_path / "short.wav", *paths])
    assert learned["seconds"] == 8.0 and abs(np.linalg.norm(learned["embedding"]) - 1) < 1e-3


def _unit(*values: float):
    import numpy as np

    vector = np.array(values, dtype=np.float32)
    return vector / np.linalg.norm(vector)


def test_refine_folds_fragments_into_main_voices_and_keeps_a_distinct_quiet_one() -> None:
    import numpy as np

    from talkies.diarize import Turn, refine_turns

    a, b, c = _unit(1, 0, 0), _unit(0, 1, 0), _unit(0, 0, 1)
    turns = [
        Turn(0.0, 20.0, 1),  # A
        Turn(20.0, 40.0, 2),  # B
        Turn(40.0, 45.0, 3),  # a fragment of A, clustered apart
        Turn(45.0, 65.0, 1),  # A
        Turn(65.0, 85.0, 2),  # B
        Turn(85.0, 95.0, 4),  # someone else, briefly: sounds like nobody here
    ]
    prints = np.stack([a, b, _unit(0.95, 0.05, 0.05), a, b, c])
    alone = [20.0, 20.0, 5.0, 20.0, 20.0, 10.0]
    out = refine_turns(turns, prints, alone)
    assert [t.voice for t in out] == [1, 2, 1, 1, 2, 3]

    # A turn left with the wrong voice moves to the one it sounds like.
    turns = [Turn(0, 40, 1), Turn(40, 80, 2), Turn(80, 90, 1)]
    out = refine_turns(turns, np.stack([a, b, b]), [40.0, 40.0, 10.0])
    assert [t.voice for t in out] == [1, 2, 2]


def test_refine_leaves_short_calls_and_unclear_turns_alone() -> None:
    import numpy as np

    from talkies.diarize import Turn, refine_turns

    a, b = _unit(1, 0), _unit(0, 1)
    short = [Turn(0, 10, 1), Turn(10, 20, 2)]  # nobody reaches 30 s: no main voice to fold into
    assert [t.voice for t in refine_turns(short, np.stack([a, b]), [10.0, 10.0])] == [1, 2]
    # Too little heard alone to say whose: a fragment turn goes to the speaker nearest in time.
    turns = [Turn(0, 40, 1), Turn(40, 41, 3), Turn(41, 80, 2)]
    out = refine_turns(turns, np.stack([a, np.zeros(2, dtype=np.float32), b]), [40, 0.2, 39])
    assert (
        [t.voice for t in out][0] == 1
        and out[1].voice in {1, 2}
        and len({t.voice for t in out}) == 2
    )
    # Nearest in seconds, not in the list: B is one second away, A ninety.
    turns = [Turn(0, 40, 1), Turn(130, 131, 3), Turn(132, 172, 2)]
    out = refine_turns(turns, np.stack([a, np.zeros(2, dtype=np.float32), b]), [40, 0.2, 40])
    assert [t.start for t in out if t.voice == out[2].voice] == [130, 132]


def test_a_voice_that_is_two_people_at_once_goes_back_to_them():
    import numpy as np

    from talkies.diarize import dissolve_mixtures

    a, b, c = np.eye(3, dtype=np.float32)
    mix = (a + b) / np.linalg.norm(a + b)  # 0.71 like each of a and b
    result = {
        "turns": [[0, 60, 1], [60, 120, 2], [120, 180, 3], [180, 190, 4], [190, 200, 4]],
        "voices": {
            "1": {"seconds": 60.0, "embedding": a.tolist()},
            "2": {"seconds": 60.0, "embedding": b.tolist()},
            "3": {"seconds": 60.0, "embedding": c.tolist()},
            "4": {"seconds": 20.0, "embedding": mix.tolist()},
        },
    }
    prints = np.stack([a, b, c, a, np.zeros(3, dtype=np.float32)])
    out = dissolve_mixtures(result, prints, [60, 60, 60, 10, 0.1])
    assert set(out["voices"]) == {"1", "2", "3"}
    # The turn heard alone sounds like voice 1; the other goes to whichever of the two voices
    # it is made of spoke nearest in time (voice 2, 70 s before), never to voice 3.
    assert [turn[2] for turn in out["turns"]] == [1, 2, 3, 1, 2]
    assert out["voices"]["1"]["seconds"] == 70.0
    assert out["voices"]["2"]["seconds"] == 70.0


def test_mixtures_ignore_malformed_input():
    import numpy as np

    from talkies.diarize import dissolve_mixtures

    a, b, c = np.eye(3, dtype=np.float32)
    mix = (a + b) / np.linalg.norm(a + b)
    result = {
        "turns": [[0, 60, 1], [60, 120, 2], [120, 140, 4]],
        "voices": {
            "1": {"seconds": 60.0, "embedding": a.tolist()},
            "2": {"seconds": 60.0, "embedding": b.tolist()},
            "4": {"seconds": 20.0, "embedding": mix.tolist()},
            "9": {"seconds": 99.0, "embedding": c.tolist()},  # no turns left
        },
    }
    assert dissolve_mixtures(result, np.stack([a, b, mix]), [60, 60]) is result  # short
    out = dissolve_mixtures(result, np.stack([a, b, mix]), [60, 60, 0.1])
    assert [turn[2] for turn in out["turns"]] == [1, 2, 2]


def test_turns_starting_alike_keep_their_order_when_renumbered():
    from talkies.diarize import _numbered

    once = _numbered([(1.001, 12.0, 7), (1.004, 5.0, 3)])
    again = _numbered([(t.start, t.end, t.voice) for t in once])
    assert [(t.start, t.end) for t in again] == [(1.0, 12.0), (1.0, 5.0)]


def test_a_quiet_person_like_only_one_other_voice_is_kept():
    import numpy as np

    from talkies.diarize import dissolve_mixtures

    a, b, c = np.eye(3, dtype=np.float32)
    quiet = (2 * a + c) / np.linalg.norm(2 * a + c)  # 0.89 like a, 0.45 like c
    result = {
        "turns": [[0, 60, 1], [60, 120, 2], [120, 180, 3], [180, 200, 4]],
        "voices": {
            "1": {"seconds": 60.0, "embedding": a.tolist()},
            "2": {"seconds": 60.0, "embedding": b.tolist()},
            "3": {"seconds": 60.0, "embedding": c.tolist()},
            "4": {"seconds": 20.0, "embedding": quiet.tolist()},
        },
    }
    out = dissolve_mixtures(result, np.stack([a, b, c, quiet]), [60, 60, 60, 20])
    assert out is result
