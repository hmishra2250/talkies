from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import memory_pressure as memory
from talkies.config import load_config


@pytest.fixture(autouse=True)
def reset_pressure_cache(monkeypatch):
    monkeypatch.setattr(memory, "_checked_at", None)
    monkeypatch.setattr(memory, "_pressure", False)


@pytest.mark.parametrize("device", ["auto", "cpu", "cuda"])
@pytest.mark.parametrize("pressure,timeout", [(False, 1800), (True, 300)])
def test_adaptive_releases_only_after_idle_threshold(
    tmp_path, monkeypatch, device, pressure, timeout
):
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.device = device
    instance.config.transcription.model_idle_timeout_seconds = memory.ADAPTIVE
    instance._last_model_activity = 100
    monkeypatch.setattr(memory, "_under_pressure", lambda: pressure)
    assert not instance.should_release_model(now=100 + timeout - 0.1)
    assert instance.should_release_model(now=100 + timeout)


@pytest.mark.parametrize("timeout", [0, 300, 1800, 7200])
def test_fixed_settings_and_never_do_not_read_pressure(tmp_path, monkeypatch, timeout):
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = timeout
    instance._last_model_activity = 100
    monkeypatch.setattr(
        memory, "_under_pressure", lambda: pytest.fail("fixed policy read pressure")
    )
    assert instance.should_release_model(now=10000) is (timeout != 0)
    if timeout:
        assert not instance.should_release_model(now=100 + timeout - 0.1)


@pytest.mark.parametrize(
    "blocker",
    [
        "active",
        "_finishing",
        "_retrying",
        "_writing_up",
        "_separating",
        "files",
        "questions",
        "download",
    ],
)
def test_active_work_prevents_pressure_check_and_release(tmp_path, monkeypatch, blocker):
    instance = service(tmp_path, monkeypatch)
    instance.config.transcription.model_idle_timeout_seconds = memory.ADAPTIVE
    if blocker in ("files", "questions", "download"):
        monkeypatch.setattr(
            instance,
            blocker,
            SimpleNamespace(
                **{{"files": "busy", "questions": "waiting", "download": "running"}[blocker]: True}
            ),
        )
    else:
        monkeypatch.setattr(instance, blocker, True)
    monkeypatch.setattr(memory, "_under_pressure", lambda: pytest.fail("busy model read pressure"))
    assert not instance.should_release_model(now=10000)


def test_adaptive_applies_to_a_loaded_meeting_model(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber = SimpleNamespace(loaded=False)
    instance.config.transcription.model_idle_timeout_seconds = memory.ADAPTIVE
    instance._last_model_activity = 100
    monkeypatch.setattr(instance, "_meeting_loaded", lambda: True)
    monkeypatch.setattr(memory, "_under_pressure", lambda: True)
    assert instance.should_release_model(now=400)
    monkeypatch.setattr(instance, "_meeting_loaded", lambda: False)
    assert not instance.should_release_model(now=400)


def test_pressure_is_cached_briefly_and_recovers(monkeypatch):
    readings = iter([True, False])
    times = iter([10, 14.9, 15, 19.9])
    monkeypatch.setattr(memory.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(memory, "_under_pressure", lambda: next(readings))
    assert [memory.idle_seconds(-1) for _ in range(4)] == [300, 300, 1800, 1800]


@pytest.mark.parametrize(
    "level,expected", [(1, False), (2, True), (4, True), (0, False), (9, False)]
)
def test_mac_reads_dispatch_pressure_levels(monkeypatch, level, expected):
    def read(name, level_pointer, size_pointer, new_value, new_size):
        assert name == b"kern.memorystatus_vm_pressure_level"
        assert new_value is None and new_size == 0
        ctypes.cast(level_pointer, ctypes.POINTER(ctypes.c_uint32))[0] = level
        return 0

    class Sysctl:
        def __call__(self, *args):
            return read(*args)

    monkeypatch.setattr(memory.ctypes, "CDLL", lambda *_: SimpleNamespace(sysctlbyname=Sysctl()))
    monkeypatch.setattr(memory.sys, "platform", "darwin")
    assert memory._under_pressure() is expected


@pytest.mark.parametrize("failure", ["missing", "error", "size"])
def test_mac_unavailable_pressure_falls_back_to_normal(monkeypatch, failure):
    class Sysctl:
        def __call__(self, _name, _level, size, _new_value, _new_size):
            if failure == "size":
                ctypes.cast(size, ctypes.POINTER(ctypes.c_size_t))[0] = 0
                return 0
            return -1

    lib = SimpleNamespace() if failure == "missing" else SimpleNamespace(sysctlbyname=Sysctl())
    monkeypatch.setattr(memory.ctypes, "CDLL", lambda *_: lib)
    monkeypatch.setattr(memory.sys, "platform", "darwin")
    assert memory.idle_seconds(-1) == 1800


def test_mac_library_failure_falls_back_to_normal(monkeypatch):
    def unavailable(*_args):
        raise OSError("unavailable")

    monkeypatch.setattr(memory.ctypes, "CDLL", unavailable)
    monkeypatch.setattr(memory.sys, "platform", "darwin")
    assert memory.idle_seconds(-1) == 1800


@pytest.mark.parametrize(
    "contents,expected",
    [
        ("MemTotal: 1000 kB\nMemAvailable: 100 kB\nMemFree: 0 kB\n", True),
        ("MemTotal: 1000 kB\nMemAvailable: 101 kB\nMemFree: 0 kB\n", False),
        ("MemTotal: 1000 kB\nMemAvailable: 0 kB\n", True),
        ("MemTotal: 0 kB\nMemAvailable: 0 kB\n", False),
        ("MemTotal: 1000 kB\nMemAvailable: -1 kB\n", False),
        ("MemTotal: 1000 kB\nMemAvailable: 1001 kB\n", False),
        ("MemTotal: 1000 kB\nMemFree: 0 kB\n", False),
        ("MemTotal: 1000 kB\nMemAvailable: bad kB\n", False),
        ("MemTotal: 1000 kB\nMemAvailable: 1 MB\n", False),
        ("unavailable", False),
    ],
)
def test_linux_uses_available_not_free_memory(monkeypatch, contents, expected):
    monkeypatch.setattr(memory.sys, "platform", "linux")
    monkeypatch.setattr(Path, "read_text", lambda *_args, **_kwargs: contents)
    assert memory._under_pressure() is expected


def test_linux_unreadable_pressure_falls_back_to_normal(monkeypatch):
    def unreadable(*_args, **_kwargs):
        raise PermissionError("unavailable")

    monkeypatch.setattr(memory.sys, "platform", "linux")
    monkeypatch.setattr(Path, "read_text", unreadable)
    assert memory.idle_seconds(-1) == 1800


def test_unsupported_system_uses_normal_timeout(monkeypatch):
    monkeypatch.setattr(memory.sys, "platform", "other")
    assert memory.idle_seconds(-1) == 1800


@pytest.mark.parametrize("value", [-1, 0, 300, 1800, 7200])
def test_idle_policy_setting_round_trip_preserves_other_config(tmp_path, monkeypatch, value):
    instance = service(tmp_path, monkeypatch)
    instance.set_option("model_idle_timeout_seconds", value)
    assert instance.config.transcription.model_idle_timeout_seconds == value
    config = load_config()
    assert config.transcription.model_idle_timeout_seconds == value
    assert config.transcription.model == "auto"


@pytest.mark.parametrize("value", [-2, -0.5, True, "Adaptive"])
def test_invalid_idle_settings_are_rejected(tmp_path, monkeypatch, value):
    instance = service(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        instance.set_option("model_idle_timeout_seconds", value)
    assert instance.config.transcription.model_idle_timeout_seconds == 1800
