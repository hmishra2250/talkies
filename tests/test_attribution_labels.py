"""Uncertain speaker labels carry through text export while retaining source identity."""

import pytest

from talkies.live import asides, copy_text, format_segments, speaker_label


@pytest.mark.parametrize(
    "speaker, suffix", [("them", " (call)"), ("you", " (mic)"), ("mic", " (mic)"), ("", "")]
)
@pytest.mark.parametrize(
    "attribution,label", [("overlap", "Overlapping voices"), ("uncertain", "Speaker unclear")]
)
def test_attribution_labels_preserve_the_audio_source(speaker, suffix, attribution, label):
    assert speaker_label({"speaker": speaker, "attribution": attribution}) == label + suffix


def test_explicit_voice_assignment_wins_over_stale_uncertainty():
    line = {"speaker": "them", "voice": "them-1", "attribution": "overlap"}
    assert speaker_label(line, {"them-1": {"name": "Sam"}}) == "Sam"
    assert speaker_label(line, {"them-1": {}}) == "Them"


def test_export_does_not_present_overlap_as_the_previous_person():
    lines = [
        {"start": 0, "end": 2, "speaker": "them", "voice": "them-1", "text": "Ship Tuesday."},
        {"start": 2, "end": 3, "speaker": "them", "attribution": "overlap", "text": "Wait, no."},
        {"start": 3, "end": 5, "speaker": "them", "voice": "them-1", "text": "Let's check."},
    ]
    text = copy_text(lines, {"them-1": {"name": "Sam"}})
    assert "Sam: Ship Tuesday." in text
    assert "Overlapping voices (call): Wait, no." in text
    assert "Sam: Let's check." in text


def _sentence(**about):
    """One person's sentence with a word of it nobody can be given."""

    ours = {"speaker": "them", "voice": "them-1"}
    return [
        {"start": 0, "end": 3, "text": "Okay so I'll send the", **ours},
        {"start": 3, "end": 3.5, "speaker": "them", "attribution": "overlap", "text": "signed"}
        | about,
        {"start": 3.5, "end": 8, "text": "contract to the client on Friday.", **ours},
    ]


def test_a_word_said_over_a_sentence_does_not_cut_it_in_three():
    lines = _sentence()
    text = format_segments(lines, {"them-1": {"name": "Priya"}})
    assert text == (
        "[00:00] Priya: Okay so I'll send the [Overlapping voices: signed] contract to the "
        "client on Friday."
    )
    assert copy_text(lines, {"them-1": {"name": "Priya"}}, span=(0, 8)) == text[8:]
    assert lines == _sentence()  # saved as it was, and as a write-up of it was made from
    assert format_segments(lines, inside=False).count("\n") == 2


@pytest.mark.parametrize(
    "about",
    [
        {"text": "no wait stop"},
        {"text": "signed."},
        {"text": "不行。"},
        {"text": "क्या॥"},
        {"text": "不行，这个合同我不会签"},
        {"text": "ผมไม่เห็นด้วยกับเรื่องนี้"},
        {"speaker": "you"},
        {"start": 3.9, "end": 4.2},
        {"attribution": "", "voice": "them-2"},
        {"after_pause": 60.0},
    ],
)
def test_a_reply_or_another_speaker_keeps_a_line_of_its_own(about):
    assert asides(_sentence(**about)) == set()
    lines = _sentence()
    lines[2]["voice"] = "them-2"
    assert asides(lines) == set()


def test_a_short_word_in_a_language_without_spaces_stays_in_the_sentence():
    lines = _sentence(text="对对")
    lines[0]["text"], lines[2]["text"] = "我们今天先看一下预算", "然后再谈日期"
    assert format_segments(lines, inside=True) == (
        "[00:00] Them: 我们今天先看一下预算 [Overlapping voices: 对对] 然后再谈日期"
    )
    lines[0]["text"] += "。"
    assert asides(lines) == set()


def test_copying_a_long_line_keeps_the_word_said_over_its_end():
    """The window begins a new line after it: the word is the last thing in the one copied."""

    lines = _sentence()
    lines[0]["text"] = "and then " * 70 + "I'll send the"
    line, rest = format_segments(lines).split("\n")
    assert line.endswith("I'll send the [Overlapping voices: signed]")
    assert copy_text(lines, span=(0, 3.5)) == line[8:]
    assert copy_text(lines, span=(3.5, 8)) == rest[8:]
    assert copy_text(lines, span=(3, 3.5)) == "Overlapping voices (call): signed"
