"""The `build_blueprint` goal (ARCHITECTURE 14.4): gather materials, clear the site, build layer by layer, verify.

Graph:
- `gather` (optional): the `obtain_items` tasks for the bill of materials (what storage lacks);
- `clear_area`, one task per section of the footprint, in parallel;
- `build_layer` per layer and section; every layer waits for the whole layer below (and for clearing and
  gathering);
- `verify_build` after the last layer.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from taas.blueprints import BlueprintService, Placement
from taas.core import Box, Mirror, Rotation, TaasModel, ValidationFailed, Vec3
from taas.skills import TaskSpec
from taas.tasks.expanders import ExpandContext, GoalExpander, expander, split_box
from taas.tasks.production import CORE_EXPANDERS as PRODUCTION_EXPANDERS
from taas.tasks.production import ObtainItemsGoal, plan_tasks

MAX_SECTIONS = 8


class BuildBlueprintGoal(TaasModel):
    blueprint_id: str
    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    mirror: Mirror = Mirror.NONE
    dim: str = "minecraft:overworld"
    clear: bool = True
    """Clear the footprint first (cells that should be air or hold other blocks)."""
    verify: bool = True
    sections: int | None = Field(default=None, ge=1, le=MAX_SECTIONS)
    """Parallel sections per layer; default: one per turtle, at least `min_section_width` wide."""
    min_section_width: int = Field(default=4, ge=1, le=64)
    gather: bool = False
    """Obtain missing materials first (mining, crafting, smelting) with the production planner."""


def _blueprints(ctx: ExpandContext) -> BlueprintService:
    svc = getattr(ctx.services, "blueprints", None) if ctx.services is not None else None
    if svc is None:
        raise ValidationFailed("blueprints aren't available")
    return svc


def _area(b: Box) -> dict[str, int]:
    return {"x1": b.min.x, "z1": b.min.z, "x2": b.max.x, "z2": b.max.z}


@expander(
    kind="build_blueprint",
    params=BuildBlueprintGoal,
    description="Build a stored blueprint at a placement: optionally gather materials, clear the site, build "
    "layer by layer (sections in parallel), then verify.",
)
async def expand_build_blueprint(p: BuildBlueprintGoal, ctx: ExpandContext) -> list[TaskSpec]:
    if not ctx.has_storage:
        raise ValidationFailed("building needs a storage container for the swarm (materials are loaded from it)")
    svc = _blueprints(ctx)
    placement = Placement(x=p.x, y=p.y, z=p.z, rotation=p.rotation, mirror=p.mirror, dim=p.dim)
    preview = await svc.preview(p.blueprint_id, placement)
    base: dict[str, Any] = {
        "blueprint_id": p.blueprint_id,
        "x": p.x,
        "y": p.y,
        "z": p.z,
        "rotation": int(p.rotation),
        "mirror": p.mirror.value,
        "dim": p.dim,
    }
    specs: list[TaskSpec] = []
    first_deps: list[str] = []
    if p.gather and preview.bom:
        _plan, gather = await plan_tasks(ObtainItemsGoal(items=dict(preview.bom)), ctx)
        for s in gather:
            s.key = f"gather_{s.key}" if s.key else None
            s.depends_on = [f"gather_{d}" for d in s.depends_on]
            s.same_turtle_as = f"gather_{s.same_turtle_as}" if s.same_turtle_as else None
        specs.extend(gather)
        first_deps.extend(s.key for s in gather if s.key)
    box = preview.box
    n = p.sections or max(1, min(MAX_SECTIONS, len(ctx.turtles)))
    sections = split_box(box, n, p.min_section_width)
    if p.clear:
        for i, s in enumerate(sections):
            key = f"clear{i}"
            specs.append(
                TaskSpec(
                    title=f"Clear the site, section {i + 1}/{len(sections)}",
                    skill="clear_area",
                    params={**base, **_area(s)},
                    key=key,
                    position_hint=(s.max.x, s.max.y + 1, s.max.z),
                )
            )
            first_deps.append(key)
    targets = await svc.targets(p.blueprint_id, placement)
    layers = sorted(
        {
            t.pos.y
            for t in targets
            if t.want.name is not None and t.action is not None and t.action.placeability != "impossible"
        }
    )
    prev = list(first_deps)
    for y in layers:
        keys: list[str] = []
        for i, s in enumerate(sections):
            if not any(
                t.pos.y == y and s.contains(Vec3(t.pos.x, s.min.y, t.pos.z)) and t.want.name is not None
                for t in targets
            ):
                continue
            key = f"layer{y}_{i}"
            specs.append(
                TaskSpec(
                    title=f"Build layer {y}" + (f", section {i + 1}/{len(sections)}" if len(sections) > 1 else ""),
                    skill="build_layer",
                    params={**base, **_area(s), "layer_y": y},
                    depends_on=list(prev),
                    key=key,
                    position_hint=(s.min.x, y + 1, s.min.z),
                )
            )
            keys.append(key)
        prev = keys or prev
    if p.verify:
        specs.append(
            TaskSpec(title="Verify the build", skill="verify_build", params=base, depends_on=list(prev), key="verify")
        )
    if not any(s.skill in {"build_layer", "clear_area"} for s in specs):
        raise ValidationFailed("the blueprint has nothing to build", details={"blueprint_id": p.blueprint_id})
    return specs


CORE_EXPANDERS: tuple[GoalExpander, ...] = (*PRODUCTION_EXPANDERS, expand_build_blueprint)
