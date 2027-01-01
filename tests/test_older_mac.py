"""CI's job on the oldest macOS runner (scripts/check-older-mac.py)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("older", ROOT / "scripts/check-older-mac.py")
older = importlib.util.module_from_spec(spec)
spec.loader.exec_module(older)

DOCTOR = "✓ pbcopy\n✗ Talkies.app\n✓ PyObjC\nDaemon: not running\n"


def test_every_module_of_the_mac_is_loaded():
    names = older.modules()
    assert {"talkies.macos_app", "talkies.macos_window", "talkies.systap"} <= set(names)
    assert "talkies.__main__" not in names  # it would run the command


def test_a_module_that_does_not_load_is_named(tmp_path):
    (tmp_path / "fine.py").write_text("")
    (tmp_path / "newer.py").write_text("raise ImportError('Symbol not found: _OnlyOn26')")
    env = {"PYTHONPATH": str(tmp_path)}
    assert older.unloaded(["fine"], env) == ""
    said = older.unloaded(["fine", "newer"], env)
    assert said.startswith("newer doesn't load") and "_OnlyOn26" in said
    (tmp_path / "newer.py").write_text("import os; os._exit(134)")  # as dyld ends a process
    assert older.unloaded(["fine", "newer"], env).startswith("newer doesn't load (exit 134)")


def test_doctor_may_only_miss_what_this_install_has_not():
    assert older.unwell(DOCTOR) == []
    assert older.unwell(DOCTOR + "✗ PyObjC\n") == ["✗ PyObjC"]
    assert older.unwell("✓ pbcopy\nThe checks stopped: OSError\n") == [
        "The checks stopped: OSError",
        "It didn't finish",
    ]


def test_the_job_has_no_secrets_and_runs_on_the_oldest_mac():
    text = (ROOT / ".github/workflows/ci.yml").read_text()
    job = text.split("\n  older-macos:\n")[1].split("\n  onboarding:\n")[0]
    assert "runs-on: macos-15\n" in job and "scripts/check-older-mac.py" in job
    assert "secrets." not in job and "permissions:" not in job  # the file's: contents, read
    assert "\npermissions:\n  contents: read\n" in text
