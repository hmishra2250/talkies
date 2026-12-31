"""Review a cut with exact context while preserving the saved meeting's wording."""

from copy import deepcopy

import pytest

from talkies.meeting_joins import Join, candidates, propose


def lines(before="We need the report.", after="To finish this today.", **fields):
    return [
        {"start": 2, "end": 8, "text": before, "speaker": "them", "voice": "them-1", **fields},
        {"start": 8.2, "end": 15, "text": after, "speaker": "them", "voice": "them-1", **fields},
    ]


def test_a_selected_chunk_can_offer_a_context_window_and_one_reviewable_edit():
    segments = lines()
    original = deepcopy(segments)
    choices = candidates(segments, [1], duration=16)
    assert choices == [Join(1, 4.1, 12.1, segments[0]["text"], segments[1]["text"])]
    assert propose(choices[0], "We need the report to finish this today.") == {
        "index": 0,
        "before": "We need the report.",
        "after": "We need the report",
        "next_index": 1,
        "next_text": "To finish this today.",
        "mark": "",
    }
    assert segments == original
    assert candidates(segments, []) == []


def test_comma_proposal_preserves_saved_words_case_and_spaces():
    segments = lines("We need the Report.  ", "To finish this today.")
    choice = candidates(segments, [1])[0]
    proposal = propose(choice, "We need the report, to finish this today.")
    assert proposal["after"] == "We need the Report,  "
    assert proposal["next_text"] == segments[1]["text"]


@pytest.mark.parametrize(
    "context",
    [
        "We need the report. To finish this today.",
        "We need the report to complete this today.",
        "We need the report to finish. The report to finish is here.",
        "We need the report To finish this today.",
        "We need the report: to finish this today.",
        "We need the report; to finish this today.",
        "We need the report… to finish this today.",
        "We need the report\nto finish this today.",
        'We need the report "to finish" this today.',
        "We need the. report to finish this today.",
        "",
    ],
)
def test_ambiguous_or_changed_context_produces_no_proposal(context):
    assert propose(candidates(lines(), [1])[0], context) is None


@pytest.mark.parametrize(
    "before",
    [
        "He asked Dr.",
        "It includes etc.",
        "In the U.S.",
        "It is 3.14.",
        "Ask J.",
        "Hold on..",
        "Wait?",
    ],
)
def test_abbreviations_dotted_values_initials_and_other_marks_are_kept(before):
    assert candidates(lines(before), [1]) == []
    assert propose(Join(1, 0, 8, before, "to finish this today"), before + " to finish") is None


@pytest.mark.parametrize("field,value", [("speaker", "you"), ("voice", "them-2"), ("channel", 1)])
def test_a_source_or_person_change_blocks_review(field, value):
    segments = lines()
    segments[1][field] = value
    assert candidates(segments, [1]) == []


@pytest.mark.parametrize("field", ["overlap", "uncertain", "voice_uncertain"])
def test_marked_uncertainty_blocks_review(field):
    segments = lines()
    segments[1][field] = True
    assert candidates(segments, [1]) == []


def test_paused_recording_boundaries_are_protected_in_the_entire_context():
    for at in (4.1, 8.1, 11):
        assert candidates(lines(), [1], pauses=[{"at": at, "seconds": 20}]) == []
        assert candidates(lines(), [1], pauses=[at]) == []
    assert len(candidates(lines(), [1], pauses=[0, 14])) == 1


def test_competing_voice_between_adjacent_lines_blocks_review():
    segments = lines()
    segments.append({"start": 8, "end": 8.2, "speaker": "you", "text": "Yes."})
    assert candidates(segments, [1], duration=16) == []


@pytest.mark.parametrize("start", [7.9, 10, float("nan"), float("inf"), "unknown", True])
def test_overlapping_long_gap_and_invalid_timing_are_skipped(start):
    segments = lines()
    segments[1]["start"] = start
    assert candidates(segments, [1]) == []


def test_unknown_voice_identity_and_missing_or_one_word_lines_are_skipped():
    assert candidates(lines(speaker=None, voice=None), [1]) == []
    assert candidates(lines("Report."), [1]) == []
    assert candidates(lines(after="To."), [1]) == []
    assert candidates(lines(), [0, -1, 2, True, 1.0]) == []
    assert len(candidates(lines(), [1, 1])) == 1
    assert candidates(lines(), [1], duration=float("nan")) == []
    assert candidates(lines(), [1], pauses=[{"missing": 10}]) == []


@pytest.mark.parametrize("after", ["iPhone prices rose.", "s3 stores it.", "2 files remain."])
def test_a_mixed_case_name_or_value_can_start_its_own_sentence(after):
    assert candidates(lines(after=after), [1]) == []


def test_user_dictionary_terms_at_the_beginning_remain_separate():
    assert candidates(lines(after="npm install passed."), [1], names=["npm"]) == []
    assert len(candidates(lines(after="npmrc settings work."), [1], names=["npm"])) == 1


def test_any_internal_selected_index_and_recording_edges_are_supported():
    segments = [
        {"start": 0, "end": 1, "speaker": "you", "text": "A first line."},
        *lines(),
    ]
    result = candidates(segments, [2], duration=10)
    assert result == []  # a truncated recording cannot contain the indicated lines
    result = candidates(segments, [2])
    assert len(result) == 1 and result[0].index == 2
    segments = lines()
    segments[0].update(start=0, end=1)
    segments[1].update(start=1, end=3)
    assert candidates(segments, [1])[0].start == 0
    assert candidates(segments, [1])[0].end == 3


def test_reliable_voice_identity_can_be_used_for_a_mono_import():
    assert len(candidates(lines(speaker=None, voice="imported-1"), [1])) == 1
    assert candidates(lines(speaker=None, voice=None), [1]) == []


@pytest.mark.parametrize("start,end", [(6, 7), (10, 11)])
def test_another_voice_in_the_decoded_context_blocks_review(start, end):
    segments = lines()
    segments.append({"start": start, "end": end, "speaker": "you", "text": "Wait."})
    assert candidates(segments, [1], duration=16) == []


def test_context_never_uses_words_from_an_adjacent_speaker():
    segments = [
        {"start": 0, "end": 2, "speaker": "you", "text": "Let us wait."},
        {"start": 2, "end": 3, "speaker": "them", "voice": "them-1", "text": "the report."},
        {"start": 3, "end": 4, "speaker": "them", "voice": "them-1", "text": "to finish"},
        {"start": 4, "end": 6, "speaker": "you", "text": "Sure, okay."},
    ]
    assert candidates(segments, [2]) == [Join(2, 2, 4, "the report.", "to finish")]


@pytest.mark.parametrize("status", ["overlap", "uncertain"])
def test_speaker_attribution_status_prevents_a_punctuation_proposal(status):
    segments = lines(attribution=status)
    assert candidates(segments, [1]) == []


def test_an_acronym_cannot_lose_its_period():
    assert candidates(lines("It uses GPS."), [1]) == []
