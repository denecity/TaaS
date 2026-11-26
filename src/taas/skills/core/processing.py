"""Process skills (IMPLEMENTATION_PLAN 6.2): crafting in the turtle, operating furnace-like and other inventory
machines, placing single-block machines, and `run_process`, which picks the skill for a recipe's process type.

Every process skill follows the storage-hub model: it stores the inventory, takes exactly the inputs for one round
from storage, runs the round, and stores the outputs. Rounds are checkpointed, so a resumed task continues.
"""

from __future__ import annotations

import math
from typing import Any

from pydantic import Field

from taas.content import ItemRef, Recipe
from taas.core import TaasModel, Vec3
from taas.processes import Machine, MachineService, MachineType, ProcessRegistry, ProcessType, port_access
from taas.skills.context import SkillContext
from taas.skills.core.common import Direction, act, clear, go_to_container, inventory
from taas.skills.core.containers import observe_container, optional_service, service, store_all, take_from_storage
from taas.skills.framework import skill

GRID_SLOTS = (1, 2, 3, 5, 6, 7, 9, 10, 11)
OUTPUT_SLOT = 16
MACHINE_INPUT_LIMIT = 64
POLL_S = 5.0
SITE_RADIUS = 6


class ProcessParams(TaasModel):
    recipe_id: str
    batches: int = Field(default=1, ge=1, le=100_000)
    inputs: dict[str, str] = Field(default_factory=dict)
    """Ingredient index → item (for tag ingredients); missing ones are chosen from stock."""
    fuel: str | None = None
    machine_id: str | None = None
    expect: dict[str, int] = Field(default_factory=dict)
    """For manual processes: items that must be in storage before the task counts as done."""


# -- shared


def _registry(ctx: SkillContext) -> ProcessRegistry:
    return service(ctx, "process_registry")


def _machines(ctx: SkillContext) -> MachineService:
    return service(ctx, "machines")


async def _recipe(ctx: SkillContext, recipe_id: str) -> Recipe:
    r: Recipe = await service(ctx, "content").recipe(recipe_id)
    if not r.outputs:
        ctx.need_help(f"recipe {recipe_id} has no item output")
    return r


async def resolve_inputs(ctx: SkillContext, r: Recipe, given: dict[str, str]) -> list[str]:
    """The concrete item for each ingredient: the given one, else the option most in stock, else the first."""
    content = service(ctx, "content")
    stock = optional_service(ctx, "stock")
    have: dict[str, int] = stock.storage(ctx.swarm.id if ctx.swarm else None) if stock is not None else {}
    out: list[str] = []
    for i, ing in enumerate(r.inputs):
        if str(i) in given:
            out.append(given[str(i)])
            continue
        cands: list[str] = []
        for o in ing.options:
            cands.extend([o.item] if isinstance(o, ItemRef) else await content.tag_members(o.tag))
        if not cands:
            ctx.need_help(f"ingredient {i} of {r.id} has no items", ingredient=ing.refs())
        out.append(max(cands, key=lambda c: (have.get(c, 0), -cands.index(c))))
    return out


def craft_layout(r: Recipe, chosen: list[str]) -> dict[int, str]:
    """Turtle slot → item for one craft (the 3x3 grid is slots 1-3, 5-7 and 9-11)."""
    cells: dict[int, str] = {}
    if r.shape is not None:
        rows = [row for row in r.shape if any(c is not None for c in row)]
        width = max((len(row) for row in rows), default=0)
        cols = [x for x in range(width) if any(x < len(row) and row[x] is not None for row in rows)]
        if not rows or len(rows) > 3 or not cols or cols[-1] - cols[0] >= 3:
            raise ValueError(f"recipe {r.id} doesn't fit a 3x3 grid")
        for y, row in enumerate(rows):
            for x in range(cols[0], cols[-1] + 1):
                idx = row[x] if x < len(row) else None
                if idx is not None:
                    cells[GRID_SLOTS[y * 3 + x - cols[0]]] = chosen[idx]
        return cells
    flat = [chosen[i] for i, ing in enumerate(r.inputs) for _ in range(max(1, ing.count))]
    if len(flat) > len(GRID_SLOTS):
        raise ValueError(f"recipe {r.id} needs {len(flat)} grid cells")
    return {GRID_SLOTS[k]: item for k, item in enumerate(flat)}


async def _max_stacks(ctx: SkillContext, items: set[str]) -> dict[str, int]:
    content = service(ctx, "content")
    infos = {i.id: i.max_stack for i in await content.items(sorted(items))}
    return {i: max(1, infos.get(i, 64)) for i in items}


async def _count(ctx: SkillContext, name: str) -> int:
    return sum(s.count for s in await inventory(ctx) if s is not None and s.name == name)


async def _take_or_help(ctx: SkillContext, wanted: dict[str, int], *, slot: int | None = None) -> None:
    got = await take_from_storage(ctx, wanted, slot=slot)
    missing = {k: v - got.get(k, 0) for k, v in wanted.items() if got.get(k, 0) < v}
    if missing:
        await store_all(ctx)
        ctx.need_help("inputs missing from storage", missing=missing)


# -- crafting


@skill(
    name="craft_in_turtle",
    params=ProcessParams,
    requires={"can_craft"},
    description="Craft a recipe with the turtle's crafting table: take inputs from storage, craft, store outputs.",
)
async def craft_in_turtle(ctx: SkillContext, p: ProcessParams) -> dict[str, Any]:
    r = await _recipe(ctx, p.recipe_id)
    chosen = await resolve_inputs(ctx, r, p.inputs)
    try:
        layout = craft_layout(r, chosen)
    except ValueError as e:
        ctx.need_help(str(e))
    out = r.outputs[0]
    stacks = await _max_stacks(ctx, {*layout.values(), out.item})
    per_round = max(1, min([*(stacks[i] for i in layout.values()), stacks[out.item] // max(1, out.count)]))
    done = int((ctx.restored or {}).get("done", 0))
    made = int((ctx.restored or {}).get("made", 0))
    while done < p.batches:
        n = min(per_round, p.batches - done)
        await store_all(ctx)
        for slot, item in layout.items():
            await _take_or_help(ctx, {item: n}, slot=slot)
        await ctx.turtle.select(OUTPUT_SLOT)
        before = await _count(ctx, out.item)
        res = await ctx.turtle.craft(n)
        if not res.ok:
            await store_all(ctx)
            ctx.need_help(f"crafting {r.id} failed: {res.reason}", recipe=r.id)
        made += await _count(ctx, out.item) - before
        done += n
        await ctx.checkpoint({"done": done, "made": made})
        await ctx.progress(done / p.batches, f"{done}/{p.batches} crafts")
    await store_all(ctx)
    return {"recipe": r.id, "batches": done, "made": {out.item: made}}


# -- machines with item ports


async def _go_to_port(ctx: SkillContext, m: Machine, mt: MachineType, port: str) -> Direction:
    spec = mt.port(port)
    if spec is None:
        ctx.need_help(f"machine type {mt.id} has no {port!r} port")
    acc = port_access(m, spec)
    await ctx.path.go_to(acc.stand)
    if acc.heading is not None:
        await ctx.turtle.face(acc.heading)
    return acc.direction


async def _drop_into(ctx: SkillContext, direction: Direction, items: dict[str, int]) -> dict[str, int]:
    left = dict(items)
    moved: dict[str, int] = {}
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if stack is None or left.get(stack.name, 0) <= 0:
            continue
        n = min(stack.count, left[stack.name])
        await ctx.turtle.select(slot)
        await act(ctx, "drop", direction)(n)
        got = stack.count - await ctx.turtle.get_item_count(slot)
        left[stack.name] -= got
        moved[stack.name] = moved.get(stack.name, 0) + got
    return moved


def _pick_fuel(ctx: SkillContext, proc: ProcessType, given: str | None) -> tuple[str, float] | None:
    if not proc.fuel:
        return None
    if given and given in proc.fuel:
        return given, proc.fuel[given]
    stock = optional_service(ctx, "stock")
    have: dict[str, int] = stock.storage(ctx.swarm.id if ctx.swarm else None) if stock is not None else {}
    item = max(proc.fuel, key=lambda f: (have.get(f, 0) >= 1, proc.fuel[f]))
    return item, proc.fuel[item]


async def _find_machine(ctx: SkillContext, proc: ProcessType, machine_id: str | None) -> tuple[Machine, MachineType]:
    machines = _machines(ctx)
    m = (
        machines.get(machine_id)
        if machine_id
        else machines.ready(proc.machine_types, ctx.swarm.id if ctx.swarm else None, ctx.pos)
    )
    if m is None:
        ctx.need_help(f"no ready machine for {proc.id} (one of {', '.join(proc.machine_types)})")
    return m, machines.type_of(m)


async def operate_machine(ctx: SkillContext, p: ProcessParams) -> dict[str, Any]:
    """Runs a recipe in a machine with `input` / `fuel` / `output` item ports, round by round."""
    r = await _recipe(ctx, p.recipe_id)
    proc = _registry(ctx).process_for(r)
    if proc is None or proc.manual:
        ctx.need_help(f"{r.type} has no automated process")
    m, mt = await _find_machine(ctx, proc, p.machine_id)
    machines = _machines(ctx)
    chosen = await resolve_inputs(ctx, r, p.inputs)
    fuel = _pick_fuel(ctx, proc, p.fuel) if mt.port("fuel") is not None else None
    out = r.outputs[0]
    per_batch: dict[str, int] = {}
    for i, ing in enumerate(r.inputs):
        if ing.consumed:
            per_batch[chosen[i]] = per_batch.get(chosen[i], 0) + ing.count
    per_round = max(1, MACHINE_INPUT_LIMIT // max(per_batch.values(), default=1))
    seconds = (r.duration_ticks / 20) if r.duration_ticks else proc.time_s_per_item
    done = int((ctx.restored or {}).get("done", 0))
    made = int((ctx.restored or {}).get("made", 0))
    while done < p.batches:
        n = min(per_round, p.batches - done)
        await store_all(ctx)
        wanted = {k: v * n for k, v in per_batch.items()}
        if fuel is not None:
            wanted[fuel[0]] = wanted.get(fuel[0], 0) + math.ceil(n / fuel[1])
        await _take_or_help(ctx, wanted)
        await machines.set_status(m.id, "busy")
        direction = await _go_to_port(ctx, m, mt, "input")
        await _drop_into(ctx, direction, {k: v * n for k, v in per_batch.items()})
        if fuel is not None:
            direction = await _go_to_port(ctx, m, mt, "fuel")
            await _drop_into(ctx, direction, {fuel[0]: math.ceil(n / fuel[1])})
        expected = n * out.count
        collected = 0
        direction = await _go_to_port(ctx, m, mt, "output")
        start = ctx.clock.monotonic()
        limit_s = n * seconds * 2 + 60
        await ctx.clock.sleep(min(n * seconds, POLL_S))
        while collected < expected:
            before = await _count(ctx, out.item)
            empty = next((i for i, s in enumerate(await inventory(ctx), start=1) if s is None), None)
            if empty is None:
                await store_all(ctx)
                direction = await _go_to_port(ctx, m, mt, "output")
                continue
            await ctx.turtle.select(empty)
            await act(ctx, "suck", direction)()
            collected += await _count(ctx, out.item) - before
            if collected >= expected:
                break
            if ctx.clock.monotonic() - start > limit_s:
                await machines.set_status(m.id, "unknown")
                ctx.need_help(
                    f"{m.label or m.id} produced {collected}/{expected} {out.item}; is it fuelled and working?",
                    machine_id=m.id,
                )
            await ctx.progress((done + n * collected / max(1, expected)) / p.batches, "waiting for the machine")
            await ctx.clock.sleep(min(POLL_S, max(1.0, (expected - collected) / out.count * seconds)))
        await machines.set_status(m.id, "ready")
        made += collected
        done += n
        await ctx.checkpoint({"done": done, "made": made})
        await ctx.progress(done / p.batches, f"{done}/{p.batches} batches")
    await store_all(ctx)
    return {"recipe": r.id, "batches": done, "made": {out.item: made}, "machine_id": m.id}


@skill(
    name="operate_furnace_like",
    params=ProcessParams,
    description="Smelt (or blast, smoke) a recipe in a furnace-like machine: input on top, fuel at the side, "
    "output below.",
)
async def operate_furnace_like(ctx: SkillContext, p: ProcessParams) -> dict[str, Any]:
    return await operate_machine(ctx, p)


@skill(
    name="operate_inventory_machine",
    params=ProcessParams,
    description="Run a recipe in a machine with item input and output ports (no fuel).",
)
async def operate_inventory_machine(ctx: SkillContext, p: ProcessParams) -> dict[str, Any]:
    return await operate_machine(ctx, p)


# -- run_process (dispatch + manual)


async def _refresh_storage(ctx: SkillContext) -> dict[str, int]:
    total: dict[str, int] = {}
    for c in ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage"):
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        for k, v in (await observe_container(ctx, c, direction) or {}).items():
            total[k] = total.get(k, 0) + v
    return total


@skill(
    name="run_process",
    params=ProcessParams,
    description="Run a recipe with the skill of its process type. Manual processes wait for the operator: the "
    "task asks for help until the expected items are in storage.",
)
async def run_process(ctx: SkillContext, p: ProcessParams) -> dict[str, Any]:
    r = await _recipe(ctx, p.recipe_id)
    proc = _registry(ctx).process_for(r)
    if proc is None or proc.manual or r.fluid_inputs:
        expect = p.expect or {r.outputs[0].item: r.outputs[0].count * p.batches}
        have = await _refresh_storage(ctx)
        missing = {k: v - have.get(k, 0) for k, v in expect.items() if have.get(k, 0) < v}
        if missing:
            ctx.need_help(
                f"{r.id} is done by hand: make it ({p.batches}x) and put the outputs into storage",
                recipe=r.id,
                missing=missing,
            )
        return {"recipe": r.id, "manual": True, "in_storage": {k: have.get(k, 0) for k in expect}}
    assert proc.skill is not None
    return await ctx.run(proc.skill, p.model_dump())


# -- placing machines


class PlaceMachineParams(TaasModel):
    machine_type: str
    x: int | None = None
    y: int | None = None
    z: int | None = None
    label: str = ""


def _air(ctx: SkillContext, v: Vec3) -> bool:
    c = ctx.world.cell_at(v, ctx.turtle.dim)
    return c.known and c.block.is_air


def find_site(ctx: SkillContext, mt: MachineType, around: Vec3) -> Vec3 | None:
    """A cell near `around` where the machine and every port's standing cell are known air, away from other
    machines and containers."""
    machines = _machines(ctx)
    taken = {m.vec for m in machines.list()}
    taken |= {c.vec for c in ctx.swarms.containers.values()}
    for r in range(1, SITE_RADIUS + 1):
        ring = [
            Vec3(around.x + dx, around.y + dy, around.z + dz)
            for dx in range(-r, r + 1)
            for dz in range(-r, r + 1)
            for dy in (0, 1)
            if max(abs(dx), abs(dz)) == r
        ]
        for v in sorted(ring, key=lambda c: (c.manhattan(around), c.y, c.x, c.z)):
            if any(v.manhattan(t) <= 2 for t in taken):
                continue
            probe = Machine(id="probe", type=mt.id, x=v.x, y=v.y, z=v.z)
            cells = [v + f for f in mt.footprint] + [port_access(probe, s).stand for s in mt.ports]
            if all(_air(ctx, c) for c in cells):
                return v
    return None


@skill(
    name="place_machine",
    params=PlaceMachineParams,
    description="Place a single-block machine from storage (near the storage, or at a given cell) and register it.",
)
async def place_machine(ctx: SkillContext, p: PlaceMachineParams) -> dict[str, Any]:
    mt = _registry(ctx).machine_type(p.machine_type)
    if mt is None:
        ctx.need_help(f"unknown machine type {p.machine_type}")
    if mt.kind != "block" or mt.block is None:
        ctx.need_help(f"{mt.id} is a {mt.kind}; build it from its blueprint")
    if p.x is not None and p.y is not None and p.z is not None:
        site = Vec3(p.x, p.y, p.z)
    else:
        storage = ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage")
        around = storage[0].vec if storage else ctx.pos
        found = find_site(ctx, mt, around)
        if found is None:
            ctx.need_help(f"no free (known, empty) site for a {mt.title} near {around}; scan the area or give x/y/z")
        site = found
    await store_all(ctx)
    await _take_or_help(ctx, {mt.block: 1})
    await ctx.path.go_to(site + Vec3(0, 1, 0))
    if await clear(ctx, "down") == "skipped":
        ctx.need_help(f"the site {site} is blocked by a protected block")
    slot = next(i for i, s in enumerate(await inventory(ctx), start=1) if s is not None and s.name == mt.block)
    await ctx.turtle.select(slot)
    r = await ctx.turtle.place_down()
    insp = await ctx.turtle.inspect_down()
    if not r.ok or insp.block is None or insp.block.name != mt.block:
        ctx.need_help(f"couldn't place {mt.block} at {site}: {r.reason}")
    m = await _machines(ctx).add(
        type=mt.id, x=site.x, y=site.y, z=site.z, swarm_id=ctx.swarm.id if ctx.swarm else None, label=p.label
    )
    return {"machine_id": m.id, "x": site.x, "y": site.y, "z": site.z}
