"""Spoken edits: the parser (strict, whole dictation, English only), the edits themselves, the
checks that the text Talkies pasted is still where it was before anything changes in the app,
and the service: History keeps the text as first pasted."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_service import FakeInjector, service

from talkies import edits, injector
from talkies.edits import apply, parse
from talkies.injector import EditRefused, TextInjector

# ---- the parser ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "kind"),
    [
        ("Delete that.", "delete"),
        ("delete that", "delete"),
        ("Scratch that.", "delete"),
        ("Um, delete that.", "delete"),
        ("Undo that.", "undo"),
        ("Undo.", "undo"),
        ("Delete the last word.", "last_word"),
        ("Delete last sentence", "last_sentence"),
        ("Capitalize that.", "capitalize"),
        ("Capitalise this", "capitalize"),
        ("All caps that.", "uppercase"),
        ("Lowercase that", "lowercase"),
        ("Make that a list.", "list"),
        ("Make this a bulleted list!", "list"),
        ("Make that a numbered list.", "numbered"),
    ],
)
def test_fixed_phrases_are_commands(said: str, kind: str) -> None:
    edit = parse(said)
    assert edit is not None and edit.kind == kind


def test_change_and_replace_carry_what_to_find_and_what_to_write() -> None:
    assert parse("Change Tuesday to Wednesday.").changes == (("Tuesday", "Wednesday"),)
    assert parse("Replace the meeting with a call.").changes == (("the meeting", "a call"),)
    assert parse('Change "5 PM" to "6 PM".').changes == (("5 PM", "6 PM"),)
    # "to" on both sides: each split is kept, the longest find first; the text decides.
    assert parse("Change to do to todo").changes == (("to do", "todo"),)
    assert parse("change go to bed to sleep").changes == (
        ("go to bed", "sleep"),
        ("go", "bed to sleep"),
    )


@pytest.mark.parametrize(
    "said",
    [
        "",
        "Delete that file.",  # more than the phrase
        "Please delete that.",
        "Delete that. Then add the date.",  # two sentences
        "Can you change Tuesday to Wednesday?",
        "I'll change Tuesday to Wednesday",
        "Change of plans.",
        "Change it to blue.",  # nothing to find: an instruction to someone
        "Change that to Wednesday",
        "Change the to a",  # only small words
        "Replace them with new ones",
        "Change to the new API",  # no "to" after something to find
        "Replace the battery",  # no "with"
        "Change the default model to Parakeet in the settings page and then rerun the bench",
        "Change the colour of the button in the corner to blue",  # find too long
        "Make that a list of the things we need",
        "Undo the last commit",
        "Delete the last email from Sam",
        "Scratch that idea",
        "Capitalize the first letter",
        "Make a list",
        "Delete",
        "new line",
        "“Delete that.”",  # someone's words, quoted
        "Undo?",
        "Change Tuesday to Wednesday?",
        "Change is hard to accept.",  # "change" the noun
        "Change will come to us",
        "Change of plans to Friday",
    ],
)
def test_near_misses_are_ordinary_dictations(said: str) -> None:
    assert parse(said) is None


@pytest.mark.parametrize(
    "said",
    [
        "Ändere Dienstag zu Mittwoch.",
        "Lösche das.",
        "Cambia martes a miércoles.",
        "Borra eso.",
        "Supprime ça.",
        "Remplace mardi par mercredi.",
        "それを削除して",
        "Annulla.",
    ],
)
def test_other_languages_are_left_alone(said: str) -> None:
    assert parse(said) is None


# ---- the edits -------------------------------------------------------------------------------


def test_change_finds_whole_words_any_case_and_keeps_the_capital() -> None:
    edit = parse("Change Tuesday to Wednesday.")
    result = apply(edit, "Tuesday works. See you tuesday at noon.")
    assert result.text == "Wednesday works. See you Wednesday at noon."
    assert result.message == "Changed “Tuesday” to “Wednesday”"
    assert result.detail == "In 2 places"
    # "the meeting" at a sentence start keeps its capital; "Tuesdays" is another word.
    replaced = apply(parse("Replace the meeting with a call"), "The meeting is on Tuesdays.")
    assert replaced.text == "A call is on Tuesdays."
    assert apply(parse("Change Tuesday to Wednesday"), "See you Tuesdays.") is None
    # Commas between its words don't hide it.
    assert apply(parse("Change Tuesday at noon to Friday"), "Tuesday, at noon.").text == "Friday."


def test_change_picks_the_split_the_text_holds() -> None:
    edit = parse("Change to do to todo")
    assert apply(edit, "Add it to the to do list.").text == "Add it to the todo list."
    two = parse("change go to bed to sleep")
    assert apply(two, "Time to go to bed.").text == "Time to sleep."
    assert apply(two, "Time to go.").text == "Time to bed to sleep."


def test_deleting_words_and_sentences() -> None:
    assert apply(parse("delete that"), "Meet at noon.").text == ""
    last = apply(parse("Delete the last word."), "Meet at noon tomorrow.")
    assert last.text == "Meet at noon." and last.message == "Deleted “tomorrow”"
    assert apply(parse("Delete the last word."), "Hi.").text == ""
    sentence = apply(parse("Delete the last sentence."), "Meet at noon. Bring snacks.")
    assert sentence.text == "Meet at noon." and sentence.message == "Deleted the last sentence"
    assert apply(parse("Delete the last sentence."), "Meet at noon.").text == ""
    # A sentence can end after its closing quote.
    quoted = apply(parse("Delete the last sentence."), "He said “Go.” Then she left.")
    assert quoted.text == "He said “Go.”"


def test_undo_puts_back_the_version_before_or_takes_the_paste_away() -> None:
    assert apply(parse("undo that"), "Meet Wednesday.", "Meet Tuesday.").text == "Meet Tuesday."
    gone = apply(parse("undo"), "Meet Tuesday.")
    assert gone.text == "" and gone.detail == "Paste removed"


def test_case_and_lists() -> None:
    assert apply(parse("capitalize that"), "the fox don't run").text == "The Fox Don't Run"
    assert apply(parse("all caps that"), "ship it").text == "SHIP IT"
    assert apply(parse("lowercase that"), "Ship It").text == "ship it"
    same = apply(parse("capitalize that"), "Ship It")
    assert same.text == "Ship It" and same.message == "Nothing to change"
    bullets = apply(parse("make that a list"), "Milk, eggs and bread.")
    assert bullets.text == "- Milk\n- Eggs\n- Bread" and bullets.detail == "3 items"
    numbered = apply(parse("make that a numbered list"), "Call Sam. Email the team.")
    assert numbered.text == "1. Call Sam\n2. Email the team"
    one = apply(parse("make that a list"), "Call Sam.")
    assert one.text == "Call Sam." and one.message == "Not a list"


# ---- the checks before anything changes in the app -------------------------------------------


def test_keystrokes_count_characters_as_an_editor_steps_over_them() -> None:
    assert injector._keystrokes("abc") == 3
    assert injector._keystrokes("café") == 4
    assert injector._keystrokes("café") == 4  # e and a combining accent
    assert injector._keystrokes("👍🏽 ok") == 4
    assert injector._keystrokes("👩‍👩‍👧 ok") == 4
    assert injector._keystrokes("🇬🇧🇫🇷") == 2
    assert injector._utf16_length("a👍") == 3


class _Mac:
    """The Mac edges: the app in front, Accessibility, and a focused field's text."""

    def __init__(self, monkeypatch, value: str | None, cursor: int | None = None, app="TextEdit"):
        self.value, self.app = value, app
        self.cursor = len((value or "").encode("utf-16-le")) // 2 if cursor is None else cursor
        self.selected = 0
        self.keys: list[str] = []
        self.pasted: list[str] = []
        monkeypatch.setattr(injector, "IS_MACOS", True)
        monkeypatch.setattr("talkies.macos.frontmost_app", lambda: ("42", self.app))
        monkeypatch.setattr("talkies.macos.permissions", lambda: {"accessibility": True})
        monkeypatch.setattr(injector, "_mac_focused_text", self.focused)
        monkeypatch.setattr(injector, "_mac_select", self.select)
        self.element = "field"  # what has the focus now
        self.selection: str | None = None  # what the app says is selected, once selected
        monkeypatch.setattr(injector, "_mac_focused_element", lambda _pid: self.element)
        monkeypatch.setattr(injector, "_same_element", lambda a, b: a is not None and a == b)
        monkeypatch.setattr(injector, "_mac_selected_text", lambda _element: self.selection)
        monkeypatch.setattr(injector, "_press_mac_key", lambda code: self.keys.append(str(code)))
        monkeypatch.setattr(
            injector,
            "_press_mac_arrow",
            lambda code, shift=False, times=1: self.keys.append(
                f"{'shift+' if shift else ''}{code}x{times}"
            ),
        )
        monkeypatch.setattr(TextInjector, "capture_target", lambda _self: "42")
        # Where the keyboard is, as Accessibility would read it from this fake field.
        monkeypatch.setattr(
            TextInjector,
            "capture_destination",
            lambda _self, target: injector.Destination(
                target,
                field=self.element if self.value else None,
                span=(self.cursor, self.selected) if self.value else None,
            ),
        )
        monkeypatch.setattr(
            TextInjector, "inject", lambda _self, text, **_kw: self.pasted.append(text) or False
        )

    def focused(self, _pid):
        if not self.value:  # as Accessibility: no text, or an empty field
            return None
        return self.element, self.value, self.cursor, self.selected

    def select(self, _element, location, length) -> bool:
        self.cursor, self.selected = location, length
        encoded = self.value.encode("utf-16-le")
        if self.selection is None or length == 0:
            self.selection = encoded[2 * location : 2 * (location + length)].decode("utf-16-le")
        return True


def test_mac_selects_the_pasted_text_through_accessibility_and_pastes_over_it(
    monkeypatch,
) -> None:
    mac = _Mac(monkeypatch, "Dear Sam, 👋 meet Tuesday.")
    how = TextInjector().replace_typed("👋 meet Tuesday.", "👋 meet Wednesday.", target="42")
    assert how == "accessibility"
    assert (mac.cursor, mac.selected) == (10, 16)  # UTF-16: the emoji is two
    assert mac.pasted == ["👋 meet Wednesday."] and mac.keys == []


def test_mac_deletes_with_the_delete_key(monkeypatch) -> None:
    mac = _Mac(monkeypatch, "Meet Tuesday.")
    TextInjector().replace_typed("Meet Tuesday.", "", target="42")
    assert mac.pasted == [] and mac.keys == [str(injector._DELETE_KEYCODE)]


@pytest.mark.parametrize(
    ("value", "cursor", "selected", "app", "reason"),
    [
        ("Meet Tuesday. And more I typed", None, 0, "TextEdit", "The text has changed"),
        ("Meet Tuesday. Then", 13, 0, "TextEdit", None),  # cursor right after it: fine
        ("Meet Tuesday.", 4, 0, "TextEdit", "The text has changed"),  # cursor moved
        ("Meet Tuesday.", None, 3, "TextEdit", "Text is selected"),
        ("", None, 0, "TextEdit", "The text has changed"),  # sent: the field is empty
        ("Meet Tuesday.", None, 0, "Terminal", "Not in a terminal"),
    ],
)
def test_mac_refuses_when_the_text_is_not_just_before_the_cursor(
    monkeypatch, value, cursor, selected, app, reason
) -> None:
    mac = _Mac(monkeypatch, value, cursor, app)
    mac.selected = selected
    if value == "":
        # An empty field shows no text through Accessibility: the keys check it, and fail.
        monkeypatch.setattr(TextInjector, "copy_selection", lambda _self: None)
    refused_ok = reason in {"The text has changed", "Not in a terminal"}
    if reason is None:
        TextInjector().replace_typed("Meet Tuesday.", "Meet Wednesday.", target="42")
        assert mac.pasted == ["Meet Wednesday."]
        return
    with pytest.raises(EditRefused, match=reason) as refused:
        TextInjector().replace_typed("Meet Tuesday.", "Meet Wednesday.", target="42")
    assert refused.value.paste is refused_ok  # a plain cursor: the words may go in as said
    assert mac.pasted == []
    if value != "":
        assert mac.keys == []  # Accessibility answered: no key was pressed


def test_mac_refuses_another_field_or_a_selection_it_did_not_make(monkeypatch) -> None:
    mac = _Mac(monkeypatch, "Meet Tuesday.")
    with pytest.raises(EditRefused, match="another field") as refused:
        TextInjector().replace_typed("Meet Tuesday.", "x", target="42", field="the other field")
    assert refused.value.paste is False and mac.pasted == []
    # The app selects something else than asked (or focus moved to another field meanwhile):
    # the cursor goes back, nothing is pasted.
    mac.selection = "Tuesday."
    with pytest.raises(EditRefused, match="select"):
        TextInjector().replace_typed("Meet Tuesday.", "x", target="42", field="field")
    assert mac.pasted == [] and (mac.cursor, mac.selected) == (13, 0)


def test_mac_delete_is_not_pressed_once_another_app_is_in_front(monkeypatch) -> None:
    mac = _Mac(monkeypatch, "Meet Tuesday.")
    fronts = iter(["42", "7"])  # in front when checked, then not when Delete is due
    monkeypatch.setattr(TextInjector, "capture_target", lambda _self: next(fronts))
    with pytest.raises(injector.FocusChanged):
        TextInjector().replace_typed("Meet Tuesday.", "", target="42")
    assert mac.keys == []


def test_another_app_in_front_is_refused(monkeypatch) -> None:
    _Mac(monkeypatch, "Meet Tuesday.")
    with pytest.raises(EditRefused, match="Another app"):
        TextInjector().replace_typed("Meet Tuesday.", "x", target="7")


def test_mac_password_field_is_refused(monkeypatch) -> None:
    mac = _Mac(monkeypatch, "secret")

    def secure(_pid):
        raise EditRefused("Not in a password field")

    monkeypatch.setattr(injector, "_mac_focused_text", secure)
    with pytest.raises(EditRefused, match="password"):
        TextInjector().replace_typed("secret", "x", target="42")
    assert mac.keys == [] and mac.pasted == []


def test_without_accessibility_text_the_keys_select_it_and_check_the_selection(
    monkeypatch,
) -> None:
    mac = _Mac(monkeypatch, None)  # an app that shows no text through Accessibility
    copies = iter([None, "Meet Tuesday."])  # nothing selected first, then what Shift+Left took
    monkeypatch.setattr(TextInjector, "copy_selection", lambda _self: next(copies))
    assert TextInjector().replace_typed("Meet Tuesday.", "Meet Wed.", target="42") == "keys"
    assert mac.keys == [f"shift+{injector._LEFT_KEYCODE}x13"]
    assert mac.pasted == ["Meet Wed."]


def test_keys_put_the_cursor_back_when_the_selection_differs(monkeypatch) -> None:
    mac = _Mac(monkeypatch, None)
    copies = iter([None, "et Tuesday. Hi"])
    monkeypatch.setattr(TextInjector, "copy_selection", lambda _self: next(copies))
    with pytest.raises(EditRefused, match="changed"):
        TextInjector().replace_typed("Meet Tuesday.", "x", target="42")
    assert mac.keys == [f"shift+{injector._LEFT_KEYCODE}x13", f"{injector._RIGHT_KEYCODE}x1"]
    assert mac.pasted == []


def test_keys_never_start_from_a_selection_or_accept_near_text(monkeypatch) -> None:
    # Shift+Left would shrink a selection already there into a match: never start from one.
    mac = _Mac(monkeypatch, None)
    monkeypatch.setattr(TextInjector, "copy_selection", lambda _self: "ABCxxx")
    with pytest.raises(EditRefused, match="selected") as refused:
        TextInjector().replace_typed("ABC", "x", target="42")
    assert refused.value.paste is False and mac.keys == [] and mac.pasted == []
    assert not injector._same_text("a\u00a0b", "a b")
    assert not injector._same_text(" Meet", "Meet")
    assert injector._same_text("a\r\nb", "a\nb")


def test_keys_never_check_text_on_several_lines(monkeypatch) -> None:
    mac = _Mac(monkeypatch, None)
    with pytest.raises(EditRefused, match="several lines"):
        TextInjector().replace_typed("- Milk\n- Eggs", "x", target="42")
    assert mac.keys == []


def test_linux_selects_with_xdotool_and_refuses_terminals(monkeypatch) -> None:
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setattr(TextInjector, "capture_target", lambda _self: "0x1")
    monkeypatch.setattr(injector.shutil, "which", lambda _name: "/usr/bin/tool")
    commands: list[list[str]] = []

    def run(command, **_kwargs):
        commands.append(command)
        return injector.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(injector, "_run", run)
    pasted: list[str] = []
    monkeypatch.setattr(TextInjector, "inject", lambda _self, text, **_kw: pasted.append(text))
    copies = iter([None, "Meet Tuesday."])
    monkeypatch.setattr(TextInjector, "copy_selection", lambda _self: next(copies))
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _target: "ctrl+v")
    assert TextInjector().replace_typed("Meet Tuesday.", "Meet Wed.", target="0x1") == "keys"
    expected = ["xdotool", "key", "--clearmodifiers", "--delay", "2", "--repeat", "13"]
    assert commands[0][:7] == expected
    assert commands[0][-1] == "shift+Left" and pasted == ["Meet Wed."]

    commands.clear()
    monkeypatch.setattr(injector, "active_window_paste_shortcut", lambda _target: "ctrl+shift+v")
    with pytest.raises(EditRefused, match="terminal"):
        TextInjector().replace_typed("Meet Tuesday.", "x", target="0x1")
    assert commands == []


@pytest.mark.parametrize(
    ("app", "said", "pasted_as_said"),
    [("org.gnome.TextEditor", "Wayland", False), ("gnome-terminal-server", "terminal", True)],
)
def test_wayland_apps_are_left_alone(monkeypatch, app, said, pasted_as_said) -> None:
    """xdotool's keys never arrive there: the command was pasted after the text it was about."""

    target = f"wayland:7:{app}"
    monkeypatch.setattr(injector, "IS_MACOS", False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(TextInjector, "capture_target", lambda _self: target)
    pressed: list[object] = []
    monkeypatch.setattr(injector, "_run", lambda command, **_kw: pressed.append(command))
    monkeypatch.setattr(injector.wayland, "press", pressed.append)
    with pytest.raises(EditRefused, match=said) as refused:
        TextInjector().replace_typed("Meet Tuesday.", "Meet Wed.", target=target)
    assert pressed == [] and refused.value.paste is pasted_as_said


# ---- the service -----------------------------------------------------------------------------


class FieldInjector(FakeInjector):
    """A text field in the app in front: pastes go in at the end, where the cursor is, and an
    edit is made only when what it replaces ends the text (as replace_typed checks)."""

    def __init__(self) -> None:
        super().__init__()
        self.field = ""
        self.front = "42"
        self.edits: list[tuple[str, str]] = []

    def capture_target(self) -> str:
        return self.front

    def inject(self, text: str, **kwargs) -> bool:
        self.field += text
        return super().inject(text, **kwargs)

    selected = False  # the user selected something in the field
    checked = 0

    def typed_in_place(self, old: str, *, target: str | None, field=None) -> bool:
        self.checked += 1
        self._check(old, target)
        return True

    def _check(self, old: str, target: str | None) -> None:
        if target != self.front:
            raise EditRefused("Another app is in front")
        if self.selected:
            raise EditRefused("Text is selected")
        if not self.field.endswith(old):
            raise EditRefused("The text has changed", paste=True)

    def replace_typed(self, old: str, new: str, *, target: str | None, field=None) -> str:
        self._check(old, target)
        self.field = self.field[: len(self.field) - len(old)] + new
        self.edits.append((old, new))
        return "accessibility"


def _edit_service(tmp_path: Path, monkeypatch, *, on: bool = True):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.spoken_edits = on
    instance.injector = FieldInjector()
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "TextEdit")
    return instance, states


def _say(instance, said: str) -> dict:
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    return instance.handle({"command": "stop"})


def _row(instance, transcript_id):
    row = instance.store.get(transcript_id)
    return row, json.loads(row["metadata_json"])


def test_a_change_edits_the_text_and_history_keeps_what_was_said(
    tmp_path: Path, monkeypatch
) -> None:
    instance, states = _edit_service(tmp_path, monkeypatch)
    first = _say(instance, "Let's meet on Tuesday at noon.")
    rows = len(instance.store.recent(50))
    done = _say(instance, "Change Tuesday to Wednesday.")
    assert done["status"] == "edited" and done["transcript_id"] == first["transcript_id"]
    assert instance.injector.field == "Let's meet on Wednesday at noon."
    assert states[-1] == {
        "kind": "done",
        "message": "Changed “Tuesday” to “Wednesday”",
        "detail": "",
    }
    row, metadata = _row(instance, first["transcript_id"])
    assert row["text"] == "Let's meet on Wednesday at noon." and row["status"] == "pasted"
    assert not row["edited_at"]  # not the user's fix: never learnt from
    assert metadata["spoken_edit"] == {
        "original": "Let's meet on Tuesday at noon.",
        "edits": ["Change Tuesday to Wednesday"],
    }
    assert len(instance.store.recent(50)) == rows  # the command is no dictation of its own
    assert done["audio_path"] is None

    # Undo goes back one step, then takes the paste away.
    _say(instance, "Undo that.")
    assert instance.injector.field == "Let's meet on Tuesday at noon."
    assert _row(instance, first["transcript_id"])[0]["text"] == "Let's meet on Tuesday at noon."
    _say(instance, "Undo that.")
    assert instance.injector.field == ""
    row, metadata = _row(instance, first["transcript_id"])
    assert row["status"] == "cancelled" and metadata["spoken_edit"]["deleted"] is True
    assert row["text"] == "Let's meet on Tuesday at noon."  # kept, to restore
    # Nothing left to edit: "undo that" is a dictation again.
    again = _say(instance, "Undo that.")
    assert again["status"] == "pasted" and instance.injector.field == "Undo that."


def test_use_what_you_said_puts_history_back(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch)
    first = _say(instance, "Milk, eggs and bread.")
    _say(instance, "Make that a list.")
    assert instance.injector.field == "- Milk\n- Eggs\n- Bread"
    instance.handle(
        {
            "command": "transform_transcript",
            "transcript_id": first["transcript_id"],
            "action": "undo_edit",
        }
    )
    row, metadata = _row(instance, first["transcript_id"])
    assert row["text"] == "Milk, eggs and bread." and metadata["spoken_edit"]["undone"] is True


def test_text_changed_since_the_paste_pastes_the_words_as_said(tmp_path: Path, monkeypatch) -> None:
    instance, states = _edit_service(tmp_path, monkeypatch)
    first = _say(instance, "Meet on Tuesday.")
    instance.injector.field += " I typed this."
    done = _say(instance, "Capitalize that.")
    assert done["status"] == "pasted" and done["transcript_id"] != first["transcript_id"]
    assert instance.injector.field == "Meet on Tuesday. I typed this.Capitalize that."
    assert states[-1]["message"] == "Pasted as spoken"
    assert states[-1]["detail"] == "Not edited: the text has changed"
    assert _row(instance, done["transcript_id"])[1]["spoken_edit_refused"] == (
        "The text has changed"
    )
    assert _row(instance, first["transcript_id"])[0]["text"] == "Meet on Tuesday."
    # "Delete that" on its own was always taken back (backtrack): still nothing pasted, and
    # the pill says why it wasn't an edit.
    instance.injector.field += " More."  # typed after "Capitalize that." went in
    field = instance.injector.field
    assert _say(instance, "Delete that.")["status"] == "empty"
    assert instance.injector.field == field
    assert states[-1] == {
        "kind": "quiet",
        "message": "Not edited",
        "detail": "The text has changed",
    }


def test_with_text_selected_nothing_is_pasted_and_the_words_are_kept(
    tmp_path: Path, monkeypatch
) -> None:
    # Pasting the words instead would replace the selection: nothing goes into the app.
    instance, states = _edit_service(tmp_path, monkeypatch)
    _say(instance, "meet on tuesday.")
    instance.injector.selected = True
    done = _say(instance, "Capitalize that.")
    assert done["status"] == "saved" and instance.injector.field == "meet on tuesday."
    assert states[-1] == {"kind": "quiet", "message": "Not edited", "detail": "Text is selected"}
    row, metadata = _row(instance, done["transcript_id"])
    assert row["text"] == "Capitalize that." and row["status"] == "saved"
    assert metadata["spoken_edit_refused"] == "Text is selected"


def test_the_two_minutes_count_from_the_dictation_and_press_enter_ends_them(
    tmp_path: Path, monkeypatch
) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    _say(instance, "Meet on Tuesday.")
    pasted_at = instance._typed.at
    _say(instance, "Change Tuesday to Wednesday.")
    assert instance._typed.at == pasted_at
    _say(instance, "Press enter.")  # sends what is there
    assert instance._typed is None


def test_only_within_two_minutes_in_the_same_app(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch)
    _say(instance, "Meet on Tuesday.")
    instance.injector.front = "99"  # another app
    assert _say(instance, "Undo that.")["status"] == "pasted"
    instance.injector.front = "42"
    _say(instance, "Meet on Tuesday.")
    instance._typed.at -= edits.EDIT_WINDOW_SECONDS + 1
    assert _say(instance, "Undo that.")["status"] == "pasted"
    assert instance.injector.edits == []


def test_a_change_whose_words_are_not_there_is_a_dictation(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch)
    _say(instance, "The button is red.")
    done = _say(instance, "Change the colour to blue.")
    assert done["status"] == "pasted" and instance.injector.edits == []
    assert instance.injector.field.endswith("Change the colour to blue.")


def test_nothing_to_change_pastes_nothing(tmp_path: Path, monkeypatch) -> None:
    instance, states = _edit_service(tmp_path, monkeypatch)
    _say(instance, "Call Sam.")
    done = _say(instance, "Make that a list.")
    assert done["status"] == "unchanged" and instance.injector.field == "Call Sam."
    assert instance.injector.checked == 1  # said only once the text was found still there
    assert states[-1] == {
        "kind": "quiet",
        "message": "Not a list",
        "detail": "Needs two or more items",
    }


def test_switched_off_or_sent_with_press_enter_it_is_dictation(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _edit_service(tmp_path, monkeypatch, on=False)
    _say(instance, "Meet on Tuesday.")
    assert _say(instance, "Undo that.")["status"] == "pasted"
    instance.config.behavior.spoken_edits = True
    instance.config.behavior.press_enter_command = True
    _say(instance, "Meet on Tuesday. Press enter.")
    assert instance._typed is None
    assert _say(instance, "Undo that.")["status"] == "pasted"
    assert instance.injector.edits == []


def test_spoken_edits_is_a_switch_off_by_default(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.config.behavior.spoken_edits is False
    assert instance.set_option("spoken_edits", True)["value"] is True
    assert instance.config.behavior.spoken_edits is True


# ---- with the user's dictionary --------------------------------------------------------------


def _with_words(tmp_path: Path, monkeypatch, replacements: dict[str, str]):
    instance, states = _edit_service(tmp_path, monkeypatch)
    instance.config.replacements = replacements
    return instance, states


def test_a_change_writes_the_dictionarys_word(tmp_path: Path, monkeypatch) -> None:
    words = {"Kestrevo": "Kestrevo", "tavern grid": "TavrinGrid"}
    instance, states = _with_words(tmp_path, monkeypatch, words)
    _say(instance, "Send it to Tuesday.")
    assert _say(instance, "Change Tuesday to Kestrevoe.")["status"] == "edited"
    assert instance.injector.field == "Send it to Kestrevo."
    assert states[-1]["message"] == "Changed “Tuesday” to “Kestrevo”"
    assert _say(instance, "Replace Kestrevo with tavern grid.")["status"] == "edited"
    assert instance.injector.field == "Send it to TavrinGrid."


def test_a_change_finds_the_word_as_the_dictionary_wrote_it(tmp_path: Path, monkeypatch) -> None:
    words = {"Kestrevo": "Kestrevo", "tavern grid": "TavrinGrid"}
    instance, _states = _with_words(tmp_path, monkeypatch, words)
    # Both were misheard, and are in the text as the dictionary spells them.
    _say(instance, "Ask Kestrevoe about the tavern grid today.")
    assert instance.injector.field == "Ask Kestrevo about the TavrinGrid today."
    assert _say(instance, "Change Kestrevoe to Sam.")["status"] == "edited"
    assert _say(instance, "Change tavern grid to budget.")["status"] == "edited"
    assert instance.injector.field == "Ask Sam about the Budget today."


def test_what_was_said_is_looked_for_first(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _with_words(tmp_path, monkeypatch, {})
    _say(instance, "The tavern grid is not TavrinGrid.")
    instance.config.replacements = {"tavern grid": "TavrinGrid"}  # added since
    assert _say(instance, "Change tavern grid to old map.")["status"] == "edited"
    assert instance.injector.field == "The old map is not TavrinGrid."


def test_a_word_the_dictionary_writes_small_stays_small(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _with_words(tmp_path, monkeypatch, {"tav control": "tavctl"})
    _say(instance, "Run Tuesday now.")
    _say(instance, "Change Tuesday to tav control.")
    assert instance.injector.field == "Run tavctl now."


def test_a_change_leaves_the_dictionary_out_where_it_is_off(tmp_path: Path, monkeypatch) -> None:
    instance, _states = _with_words(tmp_path, monkeypatch, {"Kestrevo": "Kestrevo"})
    instance.config.behavior.spell_vocabulary = False
    _say(instance, "Send it to Tuesday.")
    _say(instance, "Change Tuesday to Kestrevoe.")
    assert instance.injector.field == "Send it to Kestrevoe."
