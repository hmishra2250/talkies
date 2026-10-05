from pathlib import Path

import pytest

from talkies import resources
from talkies.resources import SystemPaths, read_power, read_snapshot


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def _laptop(tmp_path: Path, *, online: str, status: str) -> SystemPaths:
    sys_root, proc = tmp_path / "sys", tmp_path / "proc"
    _write(sys_root / "class/power_supply/ADP1/type", "Mains")
    _write(sys_root / "class/power_supply/ADP1/online", online)
    battery = sys_root / "class/power_supply/BAT1"
    _write(battery / "type", "Battery")
    _write(battery / "status", status)
    _write(battery / "capacity", "42")
    _write(battery / "current_now", "2000000")
    _write(battery / "voltage_now", "15000000")
    _write(proc / "meminfo", "MemTotal: 16000000 kB\nMemAvailable: 6000000 kB\n"
           "SwapTotal: 8000000 kB\nSwapFree: 6000000 kB")
    _write(proc / "pressure/memory", "some avg10=12.50 avg60=1.00 avg300=0.10 total=1\n"
           "full avg10=0.00 avg60=0.00 avg300=0.00 total=0")
    _write(proc / "pressure/cpu", "some avg10=0.36 avg60=0.10 avg300=0.00 total=2")
    gpu = sys_root / "bus/pci/devices/0000:01:00.0"
    _write(gpu / "vendor", "0x10de")
    _write(gpu / "class", "0x030000")
    _write(gpu / "power/runtime_status", "suspended")
    _write(sys_root / "devices/system/cpu/cpu0/thermal_throttle/package_throttle_count", "5")
    _write(sys_root / "devices/system/cpu/cpu1/thermal_throttle/package_throttle_count", "7")
    return SystemPaths(sys=sys_root, proc=proc)


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch) -> None:
    monkeypatch.setattr(resources, "power_profile", lambda **_: "balanced")
    monkeypatch.setattr(resources, "cpu_temperature", lambda: 60.0)


def test_battery_laptop_with_suspended_gpu_never_calls_nvml(tmp_path: Path, monkeypatch) -> None:
    paths = _laptop(tmp_path, online="0", status="Discharging")

    def fail() -> None:
        raise AssertionError("NVML must not be queried while the GPU is suspended")

    monkeypatch.setattr(resources, "nvml_details", fail)
    snapshot = read_snapshot(paths)
    assert snapshot.on_ac is False
    assert snapshot.battery_pct == 42
    assert snapshot.battery_power_w == pytest.approx(30.0)
    assert snapshot.ram_available_mb == 5859
    assert snapshot.swap_used_mb == 1953
    assert snapshot.memory_pressure == 12.5
    assert snapshot.cpu_pressure == 0.36
    assert snapshot.cpu_throttle_count == 12
    assert snapshot.gpu.present and snapshot.gpu.runtime_status == "suspended"
    assert snapshot.gpu.awake is False and snapshot.gpu.probed is False


def test_awake_gpu_is_probed(tmp_path: Path, monkeypatch) -> None:
    paths = _laptop(tmp_path, online="1", status="Charging")
    (paths.sys / "bus/pci/devices/0000:01:00.0/power/runtime_status").write_text("active\n")
    monkeypatch.setattr(
        resources, "nvml_details", lambda: {"probed": True, "free_mb": 7000, "total_mb": 8188}
    )
    snapshot = read_snapshot(paths)
    assert snapshot.on_ac is True
    assert snapshot.gpu.probed and snapshot.gpu.free_mb == 7000


def test_desktop_without_battery_is_on_ac(tmp_path: Path) -> None:
    assert read_power(SystemPaths(sys=tmp_path / "sys", proc=tmp_path / "proc")) == (
        True,
        None,
        None,
    )


def test_laptop_without_mains_node_uses_battery_status(tmp_path: Path) -> None:
    paths = _laptop(tmp_path, online="0", status="Discharging")
    for name in ("type", "online"):
        (paths.sys / "class/power_supply/ADP1" / name).unlink()
    on_ac, percent, _power = read_power(paths)
    assert on_ac is False and percent == 42
