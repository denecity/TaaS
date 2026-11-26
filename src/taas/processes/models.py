"""Processes and machines (IMPLEMENTATION_PLAN 6.1): port specs, machine types, process types, machine instances,
production plans and stock."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from taas.core import OVERWORLD, BlockPos, Face, Rotation, TaasModel, Vec3, Versioned

PortRole = Literal["insert", "extract", "both"]
PortKind = Literal["items", "fluids", "energy", "redstone", "use"]
MachineKind = Literal["block", "multiblock", "turtle"]
Access = Literal["drop_suck", "peripheral", "custom"]
Batch = Literal["per_recipe", "stackable"]
Timing = Literal["fixed", "poll_output", "event"]
MachineStatus = Literal["planned", "building", "ready", "busy", "broken", "unknown"]


class PortSpec(TaasModel):
    """Where items or fluids go in or come out, relative to the machine anchor (before rotation)."""

    name: str
    """`input`, `fuel`, `output`, `catalyst`, ..."""
    offset: Vec3 = Vec3(0, 0, 0)
    """The machine cell the turtle interacts with."""
    face: Face = Face.UP
    """The face of that cell the turtle acts on (it stands on that side)."""
    role: PortRole = "insert"
    kind: PortKind = "items"
    slots: list[int] | None = None


class MachineType(TaasModel):
    id: str
    title: str
    kind: MachineKind = "block"
    block: str | None = None
    """The block (and block item) of a single-block machine."""
    structure: str | None = None
    """Blueprint id of a multiblock layout (with the anchor)."""
    footprint: list[Vec3] = Field(default_factory=lambda: [Vec3(0, 0, 0)])
    ports: list[PortSpec] = Field(default_factory=list)
    access: Access = "drop_suck"
    requires_capabilities: set[str] = Field(default_factory=set)
    power: dict[str, Any] | None = None
    build_notes: str | None = None

    def port(self, name: str) -> PortSpec | None:
        return next((p for p in self.ports if p.name == name), None)


class ProcessType(TaasModel):
    """How recipes of one type are carried out."""

    id: str
    """Usually a recipe type id (or a recipe's `process_type`)."""
    machine_types: list[str] = Field(default_factory=list)
    """Machine types that can run it (any one)."""
    skill: str | None = None
    """The skill that operates the machine for one batch. None: manual (the operator does it; tasks block)."""
    batch: Batch = "stackable"
    timing: Timing = "fixed"
    time_s_per_item: float = 0.5
    """Planner cost estimate when the recipe doesn't say."""
    fuel: dict[str, float] = Field(default_factory=dict)
    """Fuel items and how many batches one of each runs (empty: no fuel)."""

    @property
    def manual(self) -> bool:
        return self.skill is None


class Machine(Versioned):
    """A machine instance in the world."""

    id: str
    swarm_id: str | None = None
    type: str
    dim: str = OVERWORLD
    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    status: MachineStatus = "ready"
    built_from_goal: str | None = None
    notes: str | None = None
    label: str = ""

    @property
    def anchor(self) -> BlockPos:
        return BlockPos(self.dim, self.x, self.y, self.z)

    @property
    def vec(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)


class MachineUpdated(TaasModel):
    machine: Machine | None
    machine_id: str
    deleted: bool = False


# -- production planning

Source = Literal["stock", "surplus", "mine", "recipe", "manual", "missing"]
"""`surplus`: left over from an earlier step of the same plan (made more than it needed)."""


class PlanStep(TaasModel):
    """One node of a production plan: how `count` of `item` is obtained."""

    item: str
    count: int
    source: Source
    recipe_id: str | None = None
    process_type: str | None = None
    machine_type: str | None = None
    batches: int = 0
    """Recipe runs (`count` rounded up to the recipe's output)."""
    produced: int = 0
    """Items the batches yield (≥ `count`; the surplus goes to stock)."""
    block: str | None = None
    """For `mine`: the block that drops the item."""
    needs_silk_touch: bool = False
    cost_s: float = 0.0
    """Estimated turtle-seconds for this step including its inputs."""
    reason: str | None = None
    """Why a step is `manual` or `missing`."""
    choices: dict[str, str] = Field(default_factory=dict)
    """For recipe steps: ingredient index → the concrete item chosen (tags resolved)."""
    fuel: str | None = None
    """For fuelled processes: the fuel item."""
    inputs: list[PlanStep] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    """Other sources that were considered (`recipe:<id>`, `mine:<block>`), cheapest first."""


class ProductionPlan(TaasModel):
    targets: dict[str, int]
    steps: list[PlanStep] = Field(default_factory=list)
    raw: dict[str, int] = Field(default_factory=dict)
    """Items mined (by item)."""
    from_stock: dict[str, int] = Field(default_factory=dict)
    machines: list[str] = Field(default_factory=list)
    """Machine types the plan needs."""
    missing_machines: list[str] = Field(default_factory=list)
    """Needed machine types without a ready instance."""
    manual: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    """Items with no source at all."""
    est_time_s: float = 0.0

    @property
    def feasible(self) -> bool:
        return not self.unresolved


class StockChanged(TaasModel):
    swarm_id: str | None
    container_id: str | None = None
    turtle_id: int | None = None


PROCESS_TOPICS: dict[str, type[TaasModel]] = {"machine.updated": MachineUpdated, "stock.changed": StockChanged}
