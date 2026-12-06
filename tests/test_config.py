from pathlib import Path

from talkies.config import load_config, save_hold_key, save_replacements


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
    from talkies.platform import IS_MACOS

    expected = "Fn" if IS_MACOS else "Control_R"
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


def test_the_default_config_names_the_background() -> None:
    import tomllib

    from talkies.config import DEFAULT_CONFIG

    assert tomllib.loads(DEFAULT_CONFIG)["window"] == {"background": "rich"}
