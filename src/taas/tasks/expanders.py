"""Goal expanders: goal kind + parameters → task specs (ARCHITECTURE 7.1, 9.4).

Core expanders: `mine_region` (vertical slices, one per turtle), `strip_mine` (parallel strip mines) and `custom`
(an operator- or LLM-built list of task specs). Plugins add more through `PluginContext.register_goal_expander`.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError, model_validator

from taas.core import Box, Heading, NotFound, TaasModel, ValidationFailed, Vec3
from taas.fleet import TurtleRecord
from taas.skills import SkillRegistry, TaskSpec
from taas.swarms import Swarm
from taas.world import WorldService


@dataclass
class ExpandContext:
    """What an expander may look at."""

    swarm: Swarm
    turtles: list[TurtleRecord]
    """The swarm's turtles (online or not)."""
    skills: SkillRegistry
    world: WorldService | None = None
    has_storage: bool = False
    services: Any = None

    def diggers(self) -> int:
        return sum(1 for t in self.turtles if "can_dig" in t.capabilities)


ExpandFn = Callable[[Any, ExpandContext], "list[TaskSpec] | Awaitable[list[TaskSpec]]"]


@dataclass(frozen=True)
class GoalExpander:
    kind: str
    params: type[BaseModel]
    description: str
    fn: ExpandFn
    tags: tuple[str, ...] = field(default_factory=tuple)

    def validate(self, params: dict[str, Any]) -> BaseModel:
        try:
            return self.params.model_validate(params)
        except ValidationError as e:
            raise ValidationFailed(
                f"invalid parameters for goal {self.kind}: {e.errors(include_url=False)}",
                details={"kind": self.kind, "errors": e.errors(include_url=False)},
            ) from None

    async def expand(self, params: BaseModel, ctx: ExpandContext) -> list[TaskSpec]:
        out = self.fn(params, ctx)
        if inspect.isawaitable(out):
            out = await out
        return list(out)

    def describe(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "description": self.description,
            "params_schema": self.params.model_json_schema(),
        }


def expander(*, kind: str, params: type[BaseModel], description: str) -> Callable[[ExpandFn], GoalExpander]:
    def wrap(fn: ExpandFn) -> GoalExpander:
        return GoalExpander(kind=kind, params=params, description=description, fn=fn)

    return wrap


class ExpanderRegistry:
    """Core expanders plus plugin expanders (a plugin may not replace a core one)."""

    def __init__(
        self, core: Iterable[GoalExpander], plugin_expanders: Callable[[], Iterable[Any]] = lambda: ()
    ) -> None:
        self._core = {e.kind: e for e in core}
        self._plugin = plugin_expanders

    def all(self) -> dict[str, GoalExpander]:
        out = dict(self._core)
        for e in self._plugin():
            if isinstance(e, GoalExpander) and e.kind not in self._core:
                out[e.kind] = e
        return out

    def get(self, kind: str) -> GoalExpander:
        e = self.all().get(kind)
        if e is None:
            raise NotFound(f"no goal expander for {kind!r}", details={"kind": kind})
        return e

    def describe(self) -> list[dict[str, Any]]:
        return [e.describe() for _, e in sorted(self.all().items())]


# -- mine_region


class MineRegionGoal(TaasModel):
    x1: int
    y1: int
    z1: int
    x2: int
    y2: int
    z2: int
    slices: int | None = Field(default=None, ge=1, le=64)
    """Number of parallel slices; default: one per turtle that can dig."""
    min_slice_width: int = Field(default=3, ge=1, le=64)
    scan_first: bool = False
    """Scan the region with a geo scanner first (needs a turtle with `geo_scan`)."""
    unload_after: bool | None = None
    """Unload after each slice; default: when the swarm has storage."""

    @model_validator(mode="after")
    def _limit(self) -> MineRegionGoal:
        vol = (abs(self.x2 - self.x1) + 1) * (abs(self.y2 - self.y1) + 1) * (abs(self.z2 - self.z1) + 1)
        if vol > 1_000_000:
            raise ValueError(f"region has {vol} blocks; split it into smaller goals")
        return self

    @property
    def box(self) -> Box:
        return Box.of(Vec3(self.x1, self.y1, self.z1), Vec3(self.x2, self.y2, self.z2))


def split_box(box: Box, n: int, min_width: int) -> list[Box]:
    """Splits a box into up to `n` vertical slices of near-equal width along its longer horizontal axis."""
    lo, hi = box.min, box.max
    along_x = (hi.x - lo.x) >= (hi.z - lo.z)
    length = (hi.x - lo.x + 1) if along_x else (hi.z - lo.z + 1)
    n = max(1, min(n, length // max(1, min_width) or 1))
    out: list[Box] = []
    start = 0
    for i in range(n):
        width = length // n + (1 if i < length % n else 0)
        a, b = start, start + width - 1
        start += width
        if along_x:
            out.append(Box(Vec3(lo.x + a, lo.y, lo.z), Vec3(lo.x + b, hi.y, hi.z)))
        else:
            out.append(Box(Vec3(lo.x, lo.y, lo.z + a), Vec3(hi.x, hi.y, lo.z + b)))
    return out


def _box_params(b: Box) -> dict[str, int]:
    return {"x1": b.min.x, "y1": b.min.y, "z1": b.min.z, "x2": b.max.x, "y2": b.max.y, "z2": b.max.z}


@expander(
    kind="mine_region",
    params=MineRegionGoal,
    description="Dig out a box: one vertical slice per turtle, mined top down in parallel, then unload.",
)
def expand_mine_region(p: MineRegionGoal, ctx: ExpandContext) -> list[TaskSpec]:
    box = p.box
    n = p.slices or max(1, ctx.diggers())
    slices = split_box(box, n, p.min_slice_width)
    specs: list[TaskSpec] = []
    deps: list[str] = []
    if p.scan_first:
        c = Vec3((box.min.x + box.max.x) // 2, box.max.y, (box.min.z + box.max.z) // 2)
        extent = max(box.max.x - box.min.x, box.max.z - box.min.z) // 2 + 1
        specs.append(
            TaskSpec(
                title="Scan the region",
                skill="scan_area",
                params={"x": c.x, "y": c.y, "z": c.z, "radius": 8, "extent": min(extent, 256)},
                key="scan",
            )
        )
        deps = ["scan"]
    unload = p.unload_after if p.unload_after is not None else ctx.has_storage
    for i, s in enumerate(slices):
        specs.append(
            TaskSpec(
                title=f"Mine slice {i + 1}/{len(slices)} ({s.min.x},{s.min.z})..({s.max.x},{s.max.z})",
                skill="mine_region",
                params=_box_params(s),
                depends_on=list(deps),
                key=f"slice{i}",
            )
        )
        if unload:
            specs.append(
                TaskSpec(
                    title=f"Unload after slice {i + 1}",
                    skill="unload",
                    depends_on=[f"slice{i}"],
                    same_turtle_as=f"slice{i}",
                    key=f"unload{i}",
                )
            )
    return specs


# -- strip_mine


class StripMineGoal(TaasModel):
    x: int
    y: int
    z: int
    heading: int = Field(ge=0, le=3)
    length: int = Field(default=32, ge=1, le=1024)
    branch_spacing: int = Field(default=3, ge=2, le=64)
    branch_length: int = Field(default=16, ge=1, le=256)
    height: int = Field(default=2, ge=1, le=4)
    strips: int | None = Field(default=None, ge=1, le=32)
    """Parallel strip mines side by side (to the right of the heading); default one per digging turtle."""
    check_walls: bool = True
    unload_after: bool | None = None


@expander(
    kind="strip_mine",
    params=StripMineGoal,
    description="Parallel strip mines (main tunnel plus side branches), one per turtle, following ore veins.",
)
def expand_strip_mine(p: StripMineGoal, ctx: ExpandContext) -> list[TaskSpec]:
    n = p.strips or max(1, ctx.diggers())
    h = Heading(p.heading)
    spacing = 2 * p.branch_length + 3
    unload = p.unload_after if p.unload_after is not None else ctx.has_storage
    specs: list[TaskSpec] = []
    for i in range(n):
        at = Vec3(p.x, p.y, p.z) + h.right().delta.scale(i * spacing)
        specs.append(
            TaskSpec(
                title=f"Strip mine {i + 1}/{n} at {at}",
                skill="strip_mine",
                params={
                    "x": at.x,
                    "y": at.y,
                    "z": at.z,
                    "heading": p.heading,
                    "length": p.length,
                    "branch_spacing": p.branch_spacing,
                    "branch_length": p.branch_length,
                    "height": p.height,
                    "check_walls": p.check_walls,
                },
                key=f"strip{i}",
            )
        )
        if unload:
            specs.append(
                TaskSpec(
                    title=f"Unload after strip {i + 1}",
                    skill="unload",
                    depends_on=[f"strip{i}"],
                    same_turtle_as=f"strip{i}",
                    key=f"unload{i}",
                )
            )
    return specs


# -- custom


class CustomGoal(TaasModel):
    tasks: list[TaskSpec] = Field(default_factory=list)


@expander(kind="custom", params=CustomGoal, description="A graph built by hand (or by an LLM) from task specs.")
def expand_custom(p: CustomGoal, ctx: ExpandContext) -> list[TaskSpec]:
    return list(p.tasks)


BASIC_EXPANDERS: tuple[GoalExpander, ...] = (expand_mine_region, expand_strip_mine, expand_custom)
"""The expanders that need no production planning (`taas.tasks.CORE_EXPANDERS` adds the production goals)."""
