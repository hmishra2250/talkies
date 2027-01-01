import json
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from talkies import diarize


@pytest.fixture(autouse=True)
def _nothing_loaded():
    """Models a test loaded (or faked) are not kept for the next test."""

    diarize._LOADED.clear()
    yield
    diarize._LOADED.clear()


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


def _buzz_voices() -> np.ndarray:
    """Two synthetic "voices": buzzy harmonics at different pitches, taking turns."""

    rate, rng = 16000, np.random.default_rng(1)

    def voice(pitch: float, seconds: float) -> np.ndarray:
        t = np.arange(int(seconds * rate)) / rate
        wobble = 1 + 0.03 * np.sin(2 * np.pi * 5 * t)
        wave_ = sum(np.sin(2 * np.pi * pitch * k * wobble * t) / k for k in range(1, 12))
        syllables = (np.sin(2 * np.pi * 4 * t) > -0.3).astype(np.float32)
        return (0.1 * wave_ * syllables + 0.002 * rng.standard_normal(len(t))).astype(np.float32)

    gap = np.zeros(rate // 2, np.float32)
    return np.concatenate([voice(110, 6), gap, voice(260, 6), gap, voice(110, 6)])


@pytest.mark.skipif(not diarize.available("classic"), reason="voice models not downloaded")
def test_two_different_voices_are_told_apart() -> None:
    # The classic way: Nemotron, trained on speech, hears no one in synthetic buzz.
    result = diarize.separate(_buzz_voices(), method="classic")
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


@pytest.mark.parametrize("reverse", [False, True])
def test_identical_known_voices_do_not_choose_a_name_by_sort_order(reverse) -> None:
    known = {
        "alice": {"name": "Alice", "embedding": [1.0, 0.0]},
        "beth": {"name": "Beth", "embedding": [1.0, 0.0]},
    }
    if reverse:
        known = dict(reversed(known.items()))
    voices = {"them-1": {"name": None, "seconds": 90, "embedding": [1.0, 0.0]}}
    assert diarize.recognise(voices, known) == voices


@pytest.mark.parametrize("runner_up", [0.78, 0.75])
def test_nearby_known_voice_needs_confirmation_but_a_clear_lead_is_named(runner_up) -> None:
    known = {
        "alice": {"name": "Alice", "embedding": [0.8, 0.6, 0.0]},
        "beth": {"name": "Beth", "embedding": [runner_up, 0.0, (1 - runner_up**2) ** 0.5]},
    }
    voices = {"them-1": {"name": None, "seconds": 90, "embedding": [1.0, 0.0, 0.0]}}
    found = diarize.recognise(voices, known)["them-1"]
    if runner_up == 0.78:
        assert found["name"] is None and "named_by" not in found
        assert found["suggestion"] == {"name": "Alice", "match": 0.8}
    else:
        assert found["name"] == "Alice" and found["named_by"] == "voice"


def test_taking_the_best_name_does_not_promote_another_voices_runner_up(monkeypatch) -> None:
    scores = {1: {1: 0.98, 2: 0.2}, 2: {1: 0.88, 2: 0.8}}
    monkeypatch.setattr(diarize, "similarity", lambda a, b: scores[a[0]][b[0]])
    known = {
        "alice": {"name": "Alice", "embedding": [1]},
        "beth": {"name": "Beth", "embedding": [2]},
    }
    voices = {f"them-{i}": {"name": None, "seconds": 90, "embedding": [i]} for i in [1, 2]}
    found = diarize.recognise(voices, known)
    assert found["them-1"]["name"] == "Alice"
    assert found["them-2"] == voices["them-2"]


@pytest.mark.parametrize("reverse", [False, True])
def test_competing_voices_need_confirmation_when_neither_clearly_fits_better(reverse) -> None:
    known = {"alice": {"name": "Alice", "embedding": [1.0, 0.0]}}
    voices = {  # like her, and not like each other
        "them-1": {"name": None, "seconds": 90, "embedding": [0.9, (1 - 0.9**2) ** 0.5]},
        "them-2": {"name": None, "seconds": 90, "embedding": [0.89, -((1 - 0.89**2) ** 0.5)]},
    }
    if reverse:
        voices = dict(reversed(voices.items()))
    found = diarize.recognise(voices, known)
    assert all(value["name"] is None and "named_by" not in value for value in found.values())
    assert sum(bool(value.get("suggestion")) for value in found.values()) == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_one_person_heard_as_two_voices_is_named_once_and_offered_for_the_other(reverse) -> None:
    from talkies import name_cues

    known = {"alice": {"name": "Alice", "embedding": [1.0, 0.0]}}
    voices = {
        "them-1": {"name": None, "seconds": 1500, "embedding": [0.9, (1 - 0.9**2) ** 0.5]},
        "them-2": {"name": None, "seconds": 90, "embedding": [0.87, (1 - 0.87**2) ** 0.5]},
    }
    if reverse:
        voices = dict(reversed(voices.items()))
    found = diarize.recognise(voices, known)
    assert found["them-1"]["name"] == "Alice" and found["them-1"]["named_by"] == "voice"
    assert found["them-2"]["name"] is None
    assert found["them-2"]["suggestion"] == {"name": "Alice", "match": 0.87, "joins": "them-1"}
    assert name_cues.suggest([], found, known=known)["them-2"]["offer"]["name"] == "Alice"
    found["them-1"]["name"] = "Ana"  # not her, says the user: the other may still be
    assert name_cues.suggest([], found, known=known)["them-2"]["offer"]["name"] == "Alice"
    del found["them-2"]["suggestion"]["joins"]
    found["them-1"]["name"] = "Alice"
    assert "offer" not in name_cues.suggest([], found, known=known).get("them-2", {})


def test_a_manual_name_does_not_make_the_next_identity_more_likely() -> None:
    known = {
        "alice": {"name": "Alice", "embedding": [0.9, (1 - 0.9**2) ** 0.5]},
        "beth": {"name": "Beth", "embedding": [0.8, 0.6]},
    }
    voices = {
        "them-1": {"name": "Alice", "named_by": "user", "seconds": 90, "embedding": [1.0, 0.0]},
        "them-2": {"name": None, "seconds": 90, "embedding": [1.0, 0.0]},
    }
    assert diarize.recognise(voices, known) == voices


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


def test_a_caller_the_microphone_hears_too_keeps_one_name() -> None:
    you = [0.95, 0.31, 0.0]
    call = {"them-1": {"embedding": [0.0, 0.9, 0.436]}, "them-2": {"embedding": [0.0, 0.0, 1.0]}}
    lines, voices = diarize.label_room(_room_segments(), _mic(), you, call)
    assert [(s["text"], s["speaker"], s.get("voice")) for s in lines] == [
        ("mine", "you", None),
        ("theirs", "them", "them-1"),
        ("call", "them", "them-1"),
        ("mine again", "you", None),
    ]
    assert voices == {}
    # Told apart again, the same; and somebody not on the call is still in the room.
    again, _voices = diarize.label_only_mic(diarize.as_heard(lines), _mic(), you, call)
    assert again == lines
    lines, voices = diarize.label_room(_room_segments(), _mic(), you, {"them-2": call["them-2"]})
    assert lines[1]["voice"] == "room-1" and set(voices) == {"room-1"}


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


def _only_mic_segments() -> list[dict]:
    return [
        _segment(0.0, 5.0, "them", voice="them-1", text="on the call"),
        _segment(6.0, 29.0, "mic", text="mine"),
        _segment(30.5, 69.0, "mic", text="theirs"),
        _segment(81.0, 89.0, "mic", text="mine again"),
    ]


def test_lines_heard_on_the_microphone_alone_go_to_who_said_them() -> None:
    you = [0.95, 0.31, 0.0]
    segments = _only_mic_segments()
    lines, voices = diarize.label_only_mic(segments, _mic(), you, {"them-1": {"embedding": None}})
    assert [(s["text"], s["speaker"], s.get("voice")) for s in lines] == [
        ("on the call", "them", "them-1"),
        ("mine", "you", None),
        ("theirs", "them", "them-2"),
        ("mine again", "you", None),
    ]
    assert voices == {"them-2": {"name": None, "seconds": 40.0, "embedding": [0.0, 1.0, 0.0]}}
    # Told apart again, they are nobody's first: the same answer, not lines of the call's.
    again = diarize.as_heard(lines)
    assert [s["speaker"] for s in again] == ["them", "mic", "mic", "mic"]
    assert diarize.label_only_mic(again, _mic(), you, {"them-1": {"embedding": None}})[0] == lines


def test_a_person_heard_on_the_call_before_keeps_their_voice_on_the_microphone() -> None:
    heard = {"them-1": {"embedding": [0.0, 0.98, 0.199]}, "them-2": {"embedding": [0.0, 0.0, 1.0]}}
    lines, voices = diarize.label_only_mic(_only_mic_segments(), _mic(), [1.0, 0.0, 0.0], heard)
    assert (lines[2]["speaker"], lines[2]["voice"]) == ("them", "them-1") and voices == {}
    # One in the room, too; and somebody new is not said to be there.
    room = {"room-1": {"embedding": [0.0, 1.0, 0.0]}}
    lines, voices = diarize.label_only_mic(_only_mic_segments(), _mic(), [1.0, 0.0, 0.0], room)
    assert (lines[2]["speaker"], lines[2]["voice"]) == ("you", "room-1") and voices == {}
    room = {"room-1": {"embedding": [0.0, 0.0, 1.0]}}
    lines, voices = diarize.label_only_mic(_only_mic_segments(), _mic(), [1.0, 0.0, 0.0], room)
    assert (lines[2]["speaker"], lines[2]["voice"]) == ("them", "them-1") and set(voices) == {
        "them-1"
    }


def _voices_on_the_microphone(*prints, seconds: float = 20.0) -> tuple[list[dict], dict]:
    """Lines of 20 s, a voice each in this order, and what ``separate`` says of them."""

    starts = [20.0 * at for at in range(len(prints))]
    return (
        [_segment(at, at + 19, "mic", text=str(n)) for n, at in enumerate(starts, 1)],
        {
            "turns": [[at, at + 19, n] for n, at in enumerate(starts, 1)],
            "voices": {
                str(n): {"seconds": seconds if print_ else 1.0, "embedding": print_}
                for n, print_ in enumerate(prints, 1)
            },
        },
    )


def test_a_callers_voice_goes_to_whom_it_is_likest() -> None:
    call = {"them-1": {"name": "Priya", "embedding": [1.0, 0.0, 0.0]}}
    lines, found = _voices_on_the_microphone([0.72, 0.694, 0.0], [0.99, 0.0, 0.141])
    lines, voices = diarize.label_only_mic(lines, found, None, call)
    assert [s["voice"] for s in lines] == ["them-2", "them-1"] and list(voices) == ["them-2"]


def test_a_caller_who_sounds_a_little_like_the_user_is_not_the_user() -> None:
    call = {"them-1": {"name": "Priya", "embedding": [1.0, 0.0, 0.0]}}
    lines, found = _voices_on_the_microphone([0.98, 0.199, 0.0])
    lines, voices = diarize.label_only_mic(lines, found, [0.4, 0.9165, 0.0], call)
    assert diarize.similarity([0.98, 0.199, 0.0], [0.4, 0.9165, 0.0]) > diarize.YOU_SIMILARITY
    assert (lines[0]["speaker"], lines[0]["voice"]) == ("them", "them-1") and voices == {}


def test_a_cough_makes_nobody_of_one_voice_two() -> None:
    lines, found = _voices_on_the_microphone([1.0, 0.0, 0.0], None)
    assert diarize.label_only_mic(lines, found, None, {}) == (lines, {})
    said, voices = diarize.label_only_mic(lines, found, [1.0, 0.0, 0.0], {})
    assert [(s["speaker"], s.get("voice")) for s in said] == [("you", None), ("mic", None)]
    assert voices == {}


def test_without_the_users_voice_nobody_on_the_microphone_is_called_you() -> None:
    lines, voices = diarize.label_only_mic(_only_mic_segments(), _mic(), None, {})
    assert [s.get("voice") for s in lines[1:]] == ["them-1", "them-2", "them-1"]
    assert set(voices) == {"them-1", "them-2"}
    # One voice, and nothing says whose: the lines stay as they were.
    alone = {"turns": [[0.0, 90.0, 1]], "voices": {"1": {"embedding": [1.0, 0.0, 0.0]}}}
    segments = _only_mic_segments()
    assert diarize.label_only_mic(segments, alone, None, {}) == (segments, {})
    assert diarize.label_only_mic(segments, alone, [1.0, 0.0, 0.0], {})[0][1]["speaker"] == "you"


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


# Nemotron: turns from its speaker activity, speakers split by voiceprint, and the choice of way.


def _activity(seconds: float, speakers: int = 2) -> np.ndarray:
    return np.zeros((int(seconds * 100), speakers), dtype=np.float32)


def _speak(probs: np.ndarray, speaker: int, start: float, end: float, p: float = 0.9) -> None:
    probs[int(round(start * 100)) : int(round(end * 100)), speaker] = p


def test_speech_turns_pad_bridge_short_pauses_and_drop_blips() -> None:
    probs = _activity(20)
    _speak(probs, 0, 1.0, 2.0)
    _speak(probs, 0, 2.5, 3.0)  # a pause of 0.5 s: the same turn
    _speak(probs, 0, 4.5, 5.0)  # 1.3 s after the padded turn: a turn of its own
    _speak(probs, 1, 8.0, 8.05)  # a blip: 0.25 s even padded, under the shortest turn
    _speak(probs, 1, 10.0, 10.2)  # 0.4 s padded: kept
    turns = diarize.speech_turns(probs, 20.0)
    assert [(t.start, t.end, t.voice) for t in turns] == [
        (0.9, 3.1, 1),
        (4.4, 5.1, 1),
        (9.9, 10.3, 2),
    ]


def test_speech_turns_keep_only_frames_above_the_threshold() -> None:
    probs = _activity(10)
    _speak(probs, 0, 1.0, 3.0, p=0.5)  # not above 0.5: silence
    _speak(probs, 1, 5.0, 7.0, p=0.51)
    assert [(t.start, t.end) for t in diarize.speech_turns(probs, 10.0)] == [(4.9, 7.1)]
    assert len(diarize.speech_turns(probs, 10.0, threshold=0.3)) == 2


def test_speech_turns_stop_at_the_edges_of_the_recording() -> None:
    probs = _activity(10, speakers=8)[None]  # as Nemotron gives it: [1, frames, 8]
    _speak(probs[0], 5, 0.0, 2.0)
    _speak(probs[0], 2, 8.0, 10.0)
    turns = diarize.speech_turns(probs, 10.0)
    # Padding stops at the edges; voices are numbered by who spoke first, not by column.
    assert [(t.start, t.end, t.voice) for t in turns] == [(0.0, 2.1, 1), (7.9, 10.0, 2)]
    blip = _activity(10)
    _speak(blip, 0, 9.97, 10.0)  # starts in the last moment: nothing to print
    assert diarize.speech_turns(blip, 10.0, pad=0.0, shortest=0.0) == []
    assert diarize.speech_turns(np.zeros((0, 8), np.float32), 0.0) == []


def _turn(start: float, end: float, voice: int) -> diarize.Turn:
    return diarize.Turn(start, end, voice)


def _spans(turns: list[diarize.Turn]) -> list[tuple[float, float, int]]:
    return [(t.start, t.end, t.voice) for t in turns]


def test_fill_silences_gives_a_stretch_next_to_a_turn_to_that_turn() -> None:
    turns = [_turn(1.0, 3.0, 1), _turn(5.0, 8.0, 2)]
    # One touching turn 1's end (joins it), one 0.2 s before turn 2 (its voice, a turn of its own).
    filled = diarize.fill_silences(turns, [(3.0, 3.5), (4.4, 4.8)])
    assert _spans(filled) == [(1.0, 3.5, 1), (4.4, 4.8, 2), (5.0, 8.0, 2)]
    assert diarize.fill_silences(turns, []) == turns
    # Between two turns it touches, the stretch goes with the one before: speech trailing off.
    between = diarize.fill_silences([_turn(1.0, 3.0, 2), _turn(3.5, 5.0, 1)], [(3.0, 3.5)])
    assert _spans(between) == [(1.0, 3.5, 1), (3.5, 5.0, 2)]
    assert diarize.fill_silences([], [(1.0, 2.0)]) == []


def test_fill_silences_counts_exactly_the_join_distance() -> None:
    # 1.30 - 1.00 is 0.30000000000000004 in floats; in frames it is 30, which counts.
    turns = [_turn(0.0, 1.0, 1), _turn(5.0, 6.0, 2)]
    assert _spans(diarize.fill_silences(turns, [(1.3, 1.8)])) == [
        (0.0, 1.0, 1),
        (1.3, 1.8, 1),
        (5.0, 6.0, 2),
    ]
    assert diarize.fill_silences(turns, [(1.31, 1.8)]) == turns
    # Two turns as near: the one before, by frames, not by float error.
    near = [_turn(0.0, 1.0, 1), _turn(1.9, 3.0, 2)]
    assert _spans(diarize.fill_silences(near, [(1.3, 1.6)]))[1] == (1.3, 1.6, 1)


def test_fill_silences_keeps_the_order_of_turns_that_start_together() -> None:
    # Voices 2 and 1 start together at 3.9. Filling an unrelated gap preserves the order
    # and leaves equal-overlap attribution unknown.
    turns = [_turn(0.0, 2.0, 1), _turn(3.9, 5.0, 2), _turn(3.9, 6.0, 1)]
    assert diarize.fill_silences(turns, [(9.0, 10.0)]) == turns
    filled = diarize.fill_silences(turns, [(2.0, 2.5), (9.0, 10.0)])
    assert _spans(filled) == [(0.0, 2.5, 1), (3.9, 5.0, 2), (3.9, 6.0, 1)]
    line = [{"speaker": "them", "start": 4.2, "end": 4.8, "text": "hello"}]

    def voice_of(turns: list[diarize.Turn]) -> str | None:
        return diarize.assign(line, [[t.start, t.end, t.voice] for t in turns])[0].get("voice")

    assert voice_of(turns) is None and voice_of(filled) is None


def test_fill_silences_leaves_out_a_stretch_apart_from_every_turn() -> None:
    turns = [_turn(0.0, 2.0, 1), _turn(20.0, 22.0, 2)]
    assert diarize.fill_silences(turns, [(10.0, 11.0), (2.31, 3.0)]) == turns


def _ramp(seconds: float) -> np.ndarray:
    """Audio whose every sample says where it is, in samples (as float32 holds them exactly)."""

    return np.arange(int(seconds * diarize.SAMPLE_RATE), dtype=np.float32)


def _silero(monkeypatch, heard: list, spans) -> None:
    """Silero stand-in: records where each piece it is given starts and how long it is, and
    hears ``spans(piece)`` (samples into the piece)."""

    from faster_whisper import vad

    def speech(audio, options=None, sampling_rate=16000):
        heard.append((int(audio[0]), len(audio)))
        assert options.threshold == diarize.FILL_THRESHOLD
        return [{"start": a, "end": b} for a, b in spans(audio)]

    monkeypatch.setattr(vad, "get_speech_timestamps", speech)


def test_heard_between_listens_only_between_turns(monkeypatch) -> None:
    rate = diarize.SAMPLE_RATE
    heard: list = []
    # Silero hears speech from 0.5 s to 2.5 s of each piece it is given.
    _silero(monkeypatch, heard, lambda audio: [(rate // 2, rate * 5 // 2)])
    turns = [_turn(0.0, 5.0, 1), _turn(5.2, 9.0, 2), _turn(12.0, 20.0, 1)]
    stretches = diarize.heard_between(_ramp(20), turns)
    # The 0.2 s gap is too short to hear; the 3 s one (9-12) is heard from 8 s to 13 s.
    assert heard == [(8 * rate, 5 * rate)]
    assert stretches == [(9.0, 10.5)]  # 8.0 + 0.5 to 8.0 + 2.5, less what turn 2 covers
    heard.clear()
    assert diarize.heard_between(_ramp(20), turns, context=0.0) == [(9.5, 11.5)]
    assert heard == [(9 * rate, 3 * rate)]
    assert diarize.heard_between(_ramp(20)[:100], turns) == []


def test_heard_between_joins_windows_that_meet_and_keeps_apart_those_that_dont(
    monkeypatch,
) -> None:
    rate = diarize.SAMPLE_RATE
    heard: list = []
    _silero(monkeypatch, heard, lambda audio: [])
    # Gaps 2-3 and 4-5 are a second apart: with a second each side their windows meet (1-6).
    # The gap 10-11 is heard on its own (9-12), and so is the end of the recording (19-20).
    turns = [_turn(0.0, 2.0, 1), _turn(3.0, 4.0, 2), _turn(5.0, 10.0, 1), _turn(11.0, 20.0, 2)]
    assert diarize.heard_between(_ramp(30), turns) == []
    assert heard == [(1 * rate, 5 * rate), (9 * rate, 3 * rate), (19 * rate, 11 * rate)]


def test_heard_between_drops_speech_shorter_than_a_turn_as_heard(monkeypatch) -> None:
    rate = diarize.SAMPLE_RATE
    turns = [_turn(0.0, 1.0, 1), _turn(5.0, 6.0, 2)]
    # Silero's piece starts at 0 s (a second before the gap at 1-5 s). [16448, 21184) is
    # 0.296 s: whole frames would make it 1.02-1.33, 0.31 s, but it is shorter than a turn.
    _silero(monkeypatch, [], lambda audio: [(rate + 448, rate + 5184)])
    assert diarize.heard_between(_ramp(6), turns) == []
    _silero(monkeypatch, [], lambda audio: [(rate + 448, rate + 5248)])
    assert diarize.heard_between(_ramp(6), turns) == [(1.02, 1.33)]


def test_heard_between_hears_a_long_gap_in_pieces(monkeypatch) -> None:
    rate = diarize.SAMPLE_RATE
    heard: list = []
    turns = [_turn(0.0, 1.0, 1), _turn(150.0, 151.0, 2)]
    samples = _ramp(151)
    # Silero hears speech wherever the ramp is between 59 s and 61 s, across the first seam.
    speech = (59 * rate, 61 * rate)

    def spans(audio):
        first = int(audio[0])
        a, b = max(speech[0], first) - first, min(speech[1], first + len(audio)) - first
        return [(a, b)] if a < b else []

    _silero(monkeypatch, heard, spans)
    assert diarize.heard_between(samples, turns) == [(59.0, 61.0)]
    longest = round(diarize.FILL_LONGEST * rate)
    overlap = 32 * 512  # the second of context, in Silero's steps of 512 samples
    stride = longest - 2 * overlap  # what each piece owns
    # The window is 0-151 s; each piece starts on Silero's 512-sample grid from the window's
    # start, hears the context either side of what it owns, and is FILL_LONGEST long at most.
    assert [start for start, _ in heard] == [0, stride - overlap, 2 * stride - overlap]
    assert max(length for _, length in heard) <= longest
    assert all(start % 512 == 0 for start, _ in heard)
    assert heard[-1][0] + heard[-1][1] == 151 * rate


def test_heard_between_keeps_only_what_a_piece_heard_in_its_own_stretch(monkeypatch) -> None:
    rate = diarize.SAMPLE_RATE
    # Turns 0-1 s and 59.3-61 s: the window (0-60.3 s) is heard in two pieces. A 0.296 s burst
    # at 58.6 s ends 0.08 s before the first piece does, so Silero, not hearing it end there,
    # runs it on to the piece's end (0.376 s). The second piece hears it whole: too short.
    burst = (58 * rate + rate * 6 // 10, 58 * rate + rate * 6 // 10 + 4736)

    def spans(audio):
        first, last = int(audio[0]), int(audio[0]) + len(audio)
        if not first <= burst[0] < last:
            return []
        if last - burst[1] < 4800:  # no 0.3 s of silence after it in this piece
            return [(burst[0] - first, len(audio))]
        return [(burst[0] - first, burst[1] - first)]

    _silero(monkeypatch, [], spans)
    turns = [_turn(0.0, 1.0, 1), _turn(59.3, 61.0, 2)]
    assert diarize.heard_between(_ramp(61), turns) == []


def test_heard_between_in_pieces_hears_what_one_long_listen_would(monkeypatch) -> None:
    # Silero stand-in: speech at fixed places; speech it can't hear end (less than 0.3 s of
    # the piece left after it) runs on to the end of the piece, as Silero's does.
    speech = [(960426, 975057), (1374440, 1382296)]  # one across the first seam (about 60 s)

    def spans(audio):
        first, last = int(audio[0]), int(audio[0]) + len(audio)
        return [
            (max(a, first) - first, len(audio) if last - b < 4800 else b - first)
            for a, b in speech
            if a < last and b > first
        ]

    _silero(monkeypatch, [], spans)
    turns = [_turn(0.0, 1.0, 1), _turn(167.5, 168.5, 2)]
    samples = _ramp(168.5)
    pieces = diarize.heard_between(samples, turns)
    monkeypatch.setattr(diarize, "FILL_LONGEST", 1000.0)
    assert pieces == diarize.heard_between(samples, turns) == [(60.02, 60.95), (85.9, 86.4)]


def test_heard_between_doesnt_listen_without_turns(monkeypatch) -> None:
    heard: list = []
    _silero(monkeypatch, heard, lambda audio: [(0, len(audio))])
    assert diarize.heard_between(_ramp(30), []) == []
    assert heard == []


def _one_turn_meeting(monkeypatch) -> np.ndarray:
    sherpa_onnx = pytest.importorskip("sherpa_onnx")
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractor", _Extractor)
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractorConfig", lambda **_: None)
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: Path("emb"))
    probs = _activity(10)
    _speak(probs, 0, 1.0, 4.0)
    _nemotron(monkeypatch, activity=probs)
    samples = np.zeros(diarize.SAMPLE_RATE * 10, np.float32)
    samples[diarize.SAMPLE_RATE : 4 * diarize.SAMPLE_RATE] = 0.1
    return samples


def test_nemotron_turns_stand_when_silero_fails(monkeypatch, caplog) -> None:
    samples = _one_turn_meeting(monkeypatch)
    monkeypatch.setattr(diarize, "FILL_SILENCES", True)
    monkeypatch.setattr(diarize, "heard_between", lambda *a, **k: [(4.1, 4.6), (7.0, 7.5)])
    # The stretch touching the turn joins it; the one apart is left out.
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.6, 1]]

    def broken(*a, **k):
        raise RuntimeError("no Silero")

    monkeypatch.setattr(diarize, "heard_between", broken)
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.1, 1]]
    assert "Couldn't listen between turns" in caplog.text


def test_nemotron_doesnt_listen_between_turns_when_switched_off(monkeypatch, caplog) -> None:
    samples = _one_turn_meeting(monkeypatch)
    calls: list = []

    def heard(*a, **k):
        calls.append(a)
        return [(4.1, 4.6)]

    monkeypatch.setattr(diarize, "heard_between", heard)
    monkeypatch.setattr(diarize, "FILL_SILENCES", False)
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.1, 1]]
    assert calls == []
    assert "Couldn't listen between turns" not in caplog.text
    monkeypatch.setattr(diarize, "FILL_SILENCES", True)
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.6, 1]]
    assert len(calls) == 1


def test_nemotron_listens_between_turns_by_default(monkeypatch) -> None:
    assert diarize.FILL_SILENCES is True
    samples = _one_turn_meeting(monkeypatch)
    monkeypatch.setattr(diarize, "heard_between", lambda *a, **k: [(4.1, 4.6)])
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.6, 1]]


def _two_people_as_one(seconds_each: float, turns_each: int = 4):
    """Nemotron's speaker 1 is two people taking turns (prints a and b); speaker 2 is c."""

    a, b, c = np.eye(3, dtype=np.float32)
    turns, prints, alone, clock = [], [], [], 0.0
    length = seconds_each / turns_each
    for index in range(2 * turns_each):
        turns.append(diarize.Turn(clock, clock + length, 1))
        prints.append(a if index % 2 == 0 else b)
        alone.append(length)
        clock += length + 1
    for _ in range(4):
        turns.append(diarize.Turn(clock, clock + 20, 2))
        prints.append(c)
        alone.append(20.0)
        clock += 21
    return turns, np.stack(prints), alone


def test_a_speaker_that_is_two_people_is_split_in_two() -> None:
    pytest.importorskip("sherpa_onnx")
    turns, prints, alone = _two_people_as_one(40.0)
    out = diarize.split_voices(turns, prints, alone)
    voices = [t.voice for t in out]
    assert voices[:8] == [1, 2, 1, 2, 1, 2, 1, 2]  # a and b apart, numbered by first turn
    assert voices[8:] == [3, 3, 3, 3]  # c untouched
    assert [(t.start, t.end) for t in out] == [(t.start, t.end) for t in turns]


def test_a_turn_without_a_print_goes_with_the_nearest_half() -> None:
    pytest.importorskip("sherpa_onnx")
    turns, prints, alone = _two_people_as_one(40.0)
    # A short turn right after one of b's, heard too little alone to print.
    turns.insert(4, diarize.Turn(turns[3].end + 0.1, turns[3].end + 0.6, 1))
    prints = np.insert(prints, 4, np.zeros(3, np.float32), axis=0)
    alone.insert(4, 0.2)
    out = diarize.split_voices(turns, prints, alone)
    assert out[4].voice == out[3].voice != out[2].voice


def test_splitting_needs_half_a_minute_each_and_voices_that_differ() -> None:
    pytest.importorskip("sherpa_onnx")
    turns, prints, alone = _two_people_as_one(20.0)  # 20 s each: too little to be sure
    assert [t.voice for t in diarize.split_voices(turns, prints, alone)] == [t.voice for t in turns]
    turns, prints, alone = _two_people_as_one(40.0)
    alike = _unit(1, 0.4, 0)  # 0.93 like a: one person, a little different now and then
    prints = np.where((prints == np.eye(3, dtype=np.float32)[1]).all(1)[:, None], alike, prints)
    assert [t.voice for t in diarize.split_voices(turns, prints, alone)] == [t.voice for t in turns]
    # The halves' prints come from ``voiceprint`` when given (``separate`` passes whole turns).
    halves = []

    def voiceprint(own):
        halves.append(own)
        return np.eye(3, dtype=np.float32)[len(halves) % 2]

    turns, prints, alone = _two_people_as_one(40.0)
    out = diarize.split_voices(turns, prints, alone, voiceprint=voiceprint)
    assert len(halves) == 2 and len({t.voice for t in out}) == 3


def test_split_voices_never_merges() -> None:
    pytest.importorskip("sherpa_onnx")
    a = np.eye(3, dtype=np.float32)[0]
    # Nemotron's two speakers sound alike: they stay two voices.
    turns = [diarize.Turn(i * 21.0, i * 21.0 + 20, 1 + i % 2) for i in range(10)]
    out = diarize.split_voices(turns, np.stack([a] * 10), [20.0] * 10)
    assert [t.voice for t in out] == [1, 2] * 5
    # Too few turns, or prints that don't line up: left as they are.
    assert diarize.split_voices(turns[:3], np.stack([a] * 3), [20.0] * 3) == turns[:3]
    assert diarize.split_voices(turns, np.stack([a] * 9), [20.0] * 10) == turns


class _Stream:
    def __init__(self) -> None:
        self.samples = np.zeros(0, np.float32)

    def accept_waveform(self, rate, samples) -> None:
        self.samples = samples

    def input_finished(self) -> None:
        pass


class _Extractor:
    """CAM++ stand-in: a voice is a constant level, its print says which level it is."""

    dim = 3

    def __init__(self, *_args, **_kwargs) -> None:
        pass

    def create_stream(self) -> _Stream:
        return _Stream()

    def is_ready(self, stream: _Stream) -> bool:
        return len(stream.samples) > 0

    def compute(self, stream: _Stream) -> list[float]:
        level = float(np.median(stream.samples))
        return [float(abs(level - x) < 0.03) + 0.01 for x in (0.1, -0.1, 0.2)]


def _nemotron(monkeypatch, *, ready: bool = True, activity=None):
    """A stand-in ``talkies.nemotron``: only ever inside tests."""

    import sys
    import types

    import talkies

    module = types.ModuleType("talkies.nemotron")
    module.available = lambda: ready
    module.model_files = lambda *, offline=True: Path("/nowhere/nemotron")
    module.calls = []

    module.load = lambda *, threads=2, offline=True: ("session", threads, offline)

    def fake_activity(samples, *, session, progress=None):
        module.calls.append({"threads": session[1], "offline": session[2]})
        if activity is None:
            raise AssertionError("Nemotron should not have run")
        if progress is not None:
            progress(1.0)
        return activity

    module.activity = fake_activity
    monkeypatch.setitem(sys.modules, "talkies.nemotron", module)
    monkeypatch.setattr(talkies, "nemotron", module, raising=False)
    return module


def test_separate_with_nemotron_keeps_the_output_format(monkeypatch) -> None:
    sherpa_onnx = pytest.importorskip("sherpa_onnx")
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractor", _Extractor)
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractorConfig", lambda **_: None)
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: Path("emb"))
    # Two people (levels 0.1 and -0.1) Nemotron hears as one, taking 10 s turns 2 s apart; a
    # third (0.2) on a column of their own.
    rate, samples = diarize.SAMPLE_RATE, np.zeros(diarize.SAMPLE_RATE * 140, np.float32)
    probs = _activity(140)
    for index in range(8):
        start = index * 12
        samples[start * rate : (start + 10) * rate] = 0.1 if index % 2 == 0 else -0.1
        _speak(probs, 0, start, start + 10)
    for start in (96, 106, 116, 126):
        samples[start * rate : (start + 8) * rate] = 0.2
        _speak(probs, 1, start, start + 8)
    engine = _nemotron(monkeypatch, activity=probs)
    result = diarize.separate(samples, method="nemotron", threads=3)
    assert engine.calls == [{"threads": 3, "offline": True}]
    assert set(result) == {"turns", "voices"}
    assert all(len(turn) == 3 for turn in result["turns"])
    assert [turn[2] for turn in result["turns"]] == [1, 2, 1, 2, 1, 2, 1, 2, 3, 3, 3, 3]
    assert set(result["voices"]) == {"1", "2", "3"}
    for voice in result["voices"].values():
        assert set(voice) == {"seconds", "embedding"}
        assert abs(np.linalg.norm(voice["embedding"]) - 1) < 1e-3
    assert result["voices"]["3"]["seconds"] == 32.8  # four 8 s turns, padded by 0.1 s a side
    # The callers read it as before.
    segments = [{"speaker": "them", "start": 1.0, "end": 5.0, "text": "hello"}]
    labelled, voices = diarize.label(segments, result)
    assert labelled[0]["voice"] == "them-1" and set(voices) == {"them-1"}


@pytest.mark.parametrize(
    ("method", "ready", "speakers", "expected"),
    [
        ("auto", True, 0, "nemotron"),
        ("auto", False, 0, "classic"),
        ("auto", True, 3, "classic"),  # a known count: only the classic way can be told it
        ("nemotron", True, 3, "nemotron"),
        ("nemotron", False, 0, "classic"),  # asked for but not downloaded
        ("classic", True, 0, "classic"),
        ("something else", True, 0, "nemotron"),  # read as "auto"
    ],
)
def test_separate_picks_nemotron_or_the_classic_way(
    monkeypatch, method, ready, speakers, expected
) -> None:
    _nemotron(monkeypatch, ready=ready)
    used = []
    monkeypatch.setattr(diarize, "_separate_nemotron", lambda *a, **k: used.append("nemotron"))
    monkeypatch.setattr(diarize, "_separate_classic", lambda *a, **k: used.append("classic"))
    diarize.separate(np.ones(16000, np.float32), method=method, num_speakers=speakers)
    assert used == [expected]


def test_without_nemotron_installed_the_classic_way_is_used(monkeypatch) -> None:
    import sys

    import talkies

    monkeypatch.setitem(sys.modules, "talkies.nemotron", None)  # import fails
    monkeypatch.delattr(talkies, "nemotron", raising=False)
    assert diarize.uses_nemotron("auto") is False
    assert diarize.uses_nemotron("nemotron") is False
    classic = {"turns": [[0.0, 1.0, 1]], "voices": {"1": {"seconds": 1.0, "embedding": None}}}
    monkeypatch.setattr(diarize, "_separate_classic", lambda *a, **k: classic)
    assert diarize.separate(np.ones(16000, np.float32), method="nemotron") is classic


def test_nemotron_failing_falls_back_to_the_classic_way(monkeypatch, caplog) -> None:
    _nemotron(monkeypatch)  # available, but its activity raises
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: Path("emb"))
    classic = {"turns": [], "voices": {}}
    monkeypatch.setattr(diarize, "_separate_classic", lambda *a, **k: classic)
    assert diarize.separate(np.ones(16000, np.float32)) is classic
    assert "classic way" in caplog.text


def test_the_setting_chooses_the_way_in_the_process_that_separates(monkeypatch) -> None:
    from talkies import config

    path = config.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    assert diarize.configured_method() == "auto"  # no config yet
    path.write_text('[behavior]\nspeaker_separation = "classic"\n', encoding="utf-8")
    assert diarize.configured_method() == "classic"
    path.write_text('[behavior]\nspeaker_separation = "pyannote"\n', encoding="utf-8")
    assert diarize.configured_method() == "auto"
    path.write_text('[behavior]\nspeaker_separation = "nemotron"\n', encoding="utf-8")
    seen = []
    monkeypatch.setattr(diarize, "read_channel", lambda *a, **k: np.zeros(16000, np.float32))
    monkeypatch.setattr(diarize, "separate", lambda samples, **k: seen.append(k) or {})
    diarize.main(["a.wav"])
    diarize.main(["a.wav", "--method", "classic"])
    assert [k["method"] for k in seen] == ["nemotron", "classic"]


def test_run_passes_the_way_on_only_when_asked(tmp_path: Path, monkeypatch) -> None:
    seen = []

    def fake(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps({"turns": [], "voices": {}}), "")

    monkeypatch.setattr(diarize.subprocess, "run", fake)
    diarize.run(tmp_path / "a.wav")
    diarize.run(tmp_path / "a.wav", method="classic")
    assert "--method" not in seen[0]
    assert seen[1][-2:] == ["--method", "classic"]


def test_a_long_file_is_given_as_long_as_a_long_meeting(tmp_path: Path, monkeypatch) -> None:
    """A file of hours lost its voices, and with them its words, after half an hour."""

    given = []

    def fake(command, *, timeout, **_kwargs):
        given.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(diarize.subprocess, "run", fake)
    sound = tmp_path / "a.wav"
    for hours in (0.1, 6):
        with sound.open("wb") as file:
            file.truncate(int(hours * 3600 * 32000))  # 16 kHz, one channel: nothing is written
        with pytest.raises(RuntimeError, match="^Telling voices apart failed: it took too long$"):
            diarize.run(sound)
    assert given == [diarize.TIMEOUT_SECONDS, 3 * 3600]


# Review fixes (Codex, PR #1).


class _LengthExtractor(_Extractor):
    """Remembers how much audio each embedding was asked of: CAM++'s memory grows with it."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lengths: list[int] = []

    def compute(self, stream: _Stream) -> list[float]:
        self.lengths.append(len(stream.samples))
        return super().compute(stream)


def test_long_turns_are_embedded_a_bounded_piece_at_a_time() -> None:
    rate = diarize.SAMPLE_RATE
    samples = np.full(rate * 125, 0.1, np.float32)
    extractor = _LengthExtractor()
    turns = [diarize.Turn(0.0, 120.0, 1), diarize.Turn(121.0, 125.0, 2)]
    prints, alone = diarize._turn_prints(extractor, samples, turns)
    assert max(extractor.lengths) <= diarize.EMBED_SECONDS * rate
    assert alone == [120.0, 4.0] and np.allclose(np.linalg.norm(prints, axis=1), 1)
    extractor.lengths.clear()
    vector = diarize._voiceprint(extractor, samples, turns)
    assert max(extractor.lengths) <= diarize.EMBED_SECONDS * rate
    assert abs(np.linalg.norm(vector) - 1) < 1e-5


def test_a_short_turn_is_still_embedded_whole() -> None:
    rate = diarize.SAMPLE_RATE
    samples = np.full(rate * 8, 0.1, np.float32)
    extractor = _LengthExtractor()
    diarize._turn_prints(extractor, samples, [diarize.Turn(0.0, 8.0, 1)])
    assert extractor.lengths == [8 * rate]


def test_nemotron_needs_no_segmentation_model(monkeypatch) -> None:
    sherpa_onnx = pytest.importorskip("sherpa_onnx")
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractor", _Extractor)
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractorConfig", lambda **_: None)
    monkeypatch.setattr(diarize, "runtime_installed", lambda: True)

    def segmentation_file(*, offline=True):
        raise FileNotFoundError("the pyannote model was removed")

    monkeypatch.setattr(diarize, "segmentation_file", segmentation_file)
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: Path("emb"))
    probs = _activity(10)
    _speak(probs, 0, 1.0, 4.0)
    _nemotron(monkeypatch, activity=probs)
    assert diarize.available(method="auto") and diarize.available(method="nemotron")
    assert not diarize.available(method="classic")
    samples = np.zeros(diarize.SAMPLE_RATE * 10, np.float32)
    samples[diarize.SAMPLE_RATE : 4 * diarize.SAMPLE_RATE] = 0.1
    assert diarize.separate(samples, method="nemotron")["turns"] == [[0.9, 4.1, 1]]
    _nemotron(monkeypatch, ready=False)
    assert not diarize.available(method="auto")  # the classic way then needs it


def test_nemotron_hears_the_recording_unpadded(monkeypatch) -> None:
    sherpa_onnx = pytest.importorskip("sherpa_onnx")
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractor", _Extractor)
    monkeypatch.setattr(sherpa_onnx, "SpeakerEmbeddingExtractorConfig", lambda **_: None)
    monkeypatch.setattr(diarize, "embedding_file", lambda **_: Path("emb"))
    rate = diarize.SAMPLE_RATE
    samples = np.full(rate * 3, 0.1, np.float32)  # 3.00 s, speech to the very end
    heard = []
    module = _nemotron(monkeypatch, activity=None)

    def activity(samples, **_):
        heard.append(len(samples))
        probs = _activity(len(samples) / rate)
        _speak(probs, 0, 1.0, len(samples) / rate)
        return probs

    module.activity = activity
    seen = []
    monkeypatch.setattr(diarize, "read_channel", lambda *a, pad=True: seen.append(pad) or samples)
    out = []
    monkeypatch.setattr(diarize.json, "dump", lambda result, _out: out.append(result))
    diarize.main(["a.wav", "--method", "nemotron"])
    assert seen == [False] and heard == [3 * rate]
    assert out[0]["turns"] == [[0.9, 3.0, 1]]  # not past the end of the recording


@pytest.mark.skipif(not diarize.available("classic"), reason="voice models not downloaded")
def test_the_classic_way_pads_for_sherpa_itself() -> None:
    # The separating process no longer pads (Nemotron must hear the recording as it is): the
    # classic way, chosen or fallen back to, gives what it gave on padded samples.
    samples = _buzz_voices()[:-1234]  # not a whole number of windows
    assert len(samples) != diarize.padded_length(len(samples))
    unpadded = diarize.separate(samples, method="classic")
    assert unpadded["turns"]
    assert unpadded == diarize.separate(diarize.padded(samples), method="classic")


def test_an_online_request_for_nemotron_downloads_it_first(monkeypatch) -> None:
    module = _nemotron(monkeypatch, ready=False)
    fetched = []

    def model_files(*, offline=True):
        fetched.append(offline)
        if not offline:
            module.available = lambda: True
        return Path("/cache/nemotron")

    module.model_files = model_files
    assert diarize.uses_nemotron("nemotron", offline=False)
    assert fetched == [False]
    # Offline, or for "auto", nothing is fetched.
    module.available = lambda: False
    fetched.clear()
    assert not diarize.uses_nemotron("nemotron") and not diarize.uses_nemotron(
        "auto", offline=False
    )
    assert fetched == []


def test_a_failed_online_request_for_nemotron_falls_back(monkeypatch) -> None:
    module = _nemotron(monkeypatch, ready=False)

    def model_files(*, offline=True):
        raise OSError("no network")

    module.model_files = model_files
    assert not diarize.uses_nemotron("nemotron", offline=False)


def test_an_explicit_threshold_goes_to_the_classic_way_in_auto(monkeypatch) -> None:
    _nemotron(monkeypatch)
    used = []
    monkeypatch.setattr(diarize, "_separate_nemotron", lambda *a, **k: used.append("nemotron"))
    monkeypatch.setattr(
        diarize, "_separate_classic", lambda *a, **k: used.append(("classic", k["threshold"]))
    )
    samples = np.ones(16000, np.float32)
    diarize.separate(samples, threshold=0.25)
    diarize.separate(samples)
    diarize.separate(samples, threshold=0.25, method="nemotron")
    assert used == [("classic", 0.25), "nemotron", "nemotron"]
    seen = []
    monkeypatch.setattr(diarize, "read_channel", lambda *a, **k: samples)
    monkeypatch.setattr(diarize, "separate", lambda s, **k: seen.append(k["threshold"]) or {})
    monkeypatch.setattr(diarize.json, "dump", lambda *a: None)
    diarize.main(["a.wav"])
    diarize.main(["a.wav", "--threshold", "0.25"])
    assert seen == [None, 0.25]


@pytest.mark.parametrize("start", [0.2, 0.4, 1.3, 7.77, 123.45])
def test_a_burst_gives_the_same_turn_wherever_it_is(start: float) -> None:
    probs = _activity(200, speakers=1)
    first = int(round(start * 100))
    probs[first : first + 10, 0] = 0.9  # 100 ms: 300 ms with the pads, the shortest kept
    turns = diarize.speech_turns(probs, 200.0)
    assert [(round(t.end - t.start, 2)) for t in turns] == [0.3]


@pytest.mark.parametrize("start", [1.0, 3.3, 47.11, 150.07])
def test_a_gap_of_exactly_the_bridge_is_never_bridged(start: float) -> None:
    probs = _activity(200, speakers=1)
    first = int(round(start * 100))
    probs[first : first + 50, 0] = 0.9
    # The next burst starts so that the padded gap is exactly 1 s (120 frames unpadded).
    probs[first + 170 : first + 220, 0] = 0.9
    assert len(diarize.speech_turns(probs, 200.0)) == 2
    probs[first + 169, 0] = 0.9  # 0.99 s: one turn
    assert len(diarize.speech_turns(probs, 200.0)) == 1


def test_run_passes_the_childs_warnings_on(tmp_path: Path, monkeypatch, caplog) -> None:
    def fake(command, **kwargs):
        stderr = (
            "some library chatter\n"
            "talkies.diarize WARNING Nemotron failed (bad graph): telling voices apart the"
            " classic way\n"
        )
        return subprocess.CompletedProcess(
            command, 0, json.dumps({"turns": [], "voices": {}}), stderr
        )

    monkeypatch.setattr(diarize.subprocess, "run", fake)
    with caplog.at_level("WARNING", logger="talkies.diarize"):
        assert diarize.run(tmp_path / "a.wav") == {"turns": [], "voices": {}}
    assert "Nemotron failed (bad graph)" in caplog.text
    assert "chatter" not in caplog.text


# One process for both channels, progress as it goes (live-speakers).


def test_both_channels_in_one_process_a_line_each(monkeypatch, capsys) -> None:
    def separate(samples, **kwargs):
        if samples[0] == 0:  # the microphone
            raise ValueError("no room")
        kwargs["progress"](0.5)
        kwargs["progress"](0.51)  # too little more to say
        kwargs["progress"](1.0)
        assert kwargs["threads"] == diarize.separation_threads()
        return {"turns": [[0.0, 1.0, 1]], "voices": {}}

    monkeypatch.setattr(
        diarize, "read_channel", lambda _p, channel, **k: np.full(16000, channel, np.float32)
    )
    monkeypatch.setattr(diarize, "separate", separate)
    assert diarize.main(["a.wav", "--lines", "--channel", "1", "--channel", "0"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[:2] == [{"channel": 1, "progress": 0.5}, {"channel": 1, "progress": 1.0}]
    assert lines[2]["channel"] == 1 and lines[2]["result"]["turns"] == [[0.0, 1.0, 1]]
    assert lines[3] == {"channel": 0, "error": "no room"}


class _FakeChild:
    def __init__(self, out: str, err: str = "", code: int = 0) -> None:
        self.stdout, self.stderr, self.code = out.splitlines(True), err.splitlines(True), code

    def wait(self) -> int:
        return self.code

    def poll(self) -> int:
        return self.code

    def kill(self) -> None:
        pass


def test_run_channels_hands_back_each_channel_and_its_progress(tmp_path, monkeypatch) -> None:
    seen = []
    lines = [
        {"channel": 1, "progress": 0.4},
        {"channel": 1, "result": {"turns": [], "voices": {}}},
        {"channel": 0, "error": "no room"},
    ]

    def popen(command, **kwargs):
        seen.append((command, kwargs["env"]))
        return _FakeChild("\n".join(map(json.dumps, lines)) + "\nnot json\n")

    monkeypatch.setattr(diarize.subprocess, "Popen", popen)
    progress = []
    found = diarize.run_channels(
        tmp_path / "a.wav", (1, 0), progress=lambda c, d: progress.append((c, d))
    )
    assert found[1] == {"turns": [], "voices": {}}
    assert isinstance(found[0], RuntimeError) and "no room" in str(found[0])
    assert progress == [(1, 0.4)]
    command, env = seen[0]
    assert command[1].startswith("-I") and command[2:4] == ["-m", "talkies.diarize"]
    assert command[-5:] == ["--lines", "--channel", "1", "--channel", "0"]
    assert env["OPENBLAS_NUM_THREADS"] == "1" and env["OMP_NUM_THREADS"] == "1"


def test_run_channels_says_why_when_the_process_dies(tmp_path, monkeypatch) -> None:
    out = json.dumps({"channel": 1, "result": {"turns": [], "voices": {}}}) + "\n"
    monkeypatch.setattr(
        diarize.subprocess, "Popen", lambda *a, **k: _FakeChild(out, "chatter\nkilled\n", -9)
    )
    found = diarize.run_channels(tmp_path / "a.wav", (1, 0))
    assert found[1] == {"turns": [], "voices": {}}  # the call, done before it died
    assert "killed" in str(found[0])


def test_separation_threads_are_a_quarter_of_the_cpus(monkeypatch) -> None:
    for cpus, threads in ((4, 2), (10, 2), (16, 4), (28, 6), (64, 6), (None, 2)):
        monkeypatch.setattr(diarize.os, "cpu_count", lambda cpus=cpus: cpus)
        assert diarize.separation_threads() == threads


def test_equal_overlap_does_not_guess_a_voice_by_turn_order() -> None:
    turns = [[0.0, 10.0, 1], [0.0, 10.0, 2]]
    for ordered in (turns, list(reversed(turns))):
        for words in ([], [float(i) for i in range(10)]):
            segment = _segment(0, 10, voice="them-7", text="word " * 10, words=words)
            labelled = diarize.assign([segment], ordered)
            assert len(labelled) == 1 and "voice" not in labelled[0]
            assert segment["voice"] == "them-7"


def test_equal_nearest_turns_leave_voice_unknown() -> None:
    turns = [[0.0, 1.0, 1], [3.0, 4.0, 2]]
    labelled = diarize.assign([_segment(1.5, 2.5)], turns)
    assert "voice" not in labelled[0]
    # Several turns from a single voice still identify the nearest speaker.
    assert diarize.assign([_segment(1.5, 2.5)], [[0, 1, 1], [3, 4, 1]])[0]["voice"] == "them-1"


def test_a_stretch_two_voices_share_keeps_even_one_word_ambiguous() -> None:
    line = {**_segment(0, 3), "text": "one two three", "words": [0.0, 1.0, 2.0]}
    pieces = diarize.assign([line], [[0, 3, 1], [1, 2, 2]])
    assert [(part["text"], part.get("voice")) for part in pieces] == [
        ("one", "them-1"),
        ("two", None),
        ("three", "them-1"),
    ]
    assert pieces[1]["attribution"] == "overlap"
    text = " ".join(f"w{i}" for i in range(12))
    line = {**_segment(0, 12), "text": text, "words": [float(i) for i in range(12)]}
    pieces = diarize.assign([line], [[0, 12, 1], [3, 9, 2]])
    assert [part.get("voice") for part in pieces] == ["them-1", None, "them-1"]


def test_named_nemotron_inference_error_is_not_reported_as_success(monkeypatch) -> None:
    _nemotron(monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError("Invalid model output")

    monkeypatch.setattr(diarize, "_separate_nemotron", broken)
    monkeypatch.setattr(diarize, "_separate_classic", lambda *a, **kw: {})
    with pytest.raises(RuntimeError, match="Invalid model output"):
        diarize.separate(np.ones(16000, np.float32), method="nemotron")
