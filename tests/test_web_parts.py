"""One of each thing in the window: one checkbox, one keycap, one frame, one name for one thing."""

from __future__ import annotations

import re
from pathlib import Path

from test_web_app import MEETING, run_page
from test_web_meeting import TALK

WEB = Path(__file__).parents[1] / "src/talkies/web"
RULES = re.findall(
    r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", (WEB / "app.css").read_text(), flags=re.S)
)


def _drawn(what: str, *properties: str) -> list[str]:
    """The selectors that give ``what`` a look of its own."""

    return [
        " ".join(selector.split())
        for selector, body in RULES
        if any(re.search(what, one.strip().split(" ")[-1]) for one in selector.split(","))
        and any(re.search(rf"(?:^|[;\s]){name}\s*:", body) for name in properties)
    ]


def test_a_key_looks_one_way_in_a_button_and_raised_where_it_is_the_subject() -> None:
    drawn = _drawn(r"^kbd$", "background", "box-shadow", "border-radius", "height")
    assert drawn[0] == "kbd"
    # Raised, the sheet's on its own colour, setup's smaller and lit while it is held: nothing else.
    assert len(drawn) <= 7, drawn
    assert not [one for one in drawn if re.search(r"\.btn|\.toast|\.pri|\.it-|\.pal-row", one)]


def test_a_to_do_is_ticked_with_one_checkbox_everywhere() -> None:
    assert _drawn(r"^(?:\.check|\.box)$", "background", "border", "width") == [
        ".check, .summary .box"
    ]
    for script in (WEB / "js").glob("*.js"):
        for box in re.findall(r"<input[^>]*type=\"checkbox\"[^>]*>", script.read_text()):
            assert re.search(r'class="[^"]*\b(?:check|sw|switch)\b', box), (script.name, box)


def test_a_to_do_is_ticked_in_the_meetings_notes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk({ title: "Screens",
  summary: "**Action items**\\n- [ ] Ines: send the **new** screens\\n- [x] You: book the room" });
let refuse = false;
H.routes["/api/home/action"] = () => refuse
  ? { ok: false, error: "Its write-up has changed since" } : { ok: true };
await open(item);
S.meeting.tab = "notes";
updatePage();
const notes = html("mt-text");
const box = (text, checked) => ({ checked, dataset: { input: "note-tick", id: "7", text } });
await tickNote(box("Ines: send the **new** screens", true));
refuse = true;
const kept = box("You: book the room", false);
await tickNote(kept);
return { notes, kept: kept.checked, sent: H.requests
  .filter((r) => r.path === "/api/home/action").map((r) => r.body) };
""",
    )
    boxes = re.findall(r"<input[^>]*>", result["notes"])
    assert len(boxes) == 2 and all('class="check"' in box for box in boxes)
    assert " checked" not in boxes[0] and " checked" in boxes[1]
    assert 'aria-label="Done: Ines: send the new screens"' in boxes[0]
    assert result["sent"][0] == {
        "meeting_id": 7, "text": "Ines: send the **new** screens", "done": True,
    }  # fmt: skip
    assert result["kept"] is True  # it was refused, so it stands as it was


def test_the_pages_main_action_is_at_the_top_right_in_the_accent(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.modes = { default: "Everyday", order: "Talkies uses the mode you hold", modes: [] };
const head = (html) => html.match(/<div class="head[^"]*">.*?<\\/div>/s)?.[0] || "";
go("history");
await H.advance(0);
return { modes: modesPage(), head: head(modesPage()), file: buttonTool(toolSpec().button) };
""",
    )
    assert result["modes"].count("btn pri") == 1  # one accent on a page
    assert re.search(r'class="acts">.*btn pri.*New mode', result["head"], re.S)
    # History's own accent is Copy, for the dictation shown: beside the search it is a quiet one.
    assert "Transcribe a file…" in result["file"] and " pri" not in result["file"]


def test_a_thing_has_one_name_wherever_it_is_said() -> None:
    said = "\n".join(
        path.read_text()
        for path in (
            *(WEB / "js").glob("*.js"),
            WEB.parent / "native/window.swift",
            WEB.parent / "macos_app.py",
        )
    )
    for other in (
        *(">Retry", '"Retry transcription"', "Transcription failed", "New voice note"),
        *("New Voice Note", "Record meeting", "Record Meeting", "Not this one"),
    ):
        assert other not in said, other


def test_home_teaches_the_first_dictation_then_offers_saved_work(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.hotkey = { binding: "Fn" };
const at = (dictation) => { S.stats = { by_mode: { dictation } }; return homeTop(); };
return { none: at(0), few: at(4), many: at(400), correction: putRight() };
""",
    )
    for said in ("Click where the words should go first", "Let go when you have finished"):
        assert said in result["none"] and said not in result["few"] and said not in result["many"]
    assert (
        "Your recordings are here" in result["few"] and "Your recordings are here" in result["many"]
    )
    # Correction guidance remains available without making it the returning user's headline.
    assert "came out wrong?" in result["correction"] and "came out wrong?" not in result["none"]


def test_home_puts_what_needs_a_look_in_one_card(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
// A personal task leads Home. Both the recording and the year in review belong in the card.
S.recall = { yours: 1, open_actions: 1,
  to_retry: { count: 1, id: 2, mode: "dictation", seconds: 41, app_name: "Mail",
  created_at: new Date().toISOString() } };
S.stats = { total_words: 9000, by_mode: { dictation: 400 } };
yearOffered = () => 2026;
return homeRows();
""",
    )
    assert result.count('class="grp') == 1
    assert result.count('class="row home-row"') == result.count('class="row-i"') == 2
    assert "One recording needs transcription" in result and "Your 2026 is ready" in result


def test_a_due_day_is_said_in_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const item = { meeting_id: 1, text: "Call", due: { day: "2031-01-16", when: "later" } };
const strip = dueStrip(item);
S.dueOther = true;
const button = { disabled: true, textContent: "Set" };
const field = { value: "2031-01-18", form: { querySelector: () => button } };
sayDay(field);
return { strip, other: dueStrip(item), button };
""",
    )
    assert 'type="date"' not in result["strip"] and "Another day…" in result["strip"]
    assert re.search(
        r'data-day="2031-01-16"[^>]*aria-pressed="true">[^<]*Jan[^<]*2031', result["strip"]
    )
    assert 'type="date"' in result["other"]
    assert re.fullmatch(r"Set .*Jan.*2031", result["button"]["textContent"])
    assert result["button"]["disabled"] is False
