"""Ambiguous voices remain explicit without swallowing short responses."""

from copy import deepcopy
from itertools import permutations

import pytest

from talkies import diarize


def line(text="Yes.", start=0.0, end=1.0, **extra):
    return {"text": text, "start": start, "end": end, "speaker": "them", **extra}


@pytest.mark.parametrize("timed", [False, True])
def test_near_equal_simultaneous_voices_are_marked_without_a_name(timed):
    source = line("Yes, next week.", words=[0.0, 0.3, 0.6] if timed else [])
    turns = [[0.0, 1.0, 1], [0.04, 0.99, 2]]
    for order in permutations(turns):
        result = diarize.assign([source], list(order))
        assert len(result) == 1 and result[0]["attribution"] == "overlap"
        assert "voice" not in result[0]
        assert result[0]["text"] == source["text"]
        assert result[0]["words"] == source["words"]
    assert "attribution" not in source


def test_near_equal_sequential_voices_are_uncertain_without_word_times():
    result = diarize.assign([line(end=2)], [[0, 1, 1], [1, 1.95, 2]])
    assert result[0]["attribution"] == "uncertain" and "voice" not in result[0]


def test_single_ambiguous_word_keeps_its_own_time_and_surrounding_sources():
    source = line("I agree yes", end=3, words=[0.0, 1.0, 2.0])
    before = deepcopy(source)
    result = diarize.assign([source], [[0, 3, 1], [1.0, 2.0, 2]])
    assert [(s["text"], s.get("voice"), s.get("attribution")) for s in result] == [
        ("I", "them-1", None),
        ("agree", None, "overlap"),
        ("yes", "them-1", None),
    ]
    assert [(s["start"], s["end"], s["words"]) for s in result] == [
        (0, 1, [0]),
        (1, 2, [1]),
        (2, 3, [2]),
    ]
    assert source == before


def test_clear_one_word_interjection_is_not_given_to_its_neighbours():
    source = line("Monday yes agreed", end=3, words=[0.0, 1.0, 2.0])
    result = diarize.assign([source], [[0, 1, 1], [1, 2, 2], [2, 3, 1]])
    assert [(s["text"], s.get("voice")) for s in result] == [
        ("Monday", "them-1"),
        ("yes", "them-2"),
        ("agreed", "them-1"),
    ]


def test_duplicate_detection_intervals_cannot_make_one_voice_win_a_tie():
    turns = [[0, 1, 1], [0.1, 0.9, 1], [0, 1, 2]]
    for order in permutations(turns):
        result = diarize.assign([line()], list(order))
        assert "voice" not in result[0] and result[0]["attribution"] == "overlap"


def test_reanalysis_clears_old_attribution_only_on_the_source_it_analyzes():
    source = line(attribution="overlap", voice="them-9")
    other = line(speaker="you", attribution="uncertain", voice="room-1")
    result = diarize.assign([source, other], [[0, 1, 1]])
    assert result[0]["voice"] == "them-1" and "attribution" not in result[0]
    assert result[1] == other
    assert source["attribution"] == "overlap"


def test_dominant_voice_survives_a_short_boundary_overlap():
    source = line(end=3)
    result = diarize.assign([source], [[0, 3, 1], [2.95, 3.1, 2]])
    assert result[0]["voice"] == "them-1" and "attribution" not in result[0]


def test_sequential_word_transition_keeps_a_clear_majority():
    source = line("Friday yes", end=2, words=[0.0, 1.0])
    result = diarize.assign([source], [[0, 1.2, 1], [1.2, 2, 2]])
    assert [s.get("voice") for s in result] == ["them-1", "them-2"]
    assert not any(s.get("attribution") for s in result)


def test_unknown_words_are_not_turned_into_a_new_numbered_person():
    result = {"turns": [[0, 1, 1], [0.02, 1, 2]], "voices": {"1": {}, "2": {}}}
    labelled, voices = diarize.label([line()], result)
    assert labelled[0]["attribution"] == "overlap"
    assert voices == {} and "voice" not in labelled[0]


def test_unidentified_microphone_overlap_keeps_the_warning():
    source = line(speaker="mic")
    other = line(speaker="you", voice="room-9")
    result = {
        "turns": [[0, 1, 1], [0, 1, 2]],
        "voices": {"1": {"seconds": 1}, "2": {"seconds": 1}},
    }
    labelled, voices = diarize.label_only_mic([source, other], result, None, {})
    assert labelled[0]["attribution"] == "overlap"
    assert "voice" not in labelled[0] and labelled[0]["speaker"] == "mic"
    assert labelled[1] == other and voices == {}


def test_microphone_source_round_trip_preserves_an_overlap_warning():
    source = line(attribution="overlap", heard="mic", voice="them-3")
    restored = diarize.as_heard([source])[0]
    assert restored["speaker"] == "mic" and restored["attribution"] == "overlap"
    assert "voice" not in restored and "heard" not in restored
    result = {
        "turns": [[0, 1, 1], [0, 1, 2]],
        "voices": {"1": {"seconds": 1}, "2": {"seconds": 1}},
    }
    labelled, voices = diarize.label_only_mic([restored], result, None, {})
    assert labelled[0]["attribution"] == "overlap" and voices == {}


def test_label_room_does_not_call_overlapping_room_voices_the_user():
    result = {
        "turns": [[0, 25, 1], [0.1, 25, 2]],
        "voices": {
            "1": {"seconds": 25, "embedding": [1.0, 0.0]},
            "2": {"seconds": 25, "embedding": [0.0, 1.0]},
        },
    }
    labelled, voices = diarize.label_room([line(speaker="you", end=25)], result, [1.0, 0.0])
    assert labelled[0]["attribution"] == "overlap" and "voice" not in labelled[0]
    assert voices == {}
