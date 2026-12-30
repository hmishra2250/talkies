"""What ⌘K finds (web/js/finding.js): every pane of Settings, every feature the release notes name,
and the words people know a feature by from elsewhere."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_settings import PAGE

NOTES = Path(__file__).parents[1] / "docs/releases/0.3.0.md"

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# What the notes for 0.3.0 name in bold: what somebody types for it, and the row that leads there.
FEATURES = {
    "Modes": ("modes", "page modes"),
    "Meetings": ("meetings", "page meetings"),
    "A word you correct": ("correct a word", "help wrong"),
    "Cut a clip": ("cut a clip", "help more-clip"),
    "Keep two clients apart": ("two clients", "help website"),
    "A client page you published": ("client page", "help more-collection"),
    "Settings › Connections": ("settings connections", "pane connections"),
    "Assistants can add names to your dictionary": (
        "assistants add names",
        "setting mcp_allow_changes",
    ),
    "The `talkies` command": ("talkies command", "setting terminal"),
    "Help lists what else Talkies can do": ("what else talkies can do", "page help"),
    "What you discard leaves the list": ("discarded", "show-discarded"),
    "History": ("history", "page history"),
    "Search finds what you half remember": ("search history", "page history"),
    "Settings": ("settings", "page settings"),
    "Help says why nothing appeared": ("why nothing appeared", "help"),
    "Home": ("home", "page home"),
    "Voice notes": ("voice notes", "page notes"),
    "Larger text": ("larger text", "setting text_size"),
    "Correct the last dictation": ("say the right word", "setting correct_key"),
    "Your words are listened for": ("custom words", "page dictionary"),
    "Command Mode has a key": ("command mode", "setting command_key"),
    "Copy while you talk": ("copy while you talk", "setting copy_while_talking"),
    "Look it over": ("look it over", "setting look_over"),
    "Cue words": ("cue words", "page modes"),
    "A panel over any app": ("panel", "setting panel_key"),
    "Pause": ("pause", "setting pause_key"),
    "It can stop when you do": ("stop when you do", "setting finish_when_quiet"),
    "Read aloud": ("read aloud", "setting read_key"),
    "The pill shows the app": ("pill", "setting pill_position"),
    "Coding agents": ("coding agents", "setting agent_key"),
    "Hindi in Latin letters": ("hindi in latin letters", "setting latin_hindi"),
    "Notes without an account": ("notes without an account", "setting notes_provider"),
    "Hear the proof": ("hear the proof", "page meetings"),
    "A meeting has a page of its own": ("chat about a meeting", "page meetings"),
    "Your typed lines stay yours": ("type my own notes", "page meetings"),
    "Correct a line where it stands": ("correct a line", "page meetings"),
    "My notes": ("my notes", "page meetings"),
    "Your next meeting": ("next meeting", "setting calendar_names"),
    "When a promise is due": ("promise", "page todos"),
    "To-dos of your own": ("to-do", "todo-add"),
    "Meetings by client": ("meetings by client", "page meetings"),
    "Naming a voice": ("name a voice", "setting remember_voices"),
    "Share": ("share", "page meetings"),
    "Speakers in a file": ("speakers in a file", "help more-transcribe"),
    "One voice note, several shapes": ("shapes", "page notes"),
    "Your things": ("your things", "page things"),
    "The menu bar": ("menu bar", "setting hide_words_in_menu"),
    "What left this computer": ("what left this computer", "page left"),
    "Dictations can be deleted by themselves": (
        "deleted by themselves",
        "setting dictation_text_retention_days",
    ),
    "Setup": ("setup", "setup"),
    "`talkies doctor --report FILE`": ("doctor", "page help"),
    "A missing permission is named": ("missing permission", "setup"),
    "Never send anything": ("never send anything", "setting never_send"),
}
# These say how something behaves, or are ⌘K and ⌘Z themselves: there is no place to go to.
NO_PLACE = {
    "One place for everything: ⌘K",
    "⌘Z takes back",
    "Talkies starts even when its settings file or its history is damaged",
    "Tidying a very long text",
    "A clock that is far ahead",
    "A full disk is called a full disk,",
    "A Talkies moved to another computer or home folder",
    "When people talk over each other, a meeting can miss whole phrases,",
    "On Ubuntu 24.04, tried in a container with a pretend microphone,",
    "On a Mac, allow Talkies again",
    "On Linux, `talkies download-model` fetches a better Parakeet v3",
    "You can go back to 0.2.1",
    "Tried only with invented recordings and in tests",
    "On Wayland, only GNOME lets Talkies paste",
}
# Other names for them: the terminal's, other apps', a heading over rows with short names.
FAMILIAR = {
    "command mode": "setting edit_provider",
    "cues": "page modes",
    "write notes on this mac": "setting notes_provider",
    "edit by voice": "setting edit_provider",
    "rewrite selected text": "setting edit_provider",
    "why is it slow": "help slow",
    "too slow": "help slow",
    "speed": "help slow",
    "spoken edits": "setting spoken_edits",
    "shadow cleanup": "setting shadow_provider",
    "second opinion": "setting shadow_provider",
    "names from your projects": "page dictionary",
    "named dictionaries": "word-lists",
    "export a passage": "help more-clip",
    "needs a look": "page history",
    "modes per app": "page modes",
    "new mode": "page modes",
    "custom prompt": "page modes",
    "change hotkey": "setting hold_key",
    "hold key": "setting hold_key",
    "context awareness": "setting context_awareness",
    "local model": "setting notes_provider",
    "sound effects": "setting sound_cues",
    "floating bar": "setting pill_position",
    "languages": "setting language",
    "what's new": "updates",
    "pdf": "page meetings",
    "text to speech": "setting read_key",
    "command line": "setting terminal",
}


def _found(tmp_path: Path, words: list[str]) -> dict[str, list[str]]:
    result = run_page(
        tmp_path,
        PAGE
        + f"""
await poll();
await loadSpeech();
const words = {json.dumps(words)};
return Object.fromEntries(words.map((typed) => [typed, rowsNow(typed).map((row) => row.id)]));
""",
        search="?shell=native",
    )
    assert isinstance(result, dict)
    return result


def test_every_feature_the_release_notes_name_is_found(tmp_path: Path) -> None:
    named = re.findall(r"^- \"?\*\*(.+?)[.:]?\*\*", NOTES.read_text(encoding="utf-8"), re.M)
    assert {name.strip('"') for name in named} == set(FEATURES) | NO_PLACE
    found = _found(tmp_path, [typed for typed, _row in FEATURES.values()])
    assert {
        typed: found[typed] for typed, row in FEATURES.values() if row not in found[typed]
    } == {}


def test_a_feature_is_found_by_the_names_people_know(tmp_path: Path) -> None:
    found = _found(tmp_path, list(FAMILIAR))
    assert {typed: found[typed] for typed, row in FAMILIAR.items() if row not in found[typed]} == {}


def test_a_pane_of_settings_is_found_by_its_name_and_opened(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await poll();
const seen = [];
for (const [id, name] of PANES) {
  const rows = rowsNow(name);
  const row = rows.find((one) => one.id === `pane ${id}`);
  go("home");
  row?.run();
  await H.advance(0);
  seen.push([name, row?.name, row?.detail, S.page, S.set.pane === id, rows.indexOf(row)]);
}
return seen;
""",
        search="?shell=native",
    )
    assert len(result) == 9
    for name, *seen, place in result:
        assert seen == [name, "Settings", "settings", True]
        assert place == int(name == "Meetings"), name  # the page of that name comes first


def test_why_it_is_slow_says_when_the_model_is_loaded_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
const answer = QUESTIONS.find(([id]) => id === "slow")[3];
return [-1, 1800, 60, 0].map((seconds) => {
  S.settings.options.model_idle_timeout_seconds = seconds;
  return answer().match(/<p>(.*?) can wait/)[1];
});
""",
    )
    assert result == [
        "The first dictation after a start or after 5–30 minutes without one, "
        "depending on available memory",
        "The first dictation after a start or after 30 minutes without one",
        "The first dictation after a start or after 1 minute without one",
        "The first dictation after a start",
    ]


def test_a_row_found_by_its_heading_says_the_heading(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + 'await poll(); return rowsNow("read aloud").map((row) => `${row.name}: ${row.detail}`);',
        search="?shell=native",
    )
    assert result[:3] == [
        "Shortcut: Settings, Keys, Read aloud",
        "Voice: Settings, Keys, Read aloud",
        "Speed: Settings, Keys, Read aloud",
    ]
