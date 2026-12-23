"""The user's own lines in a meeting's write-up (typed.py, typed.js): word for word, each above what
the model wrote about it, with when it was typed and what was being said then."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from test_finishing import _row, _start
from test_service import service
from test_web_app import run_page
from test_web_proof import PAGE

from talkies import typed
from talkies.joining import merged
from talkies.store import read_sidecar

SUMMARY = """**In short:** The launch stays on January 20.

**Decisions**
- Launch stays on January 20
- No new requests for the beta after Friday

**Action items**
- [ ] You: send Priya the export numbers by Thursday
- [ ] Leo: confirm the release checklist"""


def lines(notes: str, summary: str = SUMMARY, **more: Any) -> dict[str, int | None]:
    return {
        one["text"]: one["line"]
        for one in typed.placed({"notes": notes, "summary": summary, **more})
    }


def test_a_typed_line_stands_above_the_line_about_the_same_thing() -> None:
    assert lines("- export numbers!!\nbeta: closes friday\nlaunch 20 jan") == {
        "export numbers!!": 7,
        "beta: closes friday": 4,
        "launch 20 jan": 3,
    }


@pytest.mark.parametrize(
    "line",
    [
        "budget??",  # nothing of it in the write-up
        "launch Feb 3",  # the launch, with another date
        "Priya sounded tired of all this waiting",  # a name alone isn't what it is about
        "ok",
        "→",
    ],
)
def test_a_line_that_fits_nowhere_is_not_put_somewhere(line) -> None:
    assert lines(line) == {line: None}


def test_what_was_being_said_then_helps_to_place_a_line() -> None:
    summary = (
        "- Finance signs off forty thousand for the first quarter\n- Leo writes the release text"
    )
    said = "We have forty thousand for the first quarter if finance signs it off."
    segments = [{"start": 100, "end": 108, "text": said}]
    line = "finance: Dana nervous"
    assert lines(line, summary) == {line: None}
    then = {"segments": segments, "note_times": [112.0]}
    assert lines(line, summary, **then) == {line: 0}
    assert lines(line, summary, segments=segments, note_times=[900.0]) == {line: None}


def test_what_is_copied_has_every_typed_line_as_typed_and_all_of_the_write_up() -> None:
    notes = "- export numbers **by thu**\nbudget?? <40k>"
    text = typed.woven({"notes": notes, "summary": SUMMARY})
    assert "- export numbers **by thu**\n  - [ ] You: send Priya the export numbers" in text
    assert text.endswith("**Also noted**\n- budget?? <40k>")
    assert [one.strip() for one in SUMMARY.split("\n")] == [
        one.strip()
        for one in text.split("\n\n**Also noted**")[0].split("\n")
        if "by thu**" not in one
    ]
    assert typed.woven({"summary": SUMMARY}) == SUMMARY


def test_a_line_keeps_the_time_it_was_begun() -> None:
    times = typed.timed("", None, "budget", 10.0)
    times = typed.timed("budget", times, "budget??\nask Tom", 20.0)
    assert times == [10.0, 20.0]
    times = typed.timed("budget??\nask Tom", times, "first of all\n\nbudget??\nask Tom", 30.0)
    assert times == [30.0, 10.0, 20.0]
    times = typed.timed("first of all\n\nbudget??\nask Tom", times, "budget??\nask Tom", 40.0)
    assert times == [10.0, 20.0]
    # Notes from before the times were kept have none, and a new line has its own.
    assert typed.timed("old", None, "old\nnew", 50.0) == [None, 50.0]
    # Whatever is kept there, it is never taken for another line's.
    kept = {"notes": "a line\nanother", typed.KEPT: ["x", -3, 7, 8]}
    assert [one["at"] for one in typed.placed(kept)] == [None, None]


def test_an_assistants_line_is_not_shown_as_the_users() -> None:
    kept = {"notes": "mine\n\ntheirs", typed.KEPT: [3.0, typed.ASSISTANT], "summary": SUMMARY}
    assert [one["text"] for one in typed.placed(kept)] == ["mine"]


def test_the_times_are_kept_from_the_call_to_the_saved_meeting(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.mcp_allow_changes = True
    path = _start(instance, "meeting")
    instance.active.started_at -= timedelta(seconds=100)
    instance.handle({"command": "meeting_notes", "text": "budget??", "ago": 4})
    instance.active.started_at -= timedelta(seconds=60)
    instance.handle({"command": "meeting_notes", "text": "budget??\nask Tom"})
    first, second = instance.active.note_times
    assert first == pytest.approx(96, abs=3) and second == pytest.approx(160, abs=3)
    assert read_sidecar(path)["note_times"] == [first, second]
    instance.handle({"command": "add_meeting_note", "text": "from Claude", "via": "mcp"})
    finished = instance.handle({"command": "stop"})
    metadata = _row(instance, finished["transcript_id"])[1]
    assert metadata["note_times"] == [first, second, typed.ASSISTANT]


def test_a_pause_does_not_move_a_lines_place_in_the_recording(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    _start(instance, "meeting")
    active = instance.active
    active.started_at -= timedelta(seconds=300)
    # Recorded for 50 seconds, then away for 200: with the second between the two parts, 101.
    active.pauses.gaps.append({"at": 50.0, "seconds": 200.0})
    assert instance._typed_at(active, 0) == pytest.approx(101, abs=2)
    active.pauses.begin(100.0)
    assert instance._typed_at(active, 30) == pytest.approx(101, abs=2)
    assert instance._typed_at(object(), 0) is None  # over: nothing was being said


def test_the_second_part_of_a_dropped_call_has_its_times_moved() -> None:
    one = {"notes": "before\nthe times", "segments": []}
    two = {"notes": "after", typed.KEPT: [5.0], "segments": []}
    both = merged(one, two, at=60.0, gap={"seconds": 9})
    assert both["notes"] == "before\nthe times\n\nafter"
    assert both[typed.KEPT] == [None, None, 66.0]
    old = merged({"notes": "a"}, {"notes": "b"}, at=60.0, gap={"seconds": 9})
    assert typed.KEPT not in old


def test_copying_the_write_up_takes_the_typed_lines(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    key = instance.store.save(
        mode="meeting",
        text="hello",
        raw_text=None,
        audio_path=None,
        note_path=None,
        metadata={"summary": SUMMARY, "notes": "budget??"},
        status="saved",
        duration_seconds=5,
    )
    copied: list[str] = []
    monkeypatch.setattr(instance.injector, "inject", lambda text, **_: copied.append(text))
    instance.copy_transcript(key, "notes")
    assert copied == [SUMMARY + "\n\n**Also noted**\n- budget??"]
    instance.store.update_metadata(key, {"summary": ""})
    with pytest.raises(ValueError, match="no notes written up"):
        instance.copy_transcript(key, "notes")


# In the window ------------------------------------------------------------------------------------

TYPED = (
    PAGE
    + """
one.typed = [
  { text: "ship <when>?", at: 70, line: 3, from: 50, to: 80 },
  { text: "**budget**??", at: null, line: null },
];
one.metadata.notes = "ship <when>?\\n**budget**??";
one.metadata.summary_model = "a model";
"""
)


def test_the_write_up_shows_typed_lines_word_for_word_with_the_models_under_them(tmp_path) -> None:
    result = run_page(tmp_path, TYPED + "await arrive(); return shown();")
    place = result.index("ship &lt;when&gt;?")
    assert result.index("Decisions") < place < result.index("Ship &lt;on&gt; Friday")
    assert '<li class="ty">' in result and "You typed: " in result
    assert "Your own lines, as you typed them. The rest is by a model." in result
    # Not turned into bold, and with no time to hear, as none is known.
    also = result[result.index("<h4>Also noted</h4>") :]
    assert "**budget**??" in also and "typed-hear" not in also
    assert result.count('data-action="typed-hear"') == 1
    assert "at 1:10" in result


def test_h_plays_what_was_being_said_before_the_line_was_typed(tmp_path) -> None:
    result = run_page(
        tmp_path,
        TYPED
        + """
await arrive();
await press("typed-hear", 0);
await reach(60);
const during = shown();
await reach(81);
const after = shown();
one.audio_path = null;
updatePage();
return { heard, during, after, without: shown() };
""",
    )
    assert result["heard"][0] == "play 49.5"  # half a second early, as every passage
    assert result["heard"][-1].startswith("pause")
    assert 'aria-label="Stop"' in result["during"]
    assert 'aria-label="Stop"' not in result["after"]
    assert "typed-hear" not in result["without"] and "1:10" in result["without"]


def test_a_write_up_of_a_meeting_without_typed_lines_is_as_before(tmp_path) -> None:
    result = run_page(tmp_path, PAGE + "await arrive(); return shown();")
    assert "Also noted" not in result and "ty-" not in result and " typed" not in result
