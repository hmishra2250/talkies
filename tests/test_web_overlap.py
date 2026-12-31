"""Saved transcripts keep ambiguous passages distinct and easy to review by ear."""

from pathlib import Path

from test_web_app import MEETING, run_page
from test_web_meeting import TALK


def test_ambiguous_turns_keep_their_own_time_and_review_target(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const parts = [
  {start: 0, end: 2, speaker: 'them', text: 'Clear beginning.'},
  {start: 2, end: 3, speaker: 'them', attribution: 'overlap', text: 'Yes, but no.'},
  {start: 3, end: 5, speaker: 'them', attribution: 'uncertain', text: 'Which person?'},
  {start: 5, end: 8, speaker: 'them', text: 'A clear ending.'},
];
await open(talk({segments: parts}));
return { html: html('mt-lines'), turns: turnsOf(parts, {}),
  lines: drawn.paras.map(p => p.lines.map(l => l.n)) };
""",
    )
    assert [t["who"] for t in result["turns"]] == [
        "Them",
        "Overlapping voices (call)",
        "Speaker unclear (call)",
        "Them",
    ]
    assert result["lines"] == [[0], [1], [2], [3]]
    html = result["html"]
    assert 'data-action="meeting-review-open" data-lines="1"' in html
    assert 'data-action="meeting-review-open" data-lines="2"' in html
    assert 'aria-label="Review overlapping voices at 0:02"' in html
    assert 'aria-label="Play overlapping voices from 0:02"' in html
    assert 'aria-label="Play unclear speaker from 0:03"' in html
    assert html.count('class="attribution-note"') == 2


def test_manual_voice_wins_over_a_stale_ambiguity_marker(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const part = {start: 0, end: 2, speaker: 'them', voice: 'them-2',
  attribution: 'overlap', text: 'Checked by the listener.'};
await open(talk({segments: [part]}));
return {label: speakerLabel(part, {'them-2': {name: 'Leo'}}),
  html: html('mt-lines')};
""",
    )
    assert result["label"] == "Leo"
    assert "Overlapping voices" not in result["html"]
    assert 'class="attribution-note"' not in result["html"]


def test_uncertainty_can_be_reviewed_without_the_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk({segments: [{start: 3, end: 4, speaker: 'them',
  attribution: 'uncertain', text: '<private>'}]}, {audio_path: null}));
return html('mt-lines');
""",
    )
    assert "Speaker unclear (call)" in result and "&lt;private&gt;" in result
    assert 'class="attribution-note"' in result
    assert 'data-action="meeting-review-open"' in result
    assert 'data-action="play-at"' not in result


def test_compact_transcripts_do_not_merge_ambiguous_passages(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const pieces = [
  {start: 0, end: 2, speaker: 'them', text: 'Before.'},
  {start: 2, end: 3, speaker: 'them', attribution: 'overlap', text: 'Interruption.'},
  {start: 3, end: 5, speaker: 'them', text: 'After.'},
];
return transcriptLines(pieces, {}, {play: true});
""",
    )
    assert result.count('<div class="ln') == 3
    assert "Overlapping voices (call)" in result
    assert 'data-start="2"' in result


def test_source_and_manual_overrides_are_consistent_in_labels(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
return ['them', 'you', 'mic', ''].map(speaker =>
  speakerLabel({speaker, attribution:'overlap'}, {}))
  .concat(speakerLabel({speaker:'you',voice:'room-1',attribution:'uncertain'},
    {'room-1':{name:'Nina'}}));
""",
    )
    assert result == [
        "Overlapping voices (call)",
        "Overlapping voices (mic)",
        "Overlapping voices (mic)",
        "Overlapping voices",
        "Nina",
    ]
