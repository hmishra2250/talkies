"""Cheap, point-in-time readings of the resources that decide which model can run.

Everything here is read on demand (when a recording starts, or around a benchmark run);
nothing polls in the background. NVML is only touched when sysfs says the NVIDIA GPU is
already awake, because querying a runtime-suspended GPU wakes it and costs battery.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

NVIDIA_VENDOR = "0x10de"
PROFILE_CACHE_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class SystemPaths:
    sys: Path = Path("/sys")
    proc: Path = Path("/proc")


@dataclass(frozen=True, slots=True)
class GpuState:
    present: bool = False
    pci_address: str | None = None
    # "active", "suspended" or None when the kernel does not report runtime PM.
    runtime_status: str | None = None
    probed: bool = False
    name: str | None = None
    total_mb: int | None = None
    free_mb: int | None = None
    used_mb: int | None = None
    utilization_pct: int | None = None
    power_w: float | None = None
    energy_mj: int | None = None
    hardware_slowdown: bool | None = None
    processes: tuple[tuple[int, int], ...] = ()

    @property
    def awake(self) -> bool:
        return self.present and self.runtime_status != "suspended"


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    taken_at: float
    on_ac: bool
    battery_pct: float | None
    battery_power_w: float | None
    power_profile: str
    ram_available_mb: int | None
    ram_total_mb: int | None
    swap_used_mb: int | None
    memory_pressure: float
    cpu_pressure: float
    cpu_throttle_count: int | None
    cpu_governor: str | None
    cpu_turbo_disabled: bool | None
    cpu_temperature_c: float | None
    gpu: GpuState = field(default_factory=GpuState)

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["gpu"]["processes"] = [list(item) for item in self.gpu.processes]
        return data


_profile_cache: tuple[float, str] | None = None


def read_snapshot(
    paths: SystemPaths | None = None,
    *,
    probe_gpu: bool | None = None,
) -> ResourceSnapshot:
    """Read the current state.

    ``probe_gpu=None`` probes NVML only when the GPU is already awake; ``True`` probes
    regardless (benchmarks, where the GPU is about to be used anyway); ``False`` never does.
    """

    paths = paths or SystemPaths()
    on_ac, battery_pct, battery_power = read_power(paths)
    memory = _meminfo(paths)
    gpu = read_gpu(paths, probe=probe_gpu)
    return ResourceSnapshot(
        taken_at=time.time(),
        on_ac=on_ac,
        battery_pct=battery_pct,
        battery_power_w=battery_power,
        power_profile=power_profile(),
        ram_available_mb=_kb_to_mb(memory.get("MemAvailable")),
        ram_total_mb=_kb_to_mb(memory.get("MemTotal")),
        swap_used_mb=_kb_to_mb(
            memory["SwapTotal"] - memory["SwapFree"]
            if "SwapTotal" in memory and "SwapFree" in memory
            else None
        ),
        memory_pressure=pressure(paths, "memory"),
        cpu_pressure=pressure(paths, "cpu"),
        cpu_throttle_count=cpu_throttle_count(paths),
        cpu_governor=_read(paths.sys / "devices/system/cpu/cpu0/cpufreq/scaling_governor"),
        cpu_turbo_disabled=_flag(paths.sys / "devices/system/cpu/intel_pstate/no_turbo"),
        cpu_temperature_c=cpu_temperature(),
        gpu=gpu,
    )


def read_power(paths: SystemPaths) -> tuple[bool, float | None, float | None]:
    """Return (on AC, battery percent, battery discharge power in watts)."""

    supplies = paths.sys / "class/power_supply"
    mains_online: bool | None = None
    battery_pct: float | None = None
    battery_power: float | None = None
    battery_discharging = False
    if supplies.is_dir():
        for supply in sorted(supplies.iterdir()):
            kind = _read(supply / "type")
            if kind == "Mains":
                online = _flag(supply / "online")
                mains_online = bool(mains_online) or bool(online)
            elif kind == "Battery" and _read(supply / "scope") != "Device":
                capacity = _number(supply / "capacity")
                if capacity is not None and battery_pct is None:
                    battery_pct = capacity
                battery_discharging = battery_discharging or (
                    _read(supply / "status") == "Discharging"
                )
                power = battery_watts(supply)
                if power is not None:
                    battery_power = (battery_power or 0.0) + power
    if mains_online is None:
        # No mains node: a desktop (no battery) is on AC; a laptop is on AC unless discharging.
        mains_online = battery_pct is None or not battery_discharging
    return mains_online, battery_pct, battery_power


def battery_watts(supply: Path) -> float | None:
    """Instantaneous battery power from power_now, or current_now x voltage_now."""

    power = _number(supply / "power_now")
    if power is not None:
        return power / 1e6
    current = _number(supply / "current_now")
    voltage = _number(supply / "voltage_now")
    if current is None or voltage is None:
        return None
    return abs(current) * voltage / 1e12


def power_profile(*, now: float | None = None) -> str:
    global _profile_cache
    current = now if now is not None else time.monotonic()
    if _profile_cache and current - _profile_cache[0] < PROFILE_CACHE_SECONDS:
        return _profile_cache[1]
    profile = "unknown"
    if shutil.which("powerprofilesctl"):
        try:
            result = subprocess.run(
                ["powerprofilesctl", "get"], capture_output=True, text=True, timeout=2
            )
            profile = result.stdout.strip() or "unknown"
        except (OSError, subprocess.SubprocessError):
            pass
    _profile_cache = (current, profile)
    return profile


def pressure(paths: SystemPaths, resource: str) -> float:
    """PSI ``some avg10`` for memory or cpu; 0.0 where the kernel has no PSI."""

    text = _read(paths.proc / "pressure" / resource)
    if not text:
        return 0.0
    for line in text.splitlines():
        if line.startswith("some "):
            for part in line.split():
                if part.startswith("avg10="):
                    try:
                        return float(part.split("=", 1)[1])
                    except ValueError:
                        return 0.0
    return 0.0


def cpu_throttle_count(paths: SystemPaths) -> int | None:
    """Cumulative package throttle events; callers compare two readings."""

    total = None
    for path in sorted(
        (paths.sys / "devices/system/cpu").glob("cpu[0-9]*/thermal_throttle/package_throttle_count")
    ):
        value = _number(path)
        if value is not None:
            total = (total or 0) + int(value)
    return total


def cpu_temperature() -> float | None:
    try:
        import psutil
    except ImportError:
        return None
    try:
        sensors = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    readings = [
        entry.current
        for name in ("coretemp", "k10temp", "zenpower", "cpu_thermal")
        for entry in sensors.get(name, [])
    ]
    return max(readings) if readings else None


def find_nvidia_gpu(paths: SystemPaths) -> Path | None:
    for device in sorted((paths.sys / "bus/pci/devices").glob("*")):
        if _read(device / "vendor") == NVIDIA_VENDOR and (
            _read(device / "class") or ""
        ).startswith("0x03"):
            return device
    return None


def read_gpu(paths: SystemPaths, *, probe: bool | None = None) -> GpuState:
    device = find_nvidia_gpu(paths)
    if device is None:
        return GpuState()
    status = _read(device / "power/runtime_status")
    state = GpuState(present=True, pci_address=device.name, runtime_status=status)
    should_probe = probe if probe is not None else state.awake
    if not should_probe:
        return state
    details = nvml_details()
    if details is None:
        return state
    return GpuState(present=True, pci_address=device.name, runtime_status=status, **details)


def nvml_details(index: int = 0) -> dict[str, Any] | None:
    try:
        import pynvml
    except ImportError:
        return None
    try:
        pynvml.nvmlInit()
    except Exception:
        return None
    try:
        handle = pynvml.nvmlDeviceGetHandleByIndex(index)
        memory = pynvml.nvmlDeviceGetMemoryInfo(handle)
        details: dict[str, Any] = {
            "probed": True,
            "name": _text(pynvml.nvmlDeviceGetName(handle)),
            "total_mb": round(memory.total / 2**20),
            "free_mb": round(memory.free / 2**20),
            "used_mb": round(memory.used / 2**20),
        }
        details["utilization_pct"] = _nvml(lambda: pynvml.nvmlDeviceGetUtilizationRates(handle).gpu)
        milliwatts = _nvml(lambda: pynvml.nvmlDeviceGetPowerUsage(handle))
        details["power_w"] = milliwatts / 1000 if milliwatts is not None else None
        details["energy_mj"] = _nvml(lambda: pynvml.nvmlDeviceGetTotalEnergyConsumption(handle))
        reasons = _nvml(lambda: pynvml.nvmlDeviceGetCurrentClocksEventReasons(handle))
        if reasons is not None:
            # Software power caps and idle are normal; only hardware slowdown matters.
            hardware = 0x8 | 0x40 | 0x80
            details["hardware_slowdown"] = bool(reasons & hardware)
        processes = _nvml(lambda: pynvml.nvmlDeviceGetComputeRunningProcesses(handle)) or []
        details["processes"] = tuple(
            (int(item.pid), round((item.usedGpuMemory or 0) / 2**20)) for item in processes
        )
        return details
    except Exception:
        return None
    finally:
        pynvml.nvmlShutdown()


def _nvml(read: Any) -> Any:
    try:
        return read()
    except Exception:
        return None


def _meminfo(paths: SystemPaths) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in (_read(paths.proc / "meminfo") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                values[parts[0][:-1]] = int(parts[1])
            except ValueError:
                continue
    return values


def _kb_to_mb(value: int | None) -> int | None:
    return value // 1024 if value is not None else None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _number(path: Path) -> float | None:
    text = _read(path)
    try:
        return float(text) if text not in {None, ""} else None
    except ValueError:
        return None


def _flag(path: Path) -> bool | None:
    value = _number(path)
    return None if value is None else value != 0


def _text(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
