"""scripts/check-microphone.py, as far as it goes without a microphone: which one it would record,
and that nothing it generates itself can open one."""

import importlib.util
import sys
from pathlib import Path

import pytest

from talkies import audio
from talkies.config import AudioConfig

SCRIPT = Path(__file__).parents[1] / "scripts" / "check-microphone.py"


@pytest.fixture
def check():
    spec = importlib.util.spec_from_file_location("check_microphone", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("chosen", "listed", "recorded"),
    [
        ("Desk Microphone", [], "Desk Microphone"),
        ("auto", ["Best Microphone", "Another"], "Best Microphone"),
        ("auto", [], "default"),
        ("default", ["Best Microphone"], "default"),
    ],
)
def test_it_records_the_microphone_talkies_would(
    check, tmp_path: Path, monkeypatch, chosen: str, listed: list[str], recorded: str
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "talkies").mkdir()
    config = tmp_path / "talkies" / "config.toml"
    config.write_text(f'[audio]\nmicrophone = "{chosen}"\n')
    devices = [{"value": name, "label": name, "kind": "usb"} for name in listed]
    monkeypatch.setattr(audio, "input_devices", lambda: devices)
    monkeypatch.setattr(
        audio, "automatic_microphone", lambda found: (found[0] if found else None, "")
    )
    before = config.read_text()
    assert check.chosen_microphone() == recorded
    assert config.read_text() == before


def test_before_talkies_is_set_up_it_records_what_a_new_talkies_would(
    check, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(audio, "input_devices", lambda: [])
    default = AudioConfig().microphone
    expected = "default" if default == audio.AUTOMATIC_MICROPHONE else default
    assert check.chosen_microphone() == expected


@pytest.mark.skipif(sys.platform != "darwin", reason="the script is for the Mac")
def test_generated_sound_without_a_test_input_is_refused(check, monkeypatch, capsys) -> None:
    monkeypatch.setattr(check, "build", lambda *_a, **_k: pytest.fail("built"))
    monkeypatch.setattr(sys, "argv", ["check", "--generated=--device default"])
    with pytest.raises(SystemExit):
        check.main()
    assert "would open the microphone" in capsys.readouterr().err
