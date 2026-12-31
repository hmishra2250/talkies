"""Uncertain speaker labels carry through text export while retaining source identity."""

import pytest

from talkies.live import copy_text, speaker_label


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
