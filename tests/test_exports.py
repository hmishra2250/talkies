"""A saved transcript as a file: text, Markdown, SRT and WebVTT (exports.py)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from talkies import exports

LINES = [
    {"start": 0.0, "end": 2.0, "text": "Good morning.", "speaker": None, "voice": "them-1"},
    {"start": 2.5, "end": 5.0, "text": "Is <x> --> y?", "speaker": None, "voice": "them-2"},
    {"start": 5.2, "end": 7.0, "text": "I think so.", "speaker": None, "voice": "them-2"},
]
VOICES = {"them-1": {"name": "Asha"}, "them-2": {"name": None}}


def row(**metadata: Any) -> dict[str, Any]:
    kept = {"title": "Interview: part 1/2", "voices": VOICES, **metadata}
    return {
        "id": 1,
        "mode": "meeting",
        "text": "Good morning. Is <x> --> y? I think so.",
        "created_at": "2026-12-23T10:05:00+05:30",
        "metadata_json": json.dumps(kept),
    }


def test_text_names_the_speakers_a_paragraph_a_turn() -> None:
    assert exports.export(row(), "txt", lines=LINES) == (
        "Asha: Good morning.\n\nSpeaker 2: Is <x> --> y? I think so.\n"
    )


def test_text_of_one_speaker_has_no_names() -> None:
    lines = [{**line, "voice": "them-1"} for line in LINES]
    text = exports.export(row(voices={"them-1": {"name": None}}), "txt", lines=lines)
    assert text == "Good morning. Is <x> --> y? I think so.\n"


def test_srt_has_the_times_and_who_speaks() -> None:
    assert exports.export(row(), "srt", lines=LINES) == (
        "1\n00:00:00,000 --> 00:00:02,000\nAsha: Good morning.\n\n"
        "2\n00:00:02,500 --> 00:00:05,000\nSpeaker 2: Is <x> --> y?\n\n"
        "3\n00:00:05,200 --> 00:00:07,000\nSpeaker 2: I think so.\n\n"
    )


def test_vtt_marks_voices_and_escapes_the_words() -> None:
    text = exports.export(row(), "vtt", lines=LINES)
    assert text.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n<v Asha>Good morning.\n\n")
    assert "\n<v Speaker 2>Is &lt;x&gt; --&gt; y?\n" in text


def test_markdown_has_the_write_up_the_notes_and_the_transcript() -> None:
    text = exports.export(
        row(notes="Ask about *June*"), "md", lines=LINES, notes="## Decided\n- Go"
    )
    assert text == (
        "# Interview: part 1/2 · Dec 22, 2026, 11:35 PM EST\n\n"
        "## Notes\n\n### Decided\n- Go\n\n"
        "## My notes\n\nAsk about *June*\n\n"
        "## Transcript\n\n[00:00] Asha: Good morning.\n\n"
        "[00:02] Speaker 2: Is <x> --> y? I think so.\n"
    )


def test_markdown_fetches_no_picture() -> None:
    seen = "![](https://example.com/seen.png)"
    lines = [{**LINES[0], "text": f"Hi {seen}"}]
    text = exports.export(row(), "md", lines=lines, notes=f"Go{seen}", title=f"Call {seen}")
    assert text.startswith(r"# Call !\[\](https://example.com/seen.png)")
    assert "## Notes\n\nGo\n\n" in text and "![" not in text


def test_markdown_without_notes_is_the_transcript() -> None:
    text = exports.export(row(), "md", lines=LINES)
    assert "## " not in text


def test_edited_text_is_saved_as_it_was_left_and_has_no_times() -> None:
    edited = {**row(), "text": "What I wrote.", "edited_at": "2026-12-23T11:00:00+05:30"}
    assert exports.export(edited, "txt", lines=[]) == "What I wrote.\n"
    assert exports.export(edited, "md", lines=[]).endswith("\n\nWhat I wrote.\n")
    for fmt in ("srt", "vtt"):
        with pytest.raises(exports.ExportError, match="was edited"):
            exports.export(edited, fmt, lines=[])


def test_what_cannot_be_saved_says_so() -> None:
    with pytest.raises(exports.ExportError, match="no words"):
        exports.export({**row(), "text": " "}, "txt", lines=[])
    with pytest.raises(exports.ExportError, match="no times"):
        exports.export(row(), "srt", lines=[])
    with pytest.raises(exports.ExportError):
        exports.export(row(), "exe", lines=LINES)


def test_the_name_is_safe_everywhere() -> None:
    assert exports.file_name(row(), "srt") == "Interview part 1 2.srt"
    assert exports.file_name(row(title="..\\..\\x"), "md") == "x.md"
    assert exports.file_name(row(title="???"), "txt") == "Transcript.txt"


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_split_cues_and_an_interruption_stay_in_playback_order(fmt: str) -> None:
    lines = [
        {**LINES[0], "end": 20.0, "text": "We can make it on Monday. " * 6},
        {**LINES[1], "start": 2.0, "end": 3.0, "text": "Wait."},
    ]
    text = exports.export(row(), fmt, lines=lines)
    intervals = [s.split(" --> ") for s in text.splitlines() if " --> " in s]
    starts = [start for start, _ in intervals]
    assert len(starts) > 3
    assert starts == sorted(starts)
    assert starts[1] < intervals[0][1]  # A real interruption. Don't truncate either speaker.
    assert text.count("Wait.") == 1
    assert text.count("Monday.") == 6
