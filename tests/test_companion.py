from datetime import UTC, datetime
from urllib.parse import unquote

import pytest

from talkies import companion
from talkies.live import Segment

STARTED = datetime(2026, 12, 6, 14, 2, tzinfo=UTC)
SEGMENTS = [
    Segment(0, 4, "Let's review pricing.", "you"),
    Segment(5, 9, "We need an annual discount.", "them"),
    Segment(400, 404, "Send the numbers by Friday.", "them"),
]


def test_context_is_the_labelled_transcript_with_a_preamble() -> None:
    context = companion.build_context(SEGMENTS, started_at=STARTED)
    text = context.text
    assert text.startswith("Here is the transcript of a meeting I'm in, started ")
    assert '"You" is me; "Them" is the other side.' in text
    assert "<transcript>\n[00:00] You: Let's review pricing.\n[00:05] Them: We need" in text
    assert text.rstrip().endswith("</transcript>")  # no question for plain context
    assert context.segments == 3 and not context.truncated


def test_presets_add_a_question_and_minutes_keep_only_the_end() -> None:
    context = companion.build_context(SEGMENTS, started_at=STARTED, minutes=2, preset="catch_up")
    assert "the last 2 minutes" in context.text
    assert "pricing" not in context.text and "Friday" in context.text
    assert context.text.rstrip().endswith(companion.PRESETS["catch_up"][1])
    with pytest.raises(ValueError):
        companion.build_context(SEGMENTS, started_at=STARTED, preset="nope")


def test_saved_meetings_without_segments_use_their_text() -> None:
    context = companion.build_context(
        [], started_at=STARTED, live=False, mode="note", plain_text="Buy milk."
    )
    assert "a voice note I just had" in context.text and "Buy milk." in context.text
    assert '"You" is me' not in context.text


def test_long_meetings_keep_the_newest_lines() -> None:
    many = [
        Segment(i * 10, i * 10 + 5, f"Line number {i} of the meeting.", None) for i in range(800)
    ]
    context = companion.build_context(many, started_at=STARTED, max_chars=2000)
    assert context.truncated
    assert "[…earlier part omitted]" in context.text
    assert "Line number 799" in context.text and "Line number 0 " not in context.text
    assert len(context.text) < 2400


def test_claude_desktop_gets_the_prompt_prefilled(monkeypatch, tmp_path) -> None:
    app = tmp_path / "Claude.app"
    app.mkdir()
    monkeypatch.setitem(companion.ASSISTANTS["claude"], "mac_apps", [str(app)])
    target, prefilled = companion.assistant_target("claude", "hi & bye", macos=True)
    assert prefilled and target.startswith("claude://claude.ai/new?q=")
    assert unquote(target.split("q=", 1)[1]) == "hi & bye"
    # Too long to prefill: open the app; the text is on the clipboard.
    target, prefilled = companion.assistant_target("claude", "x" * 20_000, macos=True)
    assert (target, prefilled) == (str(app), False)


def test_without_the_app_the_web_page_opens(monkeypatch) -> None:
    monkeypatch.setitem(companion.ASSISTANTS["chatgpt"], "mac_apps", ["/nonexistent/ChatGPT.app"])
    assert companion.assistant_target("chatgpt", "hi", macos=True) == (
        "https://chatgpt.com/",
        False,
    )
    assert companion.assistant_target("claude", "hi", macos=False) == (
        "https://claude.ai/new",
        False,
    )
    with pytest.raises(ValueError):
        companion.assistant_target("bard", "hi")


def test_context_names_the_voices_on_the_call() -> None:
    segments = [
        {"start": 0, "end": 2, "text": "Ship it.", "speaker": "them", "voice": "them-1"},
        {"start": 2, "end": 4, "text": "Not yet.", "speaker": "them", "voice": "them-2"},
    ]
    context = companion.build_context(
        segments, started_at=None, live=False, voices={"them-1": {"name": "Priya"}, "them-2": {}}
    )
    assert "told apart by voice" in context.text
    assert "Priya: Ship it." in context.text and "Speaker 2: Not yet." in context.text


def test_untimed_text_is_not_passed_off_as_the_last_minutes() -> None:
    with pytest.raises(ValueError, match="last 5 minutes"):
        companion.build_context(
            [], started_at=STARTED, live=False, plain_text="The whole edited meeting.", minutes=5
        )
    # Nothing transcribed yet: nothing to over-share either.
    context = companion.build_context([], started_at=STARTED, minutes=5)
    assert "(nothing transcribed yet)" in context.text
