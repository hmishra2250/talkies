"""A Chromium child finishing its profile must not make a successful UI check fail."""

from __future__ import annotations

import errno
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check-onboarding.py"


@pytest.fixture
def checks():
    spec = importlib.util.spec_from_file_location("onboarding_checks", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_profile_cleanup_retries_only_the_shutdown_race(checks, monkeypatch, tmp_path):
    profile = tmp_path / "work"
    (profile / "browser/Default").mkdir(parents=True)
    remove = checks.shutil.rmtree
    attempts, pauses = [], []

    def finishing(path):
        attempts.append(path)
        if len(attempts) < 3:
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path / "browser/Default"))
        remove(path)

    monkeypatch.setattr(checks.shutil, "rmtree", finishing)
    monkeypatch.setattr(checks.time, "sleep", pauses.append)
    checks.remove_work(profile)
    assert len(attempts) == 3
    assert pauses == [0.1, 0.2]
    assert not profile.exists()


def test_profile_cleanup_has_a_fixed_retry_limit(checks, monkeypatch, tmp_path):
    error = OSError(errno.ENOTEMPTY, "Directory not empty")
    attempts, pauses = [], []

    def never_finishes(path):
        attempts.append(path)
        raise error

    monkeypatch.setattr(checks.shutil, "rmtree", never_finishes)
    monkeypatch.setattr(checks.time, "sleep", pauses.append)
    with pytest.raises(OSError) as raised:
        checks.remove_work(tmp_path)
    assert raised.value is error
    assert len(attempts) == 5
    assert pauses == [0.1, 0.2, 0.4, 0.8]


@pytest.mark.parametrize("error_number", [errno.EACCES, errno.EIO, errno.ENOENT])
def test_unrelated_cleanup_errors_are_immediate(checks, monkeypatch, tmp_path, error_number):
    error = OSError(error_number, "Cleanup failed")
    attempts, pauses = [], []

    def denied(path):
        attempts.append(path)
        raise error

    monkeypatch.setattr(checks.shutil, "rmtree", denied)
    monkeypatch.setattr(checks.time, "sleep", pauses.append)
    with pytest.raises(OSError) as raised:
        checks.remove_work(tmp_path)
    assert raised.value is error
    assert attempts == [tmp_path]
    assert pauses == []


def test_scenario_failure_is_preserved_when_cleanup_also_fails(checks, monkeypatch, tmp_path):
    monkeypatch.setattr(checks.tempfile, "mkdtemp", lambda **_: str(tmp_path))
    failure = RuntimeError("The setup button did not become available")
    cleanup = PermissionError(errno.EACCES, "Permission denied")

    def denied(_path):
        raise cleanup

    monkeypatch.setattr(checks, "remove_work", denied)
    with pytest.raises(RuntimeError) as raised, checks.scenario_directory("onboarding"):
        raise failure
    assert raised.value is failure
    assert len(failure.__notes__) == 1
    assert str(cleanup) in failure.__notes__[0]


def test_scenario_failure_still_cleans_its_work(checks, monkeypatch, tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.setattr(checks.tempfile, "mkdtemp", lambda **_: str(folder))
    failure = RuntimeError("The setup button did not become available")
    with pytest.raises(RuntimeError) as raised, checks.scenario_directory("onboarding") as work:
        assert work == folder
        (work / "profile").write_text("invented profile")
        raise failure
    assert raised.value is failure
    assert not folder.exists()


def test_each_successful_scenario_uses_its_own_cleaned_directory(checks, monkeypatch, tmp_path):
    monkeypatch.setattr(checks.sys, "argv", [str(SCRIPT), str(tmp_path / "results")])
    monkeypatch.setattr(checks.shutil, "which", lambda name: "/invented/" + name)
    seen = []

    def scenario(_browser, output, work, name):
        assert output == tmp_path / "results"
        assert work.is_dir()
        assert all(not previous.exists() for previous, _ in seen)
        (work / "browser").mkdir()
        seen.append((work, name))

    monkeypatch.setattr(checks, "check_scenario", scenario)
    checks.main()
    assert [name for _, name in seen] == ["onboarding", "everyday-mac", "everyday-gnome"]
    assert len({work for work, _ in seen}) == 3
    assert all(not work.exists() for work, _ in seen)


def test_cleanup_failure_alone_keeps_the_run_failed(checks, monkeypatch, tmp_path):
    monkeypatch.setattr(checks.tempfile, "mkdtemp", lambda **_: str(tmp_path))
    error = OSError(errno.ENOTEMPTY, "Directory still in use")

    def unfinished(_path):
        raise error

    monkeypatch.setattr(checks, "remove_work", unfinished)
    with pytest.raises(OSError) as raised, checks.scenario_directory("onboarding"):
        pass
    assert raised.value is error


def test_main_keeps_the_first_failure_and_does_not_start_the_next_scenario(
    checks, monkeypatch, tmp_path
):
    monkeypatch.setattr(checks.sys, "argv", [str(SCRIPT), str(tmp_path / "results")])
    monkeypatch.setattr(checks.shutil, "which", lambda name: "/invented/" + name)
    failure = RuntimeError("Missing setup button")
    seen = []

    def scenario(_browser, _output, work, name):
        seen.append((work, name))
        raise failure

    monkeypatch.setattr(checks, "check_scenario", scenario)
    with pytest.raises(RuntimeError) as raised:
        checks.main()
    assert raised.value is failure
    assert len(seen) == 1 and seen[0][1] == "onboarding"
    assert not seen[0][0].exists()


def test_wait_for_chrome_handles_an_empty_or_partial_port_file(checks, monkeypatch, tmp_path):
    port = tmp_path / "DevToolsActivePort"
    writes = iter(["", "5050\n", "5050\n/devtools/browser/ready"])
    monkeypatch.setattr(checks.time, "sleep", lambda _: port.write_text(next(writes)))
    assert checks.browser_endpoint(port, lambda: None) == ("5050", "/devtools/browser/ready")


def test_wait_for_chrome_stops_on_exit_or_timeout(checks, monkeypatch, tmp_path):
    port = tmp_path / "DevToolsActivePort"
    port.write_text("5050\n")
    with pytest.raises(RuntimeError, match="Chromium"):
        checks.browser_endpoint(port, lambda: 1)
    ticks = iter([0, 21])
    monkeypatch.setattr(checks.time, "monotonic", lambda: next(ticks))
    with pytest.raises(RuntimeError, match="Chromium"):
        checks.browser_endpoint(port, lambda: None)
