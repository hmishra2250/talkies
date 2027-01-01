import contextlib
import errno
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from test_service import service

from talkies import config as settings
from talkies.config import config_dir, load_config, save_hold_key, save_replacements


def test_partial_config_keeps_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[transcription]
model = "distil-large-v3"

[behavior]
paste = false

[replacements]
"acme" = "ACME"
""",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.transcription.model == "distil-large-v3"
    assert config.transcription.beam_size == 1
    assert config.transcription.offline is True
    assert config.transcription.model_idle_timeout_seconds == 1800
    assert config.behavior.paste is False
    assert config.behavior.restore_clipboard is True
    assert config.replacements == {"acme": "ACME"}


def test_save_replacements_preserves_other_settings(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[behavior]\npaste = false\n\n[replacements]\n"old" = "OLD"\n',
        encoding="utf-8",
    )
    save_replacements({"talkies": "Talkies", "C++": "C plus plus"}, path)
    config = load_config(path)
    assert config.behavior.paste is False
    assert config.replacements == {"C++": "C plus plus", "talkies": "Talkies"}


def test_save_hold_key_preserves_other_settings(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[behavior]\npaste = false\nhold_key = "Control_R"\n\n[replacements]\n"acme" = "ACME"\n',
        encoding="utf-8",
    )
    save_hold_key("Super_L+Shift_L+F23", path)
    config = load_config(path)
    assert config.behavior.hold_key == "Super_L+Shift_L+F23"
    assert config.behavior.paste is False
    assert config.replacements == {"acme": "ACME"}
    assert path.read_text(encoding="utf-8").count("hold_key =") == 1


def test_save_hold_key_adds_missing_behavior_section(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[audio]\nmicrophone = "default"\n', encoding="utf-8")
    save_hold_key("keycode:207", path)
    assert load_config(path).behavior.hold_key == "keycode:207"


def test_default_hold_key_is_fn_on_macos_and_right_control_on_linux() -> None:
    from talkies.config import DEFAULT_CONFIG, DEFAULT_HOLD_KEY

    # Not platform.IS_MACOS, which conftest.py makes the same on both systems.
    expected = "Fn" if sys.platform == "darwin" else "Control_R"
    assert expected == DEFAULT_HOLD_KEY
    assert f'hold_key = "{DEFAULT_HOLD_KEY}"' in DEFAULT_CONFIG


def test_the_old_idle_default_is_upgraded_but_other_values_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[transcription]\nmodel_idle_timeout_seconds = 60\n", encoding="utf-8")
    assert load_config(path).transcription.model_idle_timeout_seconds == 1800
    path.write_text("[transcription]\nmodel_idle_timeout_seconds = 300\n", encoding="utf-8")
    assert load_config(path).transcription.model_idle_timeout_seconds == 300
    path.write_text("[transcription]\nmodel_idle_timeout_seconds = 0\n", encoding="utf-8")
    assert load_config(path).transcription.model_idle_timeout_seconds == 0


def test_cpu_threads_leave_two_cores_free_between_four_and_eight(monkeypatch) -> None:
    from talkies import transcriber

    for cores, threads in ((4, 4), (8, 6), (10, 8), (32, 8)):
        monkeypatch.setattr(transcriber.os, "cpu_count", lambda cores=cores: cores)
        assert transcriber.cpu_threads() == threads
    assert transcriber.cpu_threads(3) == 3


def test_snippets_keep_line_breaks_and_other_settings(tmp_path: Path) -> None:
    from talkies.config import save_snippets

    path = tmp_path / "config.toml"
    path.write_text(
        '[behavior]\npaste = false\n\n[replacements]\n"acme" = "ACME"\n', encoding="utf-8"
    )
    snippets = {"sign off": "Best,\nSam — “Talkies”", "my link": 'https://x.example/?a="1"'}
    save_snippets(snippets, path)
    config = load_config(path)
    assert config.snippets == snippets
    assert config.replacements == {"acme": "ACME"} and config.behavior.paste is False


def test_saving_snippets_keeps_a_table_whose_header_has_a_comment(tmp_path: Path) -> None:
    from talkies.config import save_setting, save_snippets

    path = tmp_path / "config.toml"
    path.write_text(
        '[snippets]\n"a" = "b"\n\n[replacements] # user dictionary\n"acme" = "ACME"\n'
        "\n[behavior]  # mine\npaste = false\n",
        encoding="utf-8",
    )
    save_snippets({"my link": "https://x.example"}, path)
    save_setting("behavior", "paste", True, path)
    config = load_config(path)
    assert config.snippets == {"my link": "https://x.example"}
    assert config.replacements == {"acme": "ACME"} and config.behavior.paste is True
    assert "# user dictionary" in path.read_text(encoding="utf-8")


def test_the_window_background_defaults_to_rich_and_is_saved_alone(tmp_path: Path) -> None:
    from talkies.config import save_background

    path = tmp_path / "config.toml"
    path.write_text('[behavior]\npaste = false\n\n[replacements]\n"a" = "b"\n')
    assert load_config(path).window.background == "rich"
    save_background("subtle", path)
    config = load_config(path)
    assert config.window.background == "subtle"
    assert config.behavior.paste is False and config.replacements == {"a": "b"}
    save_background("off", path)
    assert load_config(path).window.background == "off"
    assert path.read_text().count("[window]") == 1


def test_an_unknown_background_is_refused_and_read_as_rich(tmp_path: Path) -> None:
    import pytest

    from talkies.config import save_background

    path = tmp_path / "config.toml"
    path.write_text('[window]\nbackground = "neon"\n')
    assert load_config(path).window.background == "rich"
    with pytest.raises(ValueError):
        save_background("neon", path)
    assert "neon" in path.read_text()  # left as it was


def test_meeting_channels_are_mixed_unless_set_apart(tmp_path: Path) -> None:
    import tomllib

    from talkies.config import DEFAULT_CONFIG

    assert tomllib.loads(DEFAULT_CONFIG)["behavior"]["separate_channels"] is False
    assert load_config(tmp_path / "missing.toml").behavior.separate_channels is False
    path = tmp_path / "config.toml"
    path.write_text("[behavior]\nseparate_channels = true\n", encoding="utf-8")
    assert load_config(path).behavior.separate_channels is True


def test_the_live_panel_opens_by_itself_only_when_turned_on(tmp_path: Path) -> None:
    import tomllib

    from talkies.config import DEFAULT_CONFIG, SWITCHES, section_of, switch_values

    assert tomllib.loads(DEFAULT_CONFIG)["behavior"]["open_live_panel"] is False
    missing = load_config(tmp_path / "missing.toml")
    assert missing.behavior.open_live_panel is False
    # A switch the window changes without a restart, kept in [behavior].
    assert "open_live_panel" in SWITCHES and section_of("open_live_panel") == "behavior"
    assert switch_values(missing)["open_live_panel"] is False
    path = tmp_path / "config.toml"
    path.write_text("[behavior]\nopen_live_panel = true\n", encoding="utf-8")
    assert load_config(path).behavior.open_live_panel is True
    assert switch_values(load_config(path))["open_live_panel"] is True


def test_the_default_config_names_the_background() -> None:
    import tomllib

    from talkies.config import DEFAULT_CONFIG

    assert tomllib.loads(DEFAULT_CONFIG)["window"] == {"background": "rich"}


def test_talkies_folders_and_files_become_the_owners_alone(tmp_path, monkeypatch) -> None:
    import stat

    from talkies import config

    for name, folder in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_RUNTIME_DIR", "run"),
    ):
        monkeypatch.setenv(name, str(tmp_path / folder))
    # What an older Talkies left under umask 022.
    recordings = tmp_path / "data/talkies/recordings"
    recordings.mkdir(parents=True, mode=0o755)
    (tmp_path / "data/talkies").chmod(0o755)
    wav = recordings / "a.wav"
    wav.write_bytes(b"x")
    wav.chmod(0o644)
    tool = tmp_path / "data/talkies/bin/helper"
    tool.parent.mkdir()
    tool.write_bytes(b"x")
    tool.chmod(0o755)
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("x")
    elsewhere.chmod(0o644)
    (recordings / "link").symlink_to(elsewhere)

    config.ensure_user_dirs()
    config.secure_user_dirs()

    def mode(path):
        return stat.S_IMODE(path.lstat().st_mode)

    for folder in config.user_dirs():
        assert mode(folder) == 0o700, folder
    assert mode(recordings) == 0o700
    assert mode(wav) == 0o600
    assert mode(config.config_dir() / "config.toml") == 0o600
    assert mode(tool) == 0o755  # the helper apps Talkies builds are left as they are
    assert mode(elsewhere) == 0o644  # a link out of Talkies' folders is not followed


def test_the_dashboard_key_is_written_for_the_owner_alone(tmp_path, monkeypatch) -> None:
    import os
    import stat

    from talkies import config

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    previous = os.umask(0o022)
    try:
        path = config.write_dashboard_token("a" * 43)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert config.read_dashboard_token() == "a" * 43
    path.write_text("short\n")
    assert config.read_dashboard_token() is None
    assert [p.name for p in path.parent.iterdir()] == ["dashboard-token"]  # no temporary left


def test_the_dashboard_port_is_written_for_the_owner_alone(tmp_path, monkeypatch) -> None:
    # The Mac window takes the dashboard's address from this file, never from a caller.
    import os
    import stat

    from talkies import config

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    previous = os.umask(0o022)
    try:
        path = config.write_dashboard_port(51234)
    finally:
        os.umask(previous)
    assert path == tmp_path / "state" / "talkies" / "dashboard-port"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == "51234\n"
    assert [p.name for p in path.parent.iterdir()] == ["dashboard-port"]  # no temporary left


def test_rewrites_by_app_are_off_until_one_is_saved_and_keep_the_rest(tmp_path: Path) -> None:
    from talkies.config import DEFAULT_CONFIG, save_transforms

    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG)
    fresh = load_config(path)
    assert fresh.transforms == {} and fresh.behavior.transform_timeout_seconds == 4
    assert load_config(tmp_path / "missing.toml").transforms == {}

    slack = 'Turn this into a short, friendly "Slack" message'
    save_transforms({"Slack": slack, "Microsoft Outlook": "A short email"}, path)
    saved = load_config(path)
    assert saved.transforms == {"Slack": slack, "Microsoft Outlook": "A short email"}
    # Everything around the table is as it was, comments included.
    assert saved.styles == fresh.styles and saved.replacements == fresh.replacements
    assert "# Exact, case-insensitive phrase substitutions" in path.read_text()
    save_transforms({}, path)
    assert load_config(path).transforms == {}
    assert load_config(path).styles == fresh.styles


def test_blank_rewrites_are_ignored_and_the_timeout_is_read(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[behavior]\ntransform_timeout_seconds = 2.5\n\n[transforms]\n"Slack" = " Shorter "\n'
        '"Mail" = ""\n'
    )
    config = load_config(path)
    assert config.transforms == {"Slack": "Shorter"}
    assert config.behavior.transform_timeout_seconds == 2.5


def test_speaker_separation_defaults_to_auto_and_is_read(tmp_path: Path) -> None:
    import tomllib

    from talkies.config import DEFAULT_CONFIG

    assert tomllib.loads(DEFAULT_CONFIG)["behavior"]["speaker_separation"] == "auto"
    path = tmp_path / "config.toml"
    path.write_text("[behavior]\nseparate_speakers = true\n", encoding="utf-8")
    assert load_config(path).behavior.speaker_separation == "auto"
    path.write_text('[behavior]\nspeaker_separation = "classic"\n', encoding="utf-8")
    assert load_config(path).behavior.speaker_separation == "classic"


def test_automatic_meeting_analysis_defaults_on_and_can_be_disabled(tmp_path, monkeypatch) -> None:
    import tomllib

    assert settings.Config().behavior.auto_analyze_meetings is True
    assert tomllib.loads(settings.DEFAULT_CONFIG)["behavior"]["auto_analyze_meetings"] is True
    instance = service(tmp_path, monkeypatch)
    for on in (False, True):
        result = instance.set_option("auto_analyze_meetings", on)
        assert result["ok"] and instance.config.behavior.auto_analyze_meetings is on
        assert load_config().behavior.auto_analyze_meetings is on


def test_existing_settings_enable_automatic_analysis_without_a_migration(tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[behavior]\nnotes_provider = "codex-cli"\n', encoding="utf-8")
    config = load_config(path)
    assert config.behavior.auto_analyze_meetings is True
    assert config.behavior.notes_provider == "codex-cli"
    assert "auto_analyze_meetings" not in settings.MODE_SWITCHES


def test_meeting_timezone_defaults_to_est_and_saves_named_zones(tmp_path, monkeypatch) -> None:
    import tomllib

    assert settings.Config().behavior.meeting_timezone == ""
    assert tomllib.loads(settings.DEFAULT_CONFIG)["behavior"]["meeting_timezone"] == ""
    instance = service(tmp_path, monkeypatch)
    for zone in ("America/New_York", "Asia/Kolkata", "UTC", "EST", ""):
        result = instance.set_option("meeting_timezone", zone)
        assert result["ok"] and instance.config.behavior.meeting_timezone == zone
        assert load_config().behavior.meeting_timezone == zone
        assert settings.option_values(instance.config)["meeting_timezone"] == zone


@pytest.mark.parametrize("zone", ["Mars/Olympus", "/etc/localtime", "../UTC", "Asia/../UTC"])
def test_invalid_meeting_timezone_keeps_the_previous_setting(tmp_path, monkeypatch, zone) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.set_option("meeting_timezone", "Asia/Kolkata")
    before = (settings.config_dir() / "config.toml").read_bytes()
    with pytest.raises(ValueError, match="valid meeting time zone"):
        instance.set_option("meeting_timezone", zone)
    assert instance.config.behavior.meeting_timezone == "Asia/Kolkata"
    assert (settings.config_dir() / "config.toml").read_bytes() == before


@pytest.mark.parametrize("writers", ["the service's", "a command's in the terminal too"])
def test_two_settings_saved_at_once_are_both_kept(tmp_path: Path, monkeypatch, writers) -> None:
    """Each save writes the whole file: one that began earlier must not undo the other."""

    if writers != "the service's":  # another process has a lock of its own
        monkeypatch.setattr(settings, "_SAVING", contextlib.nullcontext())
    path, write = tmp_path / "config.toml", settings._atomic_write_toml
    second = threading.Thread(
        target=settings.save_setting, args=("behavior", "never_send", True, path)
    )

    def slow(target: Path, content: str) -> None:
        if not second.ident:  # the first has read the file, and is about to write it
            second.start()
            second.join(0.3)
        write(target, content)

    monkeypatch.setattr(settings, "_atomic_write_toml", slow)
    settings.save_replacements({"talkys": "Talkies"}, path)
    second.join(60)
    saved = load_config(path)
    assert saved.behavior.never_send is True and saved.replacements == {"talkys": "Talkies"}


def test_a_save_the_disk_has_no_room_for_leaves_the_file_and_nothing_else(
    tmp_path: Path, monkeypatch
) -> None:
    path, made = tmp_path / "own/config.toml", tempfile.NamedTemporaryFile
    settings.save_setting("behavior", "never_send", True, path)
    was = path.read_bytes()

    def full(*args, **how):
        handle = made(*args, **how)

        def write(_text) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        handle.write = write
        return handle

    monkeypatch.setattr(settings.tempfile, "NamedTemporaryFile", full)
    with pytest.raises(OSError, match="No space"):
        settings.save_setting("behavior", "never_send", False, path)
    assert path.read_bytes() == was and list(path.parent.iterdir()) == [path]


BY_HAND = """
[replacements]
"by hand" = "ByHand"
"was one" = "Changed by hand"

[snippets]
"my sign off" = "By hand"

[styles]
"Notes" = "casual"

[transforms]
"Notes" = "By hand"

[named_transforms]
"By hand" = "Make it short"

[transform_keys]
"By hand" = "Control+Alt+B"

[project_words_off]
"by hand" = "ByHand"

[dictionaries]
"Atlas" = { "by hand" = "ByHand" }
"Hand made" = { "one" = "One" }

[modes]
"By hand" = { level = "exact" }
"Atlas work" = { level = "light", cues = "By hand" }
"""


def test_lines_written_by_hand_while_talkies_runs_outlast_a_save_from_the_window(
    tmp_path: Path, monkeypatch
) -> None:
    talkies = service(tmp_path, monkeypatch)
    talkies.config.replacements = {"was one": "One", "gone": "Gone"}
    talkies.config.dictionaries = {"Atlas": {}}
    talkies.config.modes = {"Atlas work": {"level": "light"}}
    path = config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BY_HAND.replace('"by hand" =', '"gone" = "Gone"\n"by hand" =', 1))

    talkies.add_replacements({"window": "Window"}, remove=["gone"])
    talkies.update_snippet("my address", "1 Example Street")
    talkies.set_app_style("Mail", "formal")
    talkies.update_transform("Mail", "Be brief")
    talkies.update_named_transform("Shorter", "Make it shorter")
    talkies.project_words.leave("window", "Window")
    talkies.modes.dictionary("Borealis", {"bore alice": "Borealis"}, adding=True)
    talkies.modes.update("Atlas work", {"dictionaries": ["Atlas"]})

    saved = load_config(path)
    assert saved.replacements == {
        "by hand": "ByHand",
        "was one": "Changed by hand",
        "window": "Window",
    }
    assert set(saved.snippets) == {"my sign off", "my address"}
    assert saved.styles["Notes"] == "casual" and saved.styles["Mail"] == "formal"
    assert set(saved.transforms) == {"Notes", "Mail"}
    assert {"By hand", "Shorter"} <= set(saved.named_transforms)
    assert saved.transform_keys["By hand"] == "Control+Alt+B"
    assert set(saved.project_words_off) == {"by hand", "window"}
    assert saved.dictionaries == {
        "Atlas": {"by hand": "ByHand"},
        "Hand made": {"one": "One"},
        "Borealis": {"bore alice": "Borealis"},
    }
    assert saved.modes["By hand"] == {"level": "exact"}
    assert saved.modes["Atlas work"]["dictionaries"] == ["Atlas"]
    assert saved.modes["Atlas work"]["cues"] == "By hand"


def test_what_the_window_changes_too_is_as_the_window_has_it(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[replacements]\n"Both" = "By hand"\n"new" = "By hand"\n')
    was = {"both": "Before", "Both": "Before"}
    save_replacements({"Both": "Window", "New": "Window"}, path, was=was)
    assert load_config(path).replacements == {"Both": "Window", "New": "Window"}
    # One with a slip in it is kept beside the new one, which has what could be read of it.
    slip = '[replacements]\nBoth = Window\n"typed" = "By hand"\n'
    path.write_text(slip)
    save_replacements({"one": "One"}, path, was={})
    assert load_config(path).replacements == {"one": "One", "typed": "By hand"}
    (kept,) = tmp_path.glob("config.damaged-*.toml")
    assert kept.read_text() == slip


@pytest.mark.parametrize("value", [None, False, True])
def test_reinstall_preserves_existing_recording_tone_preference(tmp_path, monkeypatch, value):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    path = config_dir() / "config.toml"
    path.parent.mkdir(parents=True)
    body = "[behavior]\npaste = false\n"
    if value is not None:
        body += f"sound_cues = {str(value).lower()}\n"
    path.write_text(body)
    settings.ensure_user_dirs()
    assert path.read_text() == body
    assert load_config(path).behavior.sound_cues is (value is True)


def test_fresh_install_has_recording_tones_and_keeps_voice_prompts_optional(tmp_path, monkeypatch):
    for env, folder in [
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_RUNTIME_DIR", "run"),
    ]:
        monkeypatch.setenv(env, str(tmp_path / folder))
    assert load_config().behavior.sound_cues
    settings.ensure_user_dirs()
    saved = load_config()
    assert saved.behavior.sound_cues
    assert not saved.behavior.spoken_cues and not saved.behavior.meeting_prompts


def test_invalid_timezone_in_file_reports_the_problem_and_falls_back_to_est(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[behavior]\nmeeting_timezone = "America/New_Yrok"\n')
    cfg = load_config(path)
    assert cfg.behavior.meeting_timezone == ""
    assert len(cfg.troubles) == 1 and "meeting_timezone" in str(cfg.troubles[0])
