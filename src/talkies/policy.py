"""Glue between the service and model selection: plans, fallbacks and OOM memory."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from .config import Config
from .engines import ModelSpec
from .resources import ResourceSnapshot, SystemPaths, read_power, read_snapshot
from .selection import (
    ModelPlan,
    ModelTier,
    SelectionState,
    ladder_from_config,
    select_model,
)
from .transcriber import AttemptFailed


class ModelPolicy:
    def __init__(
        self,
        config: Config,
        *,
        snapshot: Callable[[], ResourceSnapshot] = read_snapshot,
        clock: Callable[[], float] = time.monotonic,
        paths: SystemPaths | None = None,
    ) -> None:
        self.config = config
        self.ladder: list[ModelTier] = ladder_from_config(config.ladder)
        self.state = SelectionState()
        self.last_plan: ModelPlan | None = None
        self.last_snapshot: ResourceSnapshot | None = None
        self._snapshot = snapshot
        self._clock = clock
        self._paths = paths or SystemPaths()

    @property
    def profile(self) -> str:
        return self.config.transcription.profile

    @property
    def enabled(self) -> bool:
        return self.profile != "fixed"

    def plan(self, mode: str, *, allow_upgrade: bool = True) -> ModelPlan:
        self.last_snapshot = self._snapshot()
        plan = select_model(
            self.last_snapshot,
            self.ladder,
            mode=mode,
            profile=self.profile,
            state=self.state,
            now=self._clock(),
            pinned=self.config.transcription.pin_model or None,
            allow_upgrade=allow_upgrade,
        )
        self.last_plan = plan
        return plan

    def revalidate(self, plan: ModelPlan, mode: str) -> ModelPlan:
        """Re-read resources before transcribing; only ever moves to a cheaper tier."""

        fresh = self.plan(mode, allow_upgrade=False)
        if self._index(fresh.chosen) < self._index(plan.chosen):
            return fresh
        self.state.current = plan.chosen.name
        self.last_plan = plan
        return plan

    def fallback_chain(self, plan: ModelPlan, mode: str) -> list[ModelSpec]:
        """The chosen tier, then every cheaper tier usable for this mode, best first."""

        chosen = self._index(plan.chosen)
        chain = [plan.chosen.spec]
        for tier in reversed(self.ladder[:chosen]):
            if (mode != "dictation" or tier.dictation) and tier.spec not in chain:
                chain.append(tier.spec)
        return chain

    def record_failures(self, failures: list[AttemptFailed]) -> None:
        now = self._clock()
        for failure in failures:
            if failure.out_of_memory:
                tier = self.tier_for_spec(failure.spec)
                if tier is not None:
                    self.state.block(tier.name, now)

    def tier(self, name: str) -> ModelTier:
        for tier in self.ladder:
            if tier.name == name:
                return tier
        raise ValueError(f"Unknown model tier: {name}")

    def tier_for_spec(self, spec: ModelSpec) -> ModelTier | None:
        return next((tier for tier in self.ladder if tier.spec == spec), None)

    def idle_timeout(self) -> int:
        settings = self.config.transcription
        base = settings.model_idle_timeout_seconds
        if not self.enabled or base <= 0:
            return base
        on_ac, _percent, _power = read_power(self._paths)
        return base if on_ac else min(base, settings.battery_idle_timeout_seconds)

    def metadata(self, plan: ModelPlan, used: ModelSpec | None = None) -> dict[str, Any]:
        snapshot = self.last_snapshot
        used_tier = self.tier_for_spec(used) if used else None
        data: dict[str, Any] = {
            "profile": plan.profile,
            "chosen": plan.chosen.name,
            "wanted": plan.wanted.name,
            "used": used_tier.name if used_tier else plan.chosen.name,
            "held_back": plan.held_back or (used_tier is not None and used_tier != plan.wanted),
            "constraints": [
                {"kind": item.kind, "detail": item.detail, "clears_when": item.clears_when}
                for item in plan.constraints
            ],
        }
        if snapshot is not None:
            data["resources"] = {
                "on_ac": snapshot.on_ac,
                "battery_pct": snapshot.battery_pct,
                "power_profile": snapshot.power_profile,
                "ram_available_mb": snapshot.ram_available_mb,
                "gpu_runtime_status": snapshot.gpu.runtime_status,
                "gpu_free_mb": snapshot.gpu.free_mb,
            }
        return data

    def status(self) -> dict[str, Any] | None:
        if not self.enabled or self.last_plan is None:
            return None
        plan = self.last_plan
        return {
            **self.metadata(plan),
            "chosen_model": plan.chosen.spec.model,
            "chosen_backend": f"{plan.chosen.spec.device}/{plan.chosen.spec.compute_type}",
            "wanted_model": plan.wanted.spec.model,
        }

    def _index(self, tier: ModelTier) -> int:
        return [item.name for item in self.ladder].index(tier.name)
