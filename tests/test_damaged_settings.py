"""A config.toml with a slip in it: Talkies starts with what can be read, on the safe side, says
which line it is, and never loses the person's file."""

import os
import tomllib
from pathlib import Path

import pytest

from talkies import config as settings
from talkies import outbound, retention, settings_file
from talkies.config import (
    DEFAULT_CONFIG,
    load_config,
    save_dictionaries,
    save_replacements,
    save_setting,
)

GOOD = """[transcription]
language = "de"

[behavior]
paste = false
never_send = false
dictation_audio_retention_days = 14
hold_key = "Alt_R"

[replacements]
"acme" = "ACME"
"""


@pytest.fixture
def path(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(settings_file, "KEPT", {})
    (tmp_path / "talkies").mkdir()
    return tmp_path / "talkies" / "config.toml"


@pytest.mark.parametrize(
    ("was", "slip", "line"),
    [
        ("paste = false", "paste = False", 5),
        ('language = "de"', "language = de", 2),
        ('"acme" = "ACME"', '"acme" = "ACME', 11),
        ("[replacements]", "[replacements", 10),
        ('hold_key = "Alt_R"', "hold_key Alt_R", 8),
    ],
)
def test_one_slip_is_named_and_the_rest_is_used(path, was, slip, line) -> None:
    path.write_text(GOOD.replace(was, slip), encoding="utf-8")
    config = load_config(path)
    (trouble,) = config.troubles
    assert trouble["line"] == line
    assert f"line {line} of its settings file, config.toml" in trouble["text"]
    assert str(path) in trouble["text"]
    kept = [
        config.transcription.language == "de",
        config.behavior.paste is False,
        config.behavior.hold_key == "Alt_R",
        config.replacements == {"acme": "ACME"},
    ]
    assert sum(kept) >= 3  # all but the line with the slip
    assert path.read_text(encoding="utf-8") == GOOD.replace(was, slip)  # as it was left


def test_a_file_that_cant_all_be_read_sends_nothing_and_deletes_nothing(path) -> None:
    path.write_text(GOOD.replace("paste = false", "paste = no"), encoding="utf-8")
    behavior = load_config(path).behavior
    assert behavior.never_send is True and outbound.never() is True
    for key in (*retention.DAYS.values(), retention.WORDS):
        assert getattr(behavior, key) == 0
    assert behavior.mcp_allow_changes is False


def test_what_the_file_asked_to_keep_private_stays_so_when_its_line_cant_be_read(path) -> None:
    path.write_text(
        "[behavior\nkeep_meeting_audio = no\nhide_words_in_menu true\nremember_voices = off\n"
        "context_awareness = false\n",
        encoding="utf-8",
    )
    behavior = load_config(path).behavior
    assert behavior.keep_meeting_audio is False
    assert behavior.hide_words_in_menu is True
    assert behavior.remember_voices is False
    assert behavior.context_awareness is False
    assert behavior.keep_note_audio is True  # not a word about it


def test_settings_below_a_broken_heading_are_never_anothers(path) -> None:
    text = "[transcription]\nlanguage = 'fr'\n[beh avior]\nmodel = 'wrong'\n[snippets]\na = 'b'\n"
    path.write_text(text, encoding="utf-8")
    config = load_config(path)
    assert config.transcription.model == "auto"
    assert config.transcription.language == "fr" and config.snippets == {"a": "b"}
    assert config.troubles[0]["line"] == 3


def test_a_list_or_a_text_that_isnt_closed_is_named_where_it_begins(path) -> None:
    path.write_text(
        '[behavior]\npaste = false\n[modes]\n"Mail" = { apps = ["Mail", "Post"\n\n'
        '[snippets]\n"bye" = """See you\nsoon\n',
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.behavior.paste is False
    assert config.troubles[0]["line"] == 4
    assert "lines 4" in config.troubles[0]["text"]


@pytest.mark.parametrize("slip", ['"client" = \'Client', "['snippets]", '"client" = "Client'])
def test_a_quote_that_isnt_closed_leaves_out_its_own_line(path, slip) -> None:
    path.write_text(f'{GOOD}{slip}\n[styles]\nMail = "formal"\n', encoding="utf-8")
    config = load_config(path)
    (trouble,) = config.troubles
    assert trouble["line"] == GOOD.count("\n") + 1 and "The rest is used" in trouble["text"]
    assert config.replacements == {"acme": "ACME"} and config.behavior.hold_key == "Alt_R"
    assert config.styles["Mail"] == "formal"


def test_a_text_that_isnt_closed_is_found_without_reading_the_file_for_every_word(
    path, monkeypatch
) -> None:
    before = GOOD.split("[replacements]")[0]
    words = "".join(f'"don\'t {i}" = "written {i}"\n' for i in range(400))
    path.write_text(
        f'{before}[snippets]\nsig = """Kind regards\nSam\n[replacements]\n{words}',
        encoding="utf-8",
    )
    reads, loads = [], tomllib.loads
    monkeypatch.setattr(
        settings_file.tomllib, "loads", lambda text: (reads.append(1), loads(text))[1]
    )
    found = settings_file.read(path)
    assert len(found.values["replacements"]) == 400
    assert found.lines[0] == before.count("\n") + 2
    assert len(reads) < 20  # one for every word took 21 seconds with 1,500 of them


def test_the_words_below_a_heading_written_twice_are_counted_as_left_out(path) -> None:
    below = "".join(f'"heard {i}" = "written {i}"\n' for i in range(40))
    path.write_text(f"{GOOD}\n[replacements]\n{below}", encoding="utf-8")
    config = load_config(path)
    (trouble,) = config.troubles
    assert "acme" in config.replacements and "heard 3" not in config.replacements
    assert "can’t read 41 lines, the first of them line 13," in trouble["text"]


@pytest.mark.parametrize("encoding", ["latin-1", "utf-16", "utf-8-sig"])
def test_another_encoding_is_read_and_said(path, encoding) -> None:
    path.write_bytes(GOOD.replace("ACME", "Café").encode(encoding))
    config = load_config(path)
    assert config.replacements == {"acme": "Café"}
    assert config.behavior.paste is False
    assert "isn’t saved as UTF-8" in config.troubles[0]["text"]
    assert config.behavior.never_send is True


def test_noise_is_no_settings_file_and_talkies_starts(path) -> None:
    path.write_bytes(bytes(range(256)) * 40)
    config = load_config(path)
    assert config.behavior.never_send is True and config.behavior.hold_hotkey is True
    assert len(config.troubles) == 1


def test_a_file_talkies_may_not_read_isnt_taken_for_a_damaged_one(path, monkeypatch) -> None:
    path.write_text(GOOD, encoding="utf-8")

    def refused(_path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(settings_file, "read", refused)
    config = load_config(path)
    assert "isn’t allowed to read its settings file" in config.troubles[0]["text"]
    assert "Errno" not in config.troubles[0]["text"]
    assert config.behavior.never_send is True
    with pytest.raises(OSError):
        save_setting("behavior", "paste", True, path)
    assert list(path.parent.iterdir()) == [path]
    assert path.read_text(encoding="utf-8") == GOOD


def test_a_link_to_nothing_keeps_to_the_safe_side(path) -> None:
    path.symlink_to(path.parent / "dotfiles" / "config.toml")
    config = load_config(path)
    assert config.behavior.never_send is True and outbound.never() is True
    assert "a link to a file that isn’t there" in config.troubles[0]["text"]


def test_a_change_through_a_link_to_nothing_stays_on_the_safe_side(path) -> None:
    (path.parent / "dotfiles").mkdir()
    path.symlink_to(path.parent / "dotfiles" / "config.toml")
    save_setting("behavior", "restore_clipboard", False, path)
    config = load_config(path)
    assert path.is_symlink() and config.troubles == []
    assert config.behavior.never_send is True and config.behavior.restore_clipboard is False
    assert config.behavior.dictation_audio_retention_days == 0


@pytest.mark.parametrize(
    "written",
    [
        "behavior.never_send = true\nbehavior.paste = false\n",
        "behavior = { never_send = true, paste = false }\n",
        '# mine\nbehavior."never_send" = true\nbehavior.paste = false # so\n',
    ],
)
def test_a_table_written_in_another_of_tomls_ways_can_be_changed(path, written) -> None:
    path.write_text(f'{written}[audio]\nmicrophone = "default"\n', encoding="utf-8")
    save_setting("behavior", "restore_clipboard", False, path)
    config = load_config(path)
    assert (config.behavior.never_send, config.behavior.paste) == (True, False)
    assert config.behavior.restore_clipboard is False and config.audio.microphone == "default"
    assert config.troubles == []


@pytest.mark.parametrize(
    "written",
    [
        "# mine\nbehavior.never_send = true  # as agreed\nbehavior.paste = false # so\n",
        "# mine\nbehavior = { never_send = true, paste = false } # as agreed, so\n",
    ],
)
def test_what_the_person_noted_beside_such_settings_stays(path, written) -> None:
    path.write_text(f'{written}[audio]\nmicrophone = "default"\n', encoding="utf-8")
    save_setting("behavior", "restore_clipboard", False, path)
    text = path.read_text(encoding="utf-8")
    assert "# mine\n" in text and "# as agreed" in text and "so\n" in text
    assert load_config(path).behavior.never_send is True


def test_a_heading_that_is_a_value_is_kept_as_a_comment_when_something_is_changed(path) -> None:
    path.write_text('behavior = 5\ndictionaries = 3\n[audio]\nmicrophone = "default"\n')
    save_setting("behavior", "restore_clipboard", False, path)
    save_dictionaries({"Acme": {"cube cuddle": "kubectl"}}, path, was={})
    config = load_config(path)
    assert config.behavior.restore_clipboard is False and config.troubles == []
    assert config.behavior.never_send is True  # as it was read before the change
    assert config.dictionaries == {"Acme": {"cube cuddle": "kubectl"}}
    assert "couldn't read this line: behavior = 5" in path.read_text()


def test_words_typed_by_hand_go_with_a_dictionary_that_is_renamed(path) -> None:
    path.write_text('[dictionaries]\n"Acme" = { "cube cuddle" = "kubectl" }\n')
    was = load_config(path).dictionaries
    path.write_text('[dictionaries]\n"Acme" = { "cube cuddle" = "kubectl", "plim see" = "Plimsy" }')
    values = {"Acme Ltd": dict(was["Acme"])}
    save_dictionaries(values, path, was=was, renamed=("Acme", "Acme Ltd"))
    words = {"cube cuddle": "kubectl", "plim see": "Plimsy"}
    assert load_config(path).dictionaries == {"Acme Ltd": words}


def test_a_change_after_that_keeps_the_old_file_and_writes_one_that_can_be_read(path) -> None:
    broken = GOOD.replace("paste = false", "paste = no")
    path.write_text(broken, encoding="utf-8")
    config = load_config(path)
    save_replacements({"acme": "Acme"}, path)
    (kept,) = path.parent.glob("config.damaged-*.toml")
    assert kept.read_text(encoding="utf-8") == broken
    after = load_config(path)
    assert after.troubles == []
    assert after.replacements == {"acme": "Acme"} and after.behavior.hold_key == "Alt_R"
    assert "# Talkies couldn't read this line: paste = no" in path.read_text(encoding="utf-8")
    # Still as Talkies has been since it started: it changes when the person changes it.
    assert after.behavior.never_send is True
    assert after.behavior.dictation_audio_retention_days == 0
    (told,) = settings_file.as_told(config.troubles)
    assert str(kept) in told["text"]
    save_setting("behavior", "paste", False, path)
    assert len(list(path.parent.glob("config.damaged-*.toml"))) == 1  # the once


WRONG = [
    ("paste_where", '"somewhere"', "follow"),
    ("typing_wpm", '"fast"', 40),
    ("other_sound", "3", "leave"),
    ("dictation_audio_retention_days", '"14"', 0),
    ("dictation_text_retention_days", "-1", 0),
    ("never_send", '"no"', True),
    ("keep_note_audio", '"false"', False),
    ("mcp_allow_changes", '"true"', False),
    ("shadow_provider", '"someone"', ""),
    ("cleanup_level", "2", ""),
    ("default_mode", "true", "Everyday"),
    ("max_dictation_minutes", "true", 10),
]


@pytest.mark.parametrize(("key", "written", "used"), WRONG)
def test_a_wrong_value_is_the_default_or_the_safe_one_and_said(path, key, written, used) -> None:
    path.write_text(f"[behavior]\npaste = false\n{key} = {written}\n", encoding="utf-8")
    config = load_config(path)
    assert getattr(config.behavior, key) == used
    assert config.behavior.paste is False
    (trouble,) = config.troubles
    assert trouble["line"] == 3 and key in trouble["text"]
    assert '"' not in trouble["text"]  # what was typed there isn't repeated
    assert outbound.never() is config.behavior.never_send


def test_every_setting_with_a_value_of_another_kind_leaves_talkies_usable(path) -> None:
    fresh = settings.Config()
    for table in ("audio", "transcription", "behavior"):
        for key in type(getattr(fresh, table)).__annotations__:
            default = getattr(getattr(fresh, table), key)
            path.write_text(f"[{table}]\n{key} = [1]\n", encoding="utf-8")
            config = load_config(path)
            assert type(getattr(getattr(config, table), key)) is type(default), key
            assert [one["line"] for one in config.troubles] == [2], key


def test_a_precision_that_settings_doesnt_offer_is_no_mistake(path) -> None:
    path.write_text('[transcription]\ncompute_type = "int16"\n', encoding="utf-8")
    config = load_config(path)
    assert config.transcription.compute_type == "int16" and config.troubles == []


def test_a_heading_that_is_a_value_is_said_and_behavior_is_safe(path) -> None:
    path.write_text("behavior = 3\nsnippets = 'none'\n", encoding="utf-8")
    config = load_config(path)
    assert config.behavior.never_send is True and outbound.never() is True
    assert config.behavior.dictation_audio_retention_days == 0
    assert [one["line"] for one in config.troubles] == [1, 2]


def test_the_file_talkies_writes_has_nothing_to_say(path) -> None:
    path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    config = load_config(path)
    new = settings.TranscriptionConfig(auto_nano=True)  # only a file that names it turns it on
    assert config.troubles == []
    assert config == settings.Config(transcription=new, replacements=config.replacements)
    assert tomllib.loads(DEFAULT_CONFIG)


def test_a_config_that_is_a_link_stays_one_and_its_target_is_written(path, tmp_path) -> None:
    own = tmp_path / "dotfiles" / "talkies.toml"
    own.parent.mkdir()
    own.write_text(GOOD, encoding="utf-8")
    own.chmod(0o640)
    path.symlink_to(os.path.relpath(own, path.parent))
    save_setting("behavior", "paste", True, path)
    assert path.is_symlink()
    assert tomllib.loads(own.read_text(encoding="utf-8"))["behavior"]["paste"] is True
    assert own.stat().st_mode & 0o777 == 0o640
    assert [one.name for one in own.parent.iterdir()] == ["talkies.toml"]
