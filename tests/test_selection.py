from dataclasses import replace

import pytest

from talkies.engines import ModelSpec
from talkies.resources import GpuState, ResourceSnapshot
from talkies.selection import ModelTier, SelectionState, select_model

LADDER = [
    ModelTier("cpu-small", ModelSpec("base.en"), need_ram_mb=500),
    ModelTier("cpu-standard", ModelSpec("small.en"), need_ram_mb=1200),
    ModelTier("gpu-standard", ModelSpec("small.en", device="cuda", compute_type="int8_float16"),
              need_vram_mb=700, need_ram_mb=900),
    ModelTier("gpu-best", ModelSpec("large-v3-turbo", device="cuda",
                                    compute_type="int8_float16"),
              need_vram_mb=1600, need_ram_mb=1200, dictation=False),
]


def snapshot(**changes) -> ResourceSnapshot:
    base = ResourceSnapshot(
        taken_at=0.0, on_ac=True, battery_pct=90.0, battery_power_w=None,
        power_profile="balanced", ram_available_mb=8000, ram_total_mb=16000,
        swap_used_mb=0, memory_pressure=0.0, cpu_pressure=0.0, cpu_throttle_count=0,
        cpu_governor="powersave", cpu_turbo_disabled=False, cpu_temperature_c=60.0,
        gpu=GpuState(present=True, runtime_status="active", probed=True, total_mb=8188,
                     free_mb=7000),
    )
    return replace(base, **changes)


def choose(snap: ResourceSnapshot, *, mode="meeting", profile="auto", state=None, now=0.0,
           **kwargs):
    return select_model(snap, LADDER, mode=mode, profile=profile,
                        state=state or SelectionState(), now=now, **kwargs)


def test_plugged_in_meeting_gets_best_and_dictation_is_capped() -> None:
    assert choose(snapshot()).chosen.name == "gpu-best"
    plan = choose(snapshot(), mode="dictation")
    assert plan.chosen.name == "gpu-standard"
    assert plan.wanted.name == "gpu-standard" and not plan.held_back


def test_low_battery_caps_to_cpu_and_explains_why() -> None:
    plan = choose(snapshot(on_ac=False, battery_pct=18.0))
    assert plan.chosen.name == "cpu-standard"
    assert plan.wanted.name == "gpu-best" and plan.held_back
    assert plan.constraints[0].kind == "battery"
    assert "18%" in plan.constraints[0].detail
    assert plan.constraints[0].clears_when == "plug in"


def test_power_saver_mode_on_battery_caps_but_not_on_ac() -> None:
    battery = snapshot(on_ac=False, battery_pct=80.0, power_profile="power-saver")
    assert choose(battery).chosen.name == "cpu-standard"
    assert choose(replace(battery, on_ac=True)).chosen.name == "gpu-best"


def test_battery_cap_has_separate_enter_and_leave_thresholds() -> None:
    state = SelectionState()
    assert choose(snapshot(on_ac=False, battery_pct=29.0), state=state).chosen.name == (
        "cpu-standard"
    )
    assert choose(snapshot(on_ac=False, battery_pct=35.0), state=state, now=100).chosen.name == (
        "cpu-standard"
    )
    fresh = SelectionState()
    assert choose(snapshot(on_ac=False, battery_pct=35.0), state=fresh).chosen.name == "gpu-best"


def test_max_quality_ignores_battery_but_not_memory() -> None:
    low = snapshot(on_ac=False, battery_pct=10.0)
    assert choose(low, profile="max_quality").chosen.name == "gpu-best"
    tight = replace(low, gpu=replace(low.gpu, free_mb=2000))
    plan = choose(tight, profile="max_quality")
    assert plan.chosen.name == "gpu-standard"
    assert any(item.kind == "vram" for item in plan.constraints)


def test_battery_saver_profile_always_caps() -> None:
    plan = choose(snapshot(), profile="battery_saver")
    assert plan.chosen.name == "cpu-standard"
    assert plan.constraints[0].detail == "battery saver profile"


def test_suspended_gpu_is_not_assumed_full() -> None:
    asleep = snapshot(gpu=GpuState(present=True, runtime_status="suspended"))
    assert choose(asleep).chosen.name == "gpu-best"


def test_no_gpu_and_low_ram_fall_back_to_cheapest() -> None:
    plan = choose(snapshot(gpu=GpuState(), ram_available_mb=1800))
    assert plan.chosen.name == "cpu-small"
    kinds = {item.kind for item in plan.constraints}
    assert {"gpu", "ram"} <= kinds


def test_out_of_memory_blocks_a_tier_for_ten_minutes() -> None:
    state = SelectionState()
    state.block("gpu-best", now=0.0)
    blocked = choose(snapshot(), state=state, now=10.0)
    assert blocked.chosen.name == "gpu-standard"
    assert any(item.kind == "out_of_memory" for item in blocked.constraints)
    state.current = None
    assert choose(snapshot(), state=state, now=601.0).chosen.name == "gpu-best"


def test_upgrades_wait_for_repeated_evidence_but_downgrades_are_immediate() -> None:
    state = SelectionState()
    assert choose(snapshot(on_ac=False, battery_pct=20.0), state=state).chosen.name == (
        "cpu-standard"
    )
    first = choose(snapshot(), state=state, now=100.0)
    assert first.chosen.name == "cpu-standard"
    assert any(item.kind == "settling" for item in first.constraints)
    too_soon = choose(snapshot(), state=state, now=105.0)
    assert too_soon.chosen.name == "cpu-standard"
    assert choose(snapshot(), state=state, now=125.0).chosen.name == "gpu-best"
    assert choose(snapshot(on_ac=False, battery_pct=20.0), state=state,
                  now=126.0).chosen.name == "cpu-standard"


def test_pinned_model_wins_and_unknown_pin_is_an_error() -> None:
    plan = choose(snapshot(on_ac=False, battery_pct=5.0), pinned="gpu-best")
    assert plan.chosen.name == "gpu-best" and plan.reason == "pinned"
    with pytest.raises(ValueError):
        choose(snapshot(), pinned="nope")
