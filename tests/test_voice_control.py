from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from talkies.cli import build_parser

ROOT = Path(__file__).resolve().parents[1] / "integrations" / "talon"


def adapter(monkeypatch, executable):
    notices = []
    mod = SimpleNamespace(setting=lambda *_a, **_k: None, action_class=lambda cls: cls)
    fake = SimpleNamespace(
        Module=lambda: mod,
        app=SimpleNamespace(notify=notices.append),
        settings=SimpleNamespace(get=lambda _: str(executable)),
    )
    monkeypatch.setitem(sys.modules, "talon", fake)
    spec = importlib.util.spec_from_file_location("talkies_talon_sample", ROOT / "talkies.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, notices


def test_all_voice_controls_are_valid_and_have_no_shell_arguments(monkeypatch, tmp_path):
    executable = tmp_path / "my talkies"
    executable.touch()
    executable.chmod(0o700)
    module, notices = adapter(monkeypatch, executable)
    spoken = re.findall(r'user.talkies_control\("([^"]+)"\)', (ROOT / "talkies.talon").read_text())
    assert set(spoken) == set(module.COMMANDS)
    ran = []
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda argv, **kw: ran.append((argv, kw)) or SimpleNamespace(returncode=0),
    )
    for command in spoken:
        build_parser().parse_args(module.COMMANDS[command])
        assert module._busy.acquire(blocking=False)
        module._run(str(executable), module.COMMANDS[command])
    assert not notices
    for argv, kwargs in ran:
        assert argv[0] == str(executable) and kwargs.get("shell", False) is False
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["timeout"] == 5
    with pytest.raises(ValueError):
        module.Actions.talkies_control("start; rm something")


def test_invalid_executable_and_busy_requests_do_not_run(monkeypatch, tmp_path):
    module, notices = adapter(monkeypatch, "talkies")
    monkeypatch.setattr(
        module.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected subprocess")
    )
    module.Actions.talkies_control("start")
    assert notices and "absolute path" in notices[-1]
    executable = tmp_path / "talkies"
    executable.touch()
    executable.chmod(0o700)
    module.settings.get = lambda _: str(executable)
    module._busy.acquire()
    module.Actions.talkies_control("stop")
    assert "still finishing" in notices[-1]
    module._busy.release()


def test_failed_command_releases_lock_and_reports_no_private_output(monkeypatch, tmp_path):
    module, notices = adapter(monkeypatch, tmp_path / "talkies")

    def fail(*_a, **_kw):
        raise subprocess.TimeoutExpired("SECRET", 5, output="private text")

    monkeypatch.setattr(module.subprocess, "run", fail)
    module._busy.acquire()
    module._run("unused", ("pause",))
    assert module._busy.acquire(blocking=False)
    module._busy.release()
    assert notices and "SECRET" not in str(notices) and "private text" not in str(notices)
