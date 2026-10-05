"""Choose a speech model from a ladder of tiers and the machine's current resources.

``select_model`` is a pure function: given a ``ResourceSnapshot`` it returns a ``ModelPlan``
with the tier it chose, the tier the user's profile would have wanted with no resource
limits, and the constraints that explain any gap. The service keeps the small amount of
state that must persist between recordings (current tier, upgrade evidence, OOM blocklist)
in ``SelectionState``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .engines import ModelSpec
from .resources import ResourceSnapshot

PROFILES = {"fixed", "auto", "battery_saver", "max_quality"}
BATTERY_LOW_PCT = 30.0
BATTERY_RECOVER_PCT = 40.0
BATTERY_SAVER_PROFILES = {"power-saver", "low-power", "battery-saver"}
VRAM_MARGIN_MB = 1024
RAM_MARGIN_MB = 1536
MEMORY_PRESSURE_LIMIT = 10.0
UPGRADE_EVIDENCE = 2
UPGRADE_SPACING_SECONDS = 20.0
OOM_BLOCK_SECONDS = 600.0


@dataclass(frozen=True, slots=True)
class ModelTier:
    name: str
    spec: ModelSpec
    need_vram_mb: int = 0
    need_ram_mb: int = 0
    dictation: bool = True

    @property
    def uses_gpu(self) -> bool:
        return self.spec.device == "cuda"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "spec": self.spec.as_dict(),
            "need_vram_mb": self.need_vram_mb,
            "need_ram_mb": self.need_ram_mb,
            "dictation": self.dictation,
        }


@dataclass(frozen=True, slots=True)
class Constraint:
    kind: str
    detail: str
    clears_when: str


@dataclass(frozen=True, slots=True)
class ModelPlan:
    chosen: ModelTier
    wanted: ModelTier
    constraints: tuple[Constraint, ...] = ()
    profile: str = "auto"
    reason: str = ""

    @property
    def held_back(self) -> bool:
        return self.chosen.name != self.wanted.name

    def as_dict(self) -> dict[str, Any]:
        return {
            "chosen": self.chosen.as_dict(),
            "wanted": self.wanted.as_dict(),
            "held_back": self.held_back,
            "constraints": [asdict(item) for item in self.constraints],
            "profile": self.profile,
            "reason": self.reason,
        }


@dataclass(slots=True)
class SelectionState:
    current: str | None = None
    upgrade_target: str | None = None
    upgrade_seen: list[float] = field(default_factory=list)
    blocked_until: dict[str, float] = field(default_factory=dict)
    battery_capped: bool = False

    def block(self, tier: str, now: float) -> None:
        self.blocked_until[tier] = now + OOM_BLOCK_SECONDS


def select_model(
    snapshot: ResourceSnapshot,
    ladder: list[ModelTier],
    *,
    mode: str,
    profile: str,
    state: SelectionState,
    now: float,
    pinned: str | None = None,
    allow_upgrade: bool = True,
) -> ModelPlan:
    """Pick a tier. ``ladder`` is ordered cheapest first."""

    if not ladder:
        raise ValueError("The model ladder is empty")
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile: {profile}")
    if pinned:
        tier = _find(ladder, pinned)
        return _commit(state, ModelPlan(tier, tier, profile=profile, reason="pinned"))

    candidates = [tier for tier in ladder if mode != "dictation" or tier.dictation]
    wanted = candidates[-1]
    constraints: list[Constraint] = []

    cap = len(candidates) - 1
    if profile == "battery_saver" or _battery_capped(snapshot, state, profile):
        cpu_only = [index for index, tier in enumerate(candidates) if not tier.uses_gpu]
        if cpu_only and cap > cpu_only[-1]:
            cap = cpu_only[-1]
            constraints.append(_battery_constraint(snapshot, profile))

    allowed = []
    for index, tier in enumerate(candidates[: cap + 1]):
        problem = _resource_problem(tier, snapshot)
        if problem:
            constraints.append(problem)
            continue
        until = state.blocked_until.get(tier.name)
        if until and until > now:
            constraints.append(
                Constraint(
                    "out_of_memory",
                    f"{tier.name} ran out of GPU memory recently",
                    f"retry after {int(until - now)}s",
                )
            )
            continue
        allowed.append(index)
    if not allowed:
        chosen = candidates[0]
        constraints.append(
            Constraint("resources", "no tier fits the current resources", "free memory")
        )
    else:
        best = allowed[-1]
        if _throttled(snapshot) and len(allowed) > 1:
            best = allowed[-2]
            constraints.append(
                Constraint("thermal", "the GPU or CPU is throttling", "the machine cools down")
            )
        chosen = candidates[best]

    chosen = _hysteresis(state, chosen, ladder, now, allow_upgrade, constraints)
    reason = "best available" if chosen.name == wanted.name else "held back"
    return _commit(
        state,
        ModelPlan(chosen, wanted, tuple(_unique(constraints)), profile=profile, reason=reason),
    )


def fixed_plan(tier: ModelTier) -> ModelPlan:
    return ModelPlan(tier, tier, profile="fixed", reason="fixed profile")


def ladder_from_config(raw: list[dict[str, Any]]) -> list[ModelTier]:
    tiers = []
    for item in raw:
        tiers.append(
            ModelTier(
                name=str(item["name"]),
                spec=ModelSpec(
                    model=str(item["model"]),
                    engine=str(item.get("engine", "faster-whisper")),
                    device=str(item.get("device", "cpu")),
                    compute_type=str(item.get("compute_type", "int8")),
                    beam_size=int(item.get("beam_size", 1)),
                ),
                need_vram_mb=int(item.get("need_vram_mb", 0)),
                need_ram_mb=int(item.get("need_ram_mb", 0)),
                dictation=bool(item.get("dictation", True)),
            )
        )
    return tiers


def _battery_capped(snapshot: ResourceSnapshot, state: SelectionState, profile: str) -> bool:
    if profile == "max_quality" or snapshot.on_ac:
        state.battery_capped = False
        return False
    percent = snapshot.battery_pct
    saver = snapshot.power_profile in BATTERY_SAVER_PROFILES
    # Separate enter and leave thresholds keep the cap from flapping around one value.
    threshold = BATTERY_RECOVER_PCT if state.battery_capped else BATTERY_LOW_PCT
    capped = saver or (percent is not None and percent <= threshold)
    state.battery_capped = capped
    return capped


def _battery_constraint(snapshot: ResourceSnapshot, profile: str) -> Constraint:
    if profile == "battery_saver":
        return Constraint("battery", "battery saver profile", "switch the profile to auto")
    percent = f"{snapshot.battery_pct:.0f}%" if snapshot.battery_pct is not None else "battery"
    detail = f"on battery, {percent}"
    if snapshot.power_profile in BATTERY_SAVER_PROFILES:
        detail += f", {snapshot.power_profile} mode"
    return Constraint("battery", detail, "plug in")


def _resource_problem(tier: ModelTier, snapshot: ResourceSnapshot) -> Constraint | None:
    if tier.uses_gpu:
        gpu = snapshot.gpu
        if not gpu.present:
            return Constraint("gpu", "no NVIDIA GPU", "never on this machine")
        # A runtime-suspended GPU is not queried (that would wake it); nothing is using its
        # memory, so it is treated as free and the OOM fallback covers a wrong guess.
        free = gpu.free_mb
        if free is not None and free < tier.need_vram_mb + VRAM_MARGIN_MB:
            return Constraint(
                "vram",
                f"{free} MB GPU memory free, {tier.name} needs "
                f"{tier.need_vram_mb + VRAM_MARGIN_MB} MB",
                "close GPU-heavy apps",
            )
    available = snapshot.ram_available_mb
    needed = tier.need_ram_mb + RAM_MARGIN_MB
    if available is not None and available < needed:
        return Constraint(
            "ram",
            f"{available} MB RAM available, {tier.name} needs {needed} MB",
            "close memory-heavy apps",
        )
    if snapshot.memory_pressure > MEMORY_PRESSURE_LIMIT and not tier.uses_gpu:
        return Constraint(
            "memory_pressure",
            f"memory pressure {snapshot.memory_pressure:.0f}%",
            "the system stops swapping",
        )
    return None


def _throttled(snapshot: ResourceSnapshot) -> bool:
    return bool(snapshot.gpu.hardware_slowdown)


def _hysteresis(
    state: SelectionState,
    chosen: ModelTier,
    ladder: list[ModelTier],
    now: float,
    allow_upgrade: bool,
    constraints: list[Constraint],
) -> ModelTier:
    names = [tier.name for tier in ladder]
    if state.current is None or state.current not in names:
        return chosen
    current_index = names.index(state.current)
    chosen_index = names.index(chosen.name)
    if chosen_index <= current_index:
        state.upgrade_target, state.upgrade_seen = None, []
        return chosen
    # An upgrade needs repeated evidence and an idle model; downgrades apply at once.
    if state.upgrade_target != chosen.name:
        state.upgrade_target, state.upgrade_seen = chosen.name, []
    if not state.upgrade_seen or now - state.upgrade_seen[-1] >= UPGRADE_SPACING_SECONDS:
        state.upgrade_seen.append(now)
    if allow_upgrade and len(state.upgrade_seen) >= UPGRADE_EVIDENCE:
        state.upgrade_target, state.upgrade_seen = None, []
        return chosen
    constraints.append(
        Constraint("settling", f"waiting to confirm {chosen.name} can stay", "a moment")
    )
    return ladder[current_index]


def _commit(state: SelectionState, plan: ModelPlan) -> ModelPlan:
    state.current = plan.chosen.name
    return plan


def _find(ladder: list[ModelTier], name: str) -> ModelTier:
    for tier in ladder:
        if tier.name == name or tier.spec.model == name:
            return tier
    raise ValueError(f"Pinned model {name!r} is not in the ladder")


def _unique(items: list[Constraint]) -> list[Constraint]:
    seen = set()
    result = []
    for item in items:
        key = (item.kind, item.detail)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result
