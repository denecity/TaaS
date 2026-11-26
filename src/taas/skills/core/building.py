"""Building skills (ARCHITECTURE 14.4): `clear_area`, `build_layer`, `verify_build`.

All three work on a placed blueprint (`blueprint_id` plus a `Placement`) and look at the cells it asks for through
`BlueprintService.targets`. They skip cells that already match, so a resumed or retried task continues where the
world stands rather than where a checkpoint says.

`build_layer` places one world layer:
1. cells placed forward (logs lying along x or z) first, while their standing cells next to them are still free;
2. cells placed up (top slabs) from below, falling back to placing them down when the cell below is taken;
3. every other cell from above, in serpentine rows.

Materials come from the swarm's storage, one load at a time, and every placement is inspected afterwards.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from taas.blueprints import BlueprintService, PlaceAction, Placement, TargetCell, matches, state_string
from taas.core import Box, Heading, Mirror, Rotation, TaasModel, Vec3
from taas.skills.context import SkillContext
from taas.skills.core.common import Direction, act, clear, go_next_to, inventory, toward
from taas.skills.core.containers import optional_service, service, store_all, take_from_storage
from taas.skills.framework import MaintenanceNeeded, skill
from taas.world import BlockState

UP = Vec3(0, 1, 0)
DOWN = Vec3(0, -1, 0)
FUEL_MARGIN = 64


class BlueprintTarget(TaasModel):
    blueprint_id: str
    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    mirror: Mirror = Mirror.NONE
    dim: str | None = None
    """Default: the turtle's dimension."""
    x1: int | None = None
    z1: int | None = None
    x2: int | None = None
    z2: int | None = None
    """Optional section (world x/z bounds) of the footprint."""

    def placement(self, ctx: SkillContext) -> Placement:
        return Placement(
            x=self.x, y=self.y, z=self.z, rotation=self.rotation, mirror=self.mirror, dim=self.dim or ctx.turtle.dim
        )

    def area(self) -> Box | None:
        if self.x1 is None or self.z1 is None or self.x2 is None or self.z2 is None:
            return None
        lo = Vec3(min(self.x1, self.x2), -(1 << 20), min(self.z1, self.z2))
        hi = Vec3(max(self.x1, self.x2), 1 << 20, max(self.z1, self.z2))
        return Box(lo, hi)


class BuildLayerParams(BlueprintTarget):
    layer_y: int
    """World y of the layer."""


class ClearParams(BlueprintTarget):
    y1: int | None = None
    y2: int | None = None
    """Optional world y range (default: the whole footprint)."""


class VerifyParams(ClearParams):
    inspect_unknown: bool = True
    """Walk to cells the world model hasn't seen and inspect them."""


def _blueprints(ctx: SkillContext) -> BlueprintService:
    return service(ctx, "blueprints")


def _here(ctx: SkillContext, v: Vec3, dim: str) -> BlockState | None:
    """What the world model knows at a cell (None: unknown)."""
    c = ctx.world.cell_at(v, dim)
    return c.block if c.known else None


def placed_ok(t: TargetCell, found: BlockState | None) -> bool:
    """Whether a cell holds what the build would leave there."""
    if found is None:
        return False
    if t.want.name is None:
        return found.is_air
    if t.action is None or t.action.placeability == "impossible":
        return True
    return matches(t.action.block, t.action.expected, found)


async def _fuel_check(ctx: SkillContext, moves: int) -> None:
    fuel = await ctx.turtle.get_fuel_level()
    if isinstance(fuel, int) and fuel < moves + FUEL_MARGIN:
        raise MaintenanceNeeded(f"fuel {fuel} < {moves + FUEL_MARGIN}", details={"kind": "refuel"})


async def _inspect_at(ctx: SkillContext, direction: Direction) -> BlockState:
    insp = await act(ctx, "inspect", direction)()
    if not insp.ok or insp.block is None:
        return BlockState.of(None)
    return BlockState.of(insp.block.name, insp.block.state or {})


# -- clear_area


@skill(
    name="clear_area",
    params=ClearParams,
    requires={"can_dig"},
    description="Clear a blueprint's footprint top down: dig every cell that should be air or holds the wrong "
    "block (protected and container blocks are left and reported).",
)
async def clear_area(ctx: SkillContext, p: ClearParams) -> dict[str, Any]:
    svc = _blueprints(ctx)
    placement = p.placement(ctx)
    targets = await svc.targets(p.blueprint_id, placement, area=p.area())
    if p.y1 is not None or p.y2 is not None:
        lo = p.y1 if p.y1 is not None else -(1 << 20)
        hi = p.y2 if p.y2 is not None else 1 << 20
        targets = [t for t in targets if min(lo, hi) <= t.pos.y <= max(lo, hi)]
    todo = [t for t in targets if not placed_ok(t, _here(ctx, t.pos, placement.dim)) and not _empty_known(ctx, t)]
    todo.sort(key=lambda t: (-t.pos.y, t.pos.z, t.pos.x if t.pos.z % 2 == 0 else -t.pos.x))
    dug = 0
    skipped: list[list[int]] = []
    for i, t in enumerate(todo):
        found = _here(ctx, t.pos, placement.dim)
        if found is not None and (found.is_air or placed_ok(t, found)):
            continue
        await _fuel_check(ctx, ctx.pos.manhattan(t.pos) + 2)
        if i % 16 == 0:
            await ctx.progress(i / max(1, len(todo)), f"clearing layer {t.pos.y}")
        stand = t.pos + UP
        r = await ctx.path.go_to(stand, check=False)
        if r.ok:
            direction: Direction = "down"
        else:
            if not await go_next_to(ctx, t.pos):
                skipped.append([t.pos.x, t.pos.y, t.pos.z])
                continue
            direction = await toward(ctx, t.pos)
        got = await _inspect_at(ctx, direction)
        if got.is_air or placed_ok(t, got):
            continue
        res = await clear(ctx, direction)
        if res == "skipped":
            skipped.append([t.pos.x, t.pos.y, t.pos.z])
        elif res == "dug":
            dug += 1
    await ctx.progress(1.0, "cleared")
    return {"cells": len(todo), "dug": dug, "skipped": skipped}


def _empty_known(ctx: SkillContext, t: TargetCell) -> bool:
    """Known air where a block goes: nothing to clear (the build places it)."""
    c = ctx.world.cell_at(t.pos, ctx.turtle.dim)
    return c.known and c.block.is_air


# -- build_layer


@dataclass
class _Report:
    placed: int = 0
    skipped: int = 0
    mismatched: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    approximated: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    unreachable: list[list[int]] = field(default_factory=list[list[int]])
    missing: dict[str, int] = field(default_factory=dict[str, int])

    def dump(self) -> dict[str, Any]:
        return {
            "placed": self.placed,
            "skipped": self.skipped,
            "mismatched": self.mismatched,
            "approximated": self.approximated,
            "unreachable": self.unreachable,
            "missing": self.missing,
        }


def _order(cells: list[TargetCell]) -> list[TargetCell]:
    """Forward placements first, then up, then down; serpentine rows within each group."""

    def group(t: TargetCell) -> int:
        assert t.action is not None
        return {"forward": 0, "up": 1, "down": 2}[t.action.direction]

    return sorted(cells, key=lambda t: (group(t), t.pos.z, t.pos.x if t.pos.z % 2 == 0 else -t.pos.x))


async def _stack_sizes(ctx: SkillContext, items: set[str]) -> dict[str, int]:
    content = optional_service(ctx, "content")
    if content is None or getattr(content, "active_id", None) is None:
        return dict.fromkeys(items, 64)
    infos = {i.id: i.max_stack for i in await content.items(sorted(items))}
    return {i: max(1, infos.get(i, 64)) for i in items}


def _chunk(cells: list[TargetCell], sizes: dict[str, int], slots: int) -> tuple[list[TargetCell], dict[str, int]]:
    """The next cells whose items fit into `slots` inventory slots."""
    wanted: dict[str, int] = {}
    out: list[TargetCell] = []
    for t in cells:
        assert t.item is not None
        trial = {**wanted, t.item: wanted.get(t.item, 0) + 1}
        if sum(math.ceil(n / sizes.get(k, 64)) for k, n in trial.items()) > slots:
            break
        wanted = trial
        out.append(t)
    return out, wanted


async def _carried(ctx: SkillContext) -> dict[str, int]:
    have: dict[str, int] = {}
    for s in await inventory(ctx):
        if s is not None:
            have[s.name] = have.get(s.name, 0) + s.count
    return have


async def _select(ctx: SkillContext, item: str) -> bool:
    for slot, s in enumerate(await inventory(ctx), start=1):
        if s is not None and s.name == item:
            await ctx.turtle.select(slot)
            return True
    return False


async def _stand_for(ctx: SkillContext, t: TargetCell, dim: str) -> tuple[Direction, Heading | None] | None:
    """Walks to where `t` is placed from (as its action says) and returns the direction and heading, or None."""
    a = t.action
    assert a is not None
    for opt in a.options:
        stand = t.pos + opt.stand
        if not _free(ctx, stand, dim):
            continue
        r = await ctx.path.go_to(stand, dig="never", check=False)
        if r.ok:
            return a.direction, opt.heading
    if a.direction != "down":
        # the planned stand is taken: place from above instead (the state may come out differently)
        r = await ctx.path.go_to(t.pos + UP, dig="never", check=False)
        if r.ok:
            return "down", None
    return None


def _free(ctx: SkillContext, v: Vec3, dim: str) -> bool:
    c = ctx.world.cell_at(v, dim)
    return not c.known or c.block.is_air


async def _place_one(ctx: SkillContext, t: TargetCell, dim: str, rep: _Report) -> None:
    a: PlaceAction | None = t.action
    assert a is not None
    assert t.item is not None
    where = await _stand_for(ctx, t, dim)
    if where is None:
        rep.unreachable.append([t.pos.x, t.pos.y, t.pos.z])
        return
    direction, heading = where
    if heading is not None:
        await ctx.turtle.face(heading)
    elif direction == "forward":
        await toward(ctx, t.pos)
    found = await _inspect_at(ctx, direction)
    if placed_ok(t, found):
        rep.skipped += 1
        return
    if not found.is_air and await clear(ctx, direction) == "skipped":
        rep.mismatched.append(_mismatch(t, found, "a protected block is in the way"))
        return
    if not await _select(ctx, t.item):
        rep.missing[t.item] = rep.missing.get(t.item, 0) + 1
        return
    r = await act(ctx, "place", direction)()
    got = await _inspect_at(ctx, direction)
    if not r.ok:
        rep.mismatched.append(_mismatch(t, got, f"place failed: {r.reason}"))
        return
    rep.placed += 1
    if not placed_ok(t, got):
        rep.mismatched.append(_mismatch(t, got, "placed differently"))
    elif a.placeability == "approximate":
        rep.approximated.append({"x": t.pos.x, "y": t.pos.y, "z": t.pos.z, "block": a.block, "reason": a.reason})


def _mismatch(t: TargetCell, found: BlockState, reason: str) -> dict[str, Any]:
    return {
        "x": t.pos.x,
        "y": t.pos.y,
        "z": t.pos.z,
        "wanted": state_string(t.want),
        "found": state_string(found),
        "reason": reason,
    }


@skill(
    name="build_layer",
    params=BuildLayerParams,
    description="Place one layer of a blueprint (or a section of it) with materials from storage; every placement "
    "is inspected.",
)
async def build_layer(ctx: SkillContext, p: BuildLayerParams) -> dict[str, Any]:
    svc = _blueprints(ctx)
    placement = p.placement(ctx)
    dim = placement.dim
    targets = await svc.targets(p.blueprint_id, placement, y=p.layer_y, area=p.area())
    wanted = [t for t in targets if t.want.name is not None and t.action is not None and t.item is not None]
    impossible = [t for t in wanted if t.action is not None and t.action.placeability == "impossible"]
    todo = [t for t in wanted if t not in impossible and not placed_ok(t, _here(ctx, t.pos, dim))]
    rep = _Report(skipped=len(wanted) - len(impossible) - len(todo))
    restored = ctx.restored or {}
    rep.placed = int(restored.get("placed", 0))
    todo = _order(todo)
    sizes = await _stack_sizes(ctx, {t.item for t in todo if t.item})
    has_storage = bool(ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage"))
    keep = dict(ctx.policies.keep_items)
    total = max(1, len(todo))
    done = 0
    while todo:
        if has_storage:
            await store_all(ctx, keep=keep)
            free = sum(1 for s in await inventory(ctx) if s is None)
            chunk, need = _chunk(todo, sizes, max(1, free))
            got = await take_from_storage(ctx, need)
            if not got:
                missing = {k: sum(1 for t in todo if t.item == k) for k in need}
                await store_all(ctx, keep=keep)
                ctx.need_help("building materials missing from storage", missing=missing, **rep.dump())
        else:
            chunk = list(todo)
        todo = todo[len(chunk) :]
        await _fuel_check(ctx, 3 * len(chunk) + ctx.pos.manhattan(chunk[0].pos))
        for t in chunk:
            await _place_one(ctx, t, dim, rep)
            done += 1
            if done % 8 == 0:
                await ctx.progress(done / total, f"layer {p.layer_y}: {done}/{total}")
        await ctx.checkpoint({"placed": rep.placed})
        if not has_storage:
            break
    if has_storage:
        await store_all(ctx, keep=keep)
    if rep.missing:
        ctx.need_help("building materials ran out", **rep.dump())
    await ctx.progress(1.0, f"layer {p.layer_y} done")
    return {"layer_y": p.layer_y, "impossible": len(impossible), **rep.dump()}


# -- verify_build


@skill(
    name="verify_build",
    params=VerifyParams,
    description="Compare a built blueprint with the world (inspecting cells the world model hasn't seen) and "
    "report the differences, the cells that can't be built and the approximated ones.",
)
async def verify_build(ctx: SkillContext, p: VerifyParams) -> dict[str, Any]:
    svc = _blueprints(ctx)
    placement = p.placement(ctx)
    dim = placement.dim
    targets = await svc.targets(p.blueprint_id, placement, area=p.area())
    if p.y1 is not None or p.y2 is not None:
        lo = p.y1 if p.y1 is not None else -(1 << 20)
        hi = p.y2 if p.y2 is not None else 1 << 20
        targets = [t for t in targets if min(lo, hi) <= t.pos.y <= max(lo, hi)]
    differences: list[dict[str, Any]] = []
    impossible: list[dict[str, Any]] = []
    approximate: list[dict[str, Any]] = []
    unknown: list[list[int]] = []
    for t in targets:
        found = _here(ctx, t.pos, dim)
        if found is None and p.inspect_unknown and await go_next_to(ctx, t.pos, dig="never"):
            found = await _inspect_at(ctx, await toward(ctx, t.pos))
        if t.action is not None and t.action.placeability == "impossible":
            impossible.append(
                {"x": t.pos.x, "y": t.pos.y, "z": t.pos.z, "block": state_string(t.want), "reason": t.action.reason}
            )
            continue
        if found is None:
            unknown.append([t.pos.x, t.pos.y, t.pos.z])
            continue
        if not placed_ok(t, found):
            differences.append(_mismatch(t, found, "differs"))
        elif t.action is not None and t.action.placeability == "approximate":
            approximate.append({"x": t.pos.x, "y": t.pos.y, "z": t.pos.z, "block": state_string(t.want)})
    return {
        "checked": len(targets),
        "differences": differences,
        "impossible": impossible,
        "approximate": approximate,
        "unknown": unknown,
        "ok": not differences and not unknown,
    }


__all__ = [
    "BuildLayerParams",
    "ClearParams",
    "VerifyParams",
    "build_layer",
    "clear_area",
    "placed_ok",
    "verify_build",
]
