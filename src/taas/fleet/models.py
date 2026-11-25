"""Turtle records, items and health flags (ARCHITECTURE 6.1, 10.2)."""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import Field

from taas.core import OVERWORLD, TaasModel, Versioned
from taas.protocol import Fuel, Pose

SLOTS = 16

TurtleStatus = Literal["idle", "busy", "blocked", "offline", "maintenance"]
HealthKind = Literal[
    "low_fuel",
    "inventory_full",
    "no_tool",
    "pose_unknown",
    "pose_stale",
    "stuck",
    "offline",
    "firmware_outdated",
    "pose_mismatch",
]
Side = Literal["left", "right"]


class ItemStack(TaasModel):
    """An item in a turtle slot or container, from CC's `getItemDetail`."""

    name: str
    count: int
    display_name: str | None = None
    max_count: int | None = None
    tags: list[str] = Field(default_factory=list)
    nbt: str | None = None
    damage: int | None = None
    max_damage: int | None = None

    @staticmethod
    def from_cc(detail: Any) -> ItemStack | None:
        """Parses a CC item detail table (`{name, count, displayName?, maxCount?, tags? = {tag = true}, ...}`)."""
        if not isinstance(detail, dict) or "name" not in detail:
            return None
        d: dict[str, Any] = detail  # pyright: ignore[reportUnknownVariableType]
        tags_raw = d.get("tags")
        tags = sorted(str(k) for k in tags_raw) if isinstance(tags_raw, dict) else []  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return ItemStack(
            name=str(d["name"]),
            count=int(d.get("count", 1)),
            display_name=d.get("displayName"),
            max_count=d.get("maxCount"),
            tags=tags,
            nbt=d.get("nbt"),
            damage=d.get("damage"),
            max_damage=d.get("maxDamage"),
        )

    @property
    def space(self) -> int:
        return max(0, (self.max_count or 64) - self.count)


def parse_inventory(values: Any) -> list[ItemStack | None]:
    """A 16-slot list from `taas.inventory()` (holes are null)."""
    out: list[ItemStack | None] = [None] * SLOTS
    if isinstance(values, list):
        for i, v in enumerate(values[:SLOTS]):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            out[i] = ItemStack.from_cc(v)
    elif isinstance(values, dict):
        for k, v in values.items():  # pyright: ignore[reportUnknownVariableType]
            try:
                slot = int(k)  # pyright: ignore[reportUnknownArgumentType]
            except (TypeError, ValueError):
                continue
            if 1 <= slot <= SLOTS:
                out[slot - 1] = ItemStack.from_cc(v)
    return out


class HealthFlag(TaasModel):
    kind: HealthKind
    message: str
    since: int


class HealthThresholds(TaasModel):
    """Thresholds behind the health flags. Swarm policies override them per swarm."""

    low_fuel: int = 200
    min_free_slots: int = 1
    pose_stale_moves: int = 5000
    stuck_s: float = 300.0


class TurtleRecord(Versioned):
    """Everything the server knows about one turtle. Persisted in `turtles`."""

    SCHEMA_VERSION: ClassVar[int] = 1

    id: int
    label: str | None = None
    swarm_id: str | None = None
    dim: str = OVERWORLD
    online: bool = False
    boot: str | None = None
    firmware: str | None = None
    pose: Pose | None = None
    fuel: Fuel | None = None
    fuel_limit: Fuel | None = None
    inventory: list[ItemStack | None] = Field(default_factory=lambda: [None] * SLOTS)
    selected_slot: int = 1
    equipment: dict[str, str | None] = Field(default_factory=lambda: {"left": None, "right": None})
    peripherals: dict[str, str] = Field(default_factory=dict)
    capabilities: list[str] = Field(default_factory=list)
    status: TurtleStatus = "offline"
    current_task_id: str | None = None
    health: list[HealthFlag] = Field(default_factory=list)
    last_seen: int = 0
    last_progress: int = 0
    first_seen: int = 0

    @property
    def free_slots(self) -> int:
        return sum(1 for s in self.inventory if s is None)

    def has_flag(self, kind: HealthKind) -> bool:
        return any(f.kind == kind for f in self.health)

    def count_of(self, item: str) -> int:
        return sum(s.count for s in self.inventory if s is not None and s.name == item)

    @property
    def fuel_value(self) -> float:
        """Fuel as a number (`unlimited` is infinite, unknown is 0)."""
        if self.fuel == "unlimited":
            return float("inf")
        return float(self.fuel or 0)
