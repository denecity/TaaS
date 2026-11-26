"""Logistics skills: `unload`, `refuel`, `fetch_items`, `deliver`."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from taas.core import TaasModel
from taas.skills.context import SkillContext
from taas.skills.core.common import Direction, act, go_to_container, inventory, refuel_from_inventory
from taas.skills.core.containers import list_container, observe_container, take_items
from taas.skills.framework import skill
from taas.world import FUEL

MAX_SUCKS = 32


def _keep(ctx: SkillContext, extra: dict[str, int] | None = None) -> dict[str, int]:
    """What unloading keeps: the swarm's `keep_items`, plus one stack of fuel."""
    keep = dict(ctx.policies.keep_items)
    keep.update(extra or {})
    return keep


class UnloadParams(TaasModel):
    keep: dict[str, int] = Field(default_factory=dict)
    """Extra items to keep (name → count)."""
    container_id: str | None = None


@skill(
    name="unload",
    params=UnloadParams,
    description="Put everything except kept items and one stack of fuel into the swarm's storage.",
)
async def unload(ctx: SkillContext, p: UnloadParams) -> dict[str, Any]:
    keep = _keep(ctx, p.keep)
    containers = (
        [ctx.swarms.container(p.container_id)]
        if p.container_id
        else ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage")
    )
    if not containers:
        ctx.need_help("no storage container for this swarm")
    stored: dict[str, int] = {}
    fuel_kept = False
    pending = True
    for c in containers:
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        pending = False
        left: dict[str, int] = dict(keep)
        for slot, stack in enumerate(await inventory(ctx), start=1):
            if stack is None:
                continue
            if left.get(stack.name, 0) > 0:
                left[stack.name] -= min(left[stack.name], stack.count)
                continue
            if not fuel_kept and ctx.category(stack.name, "item") == FUEL:
                fuel_kept = True
                continue
            await ctx.turtle.select(slot)
            before = stack.count
            r = await act(ctx, "drop", direction)()
            if not r.ok:
                pending = True
                break
            after = await ctx.turtle.get_item_count(slot)
            stored[stack.name] = stored.get(stack.name, 0) + before - after
            if after:
                pending = True
                break
        await observe_container(ctx, c, direction)
        if not pending:
            break
    if pending:
        ctx.need_help("storage is full or unreachable", stored=stored)
    await ctx.turtle.select(1)
    return {"stored": stored}


class RefuelParams(TaasModel):
    target: int | None = None


@skill(name="refuel", params=RefuelParams, description="Refuel from carried fuel, then from the swarm's fuel sources.")
async def refuel(ctx: SkillContext, p: RefuelParams) -> dict[str, Any]:
    target = p.target or ctx.policies.refuel_target
    fuel = await refuel_from_inventory(ctx, target)
    sources = ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "fuel")
    for c in sources:
        if fuel >= target:
            break
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        fuel = await _refuel_from(ctx, direction, target)
    if fuel < min(target, ctx.policies.refuel_below):
        ctx.need_help(f"not enough fuel ({fuel}); put fuel into a fuel source", fuel=fuel)
    return {"fuel": fuel}


async def _empty_slot(ctx: SkillContext) -> int | None:
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if stack is None:
            return slot
    return None


async def _refuel_from(ctx: SkillContext, direction: Direction, target: int) -> int:
    fuel = await ctx.turtle.get_fuel_level()
    returned: list[int] = []
    for _ in range(MAX_SUCKS):
        if not isinstance(fuel, int) or fuel >= target:
            break
        slot = await _empty_slot(ctx)
        if slot is None:
            break
        await ctx.turtle.select(slot)
        if not (await act(ctx, "suck", direction)()).ok:
            break
        stack = await ctx.turtle.get_item_detail(slot)
        if stack is None:
            break
        if ctx.category(stack.name, "item") != FUEL:
            returned.append(slot)
            continue
        fuel = await refuel_from_inventory(ctx, target)
        if await ctx.turtle.get_item_count(slot):
            await act(ctx, "drop", direction)()  # leftover fuel goes back
    for slot in returned:
        await ctx.turtle.select(slot)
        await act(ctx, "drop", direction)()
    return fuel if isinstance(fuel, int) else 1 << 30


class FetchItemsParams(TaasModel):
    items: dict[str, int]
    container_ids: list[str] = Field(default_factory=list)


@skill(name="fetch_items", params=FetchItemsParams, description="Take items from storage containers.")
async def fetch_items(ctx: SkillContext, p: FetchItemsParams) -> dict[str, Any]:
    async def have() -> dict[str, int]:
        out: dict[str, int] = {}
        for s in await inventory(ctx):
            if s is not None:
                out[s.name] = out.get(s.name, 0) + s.count
        return out

    start = await have()
    wanted = {k: start.get(k, 0) + v for k, v in p.items.items()}
    containers = (
        [ctx.swarms.container(i) for i in p.container_ids]
        if p.container_ids
        else ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage")
    )
    for c in containers:
        now = await have()
        if all(now.get(k, 0) >= v for k, v in wanted.items()):
            break
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        if await list_container(ctx, direction) is not None:
            need = {k: v - now.get(k, 0) for k, v in wanted.items() if v > now.get(k, 0)}
            await take_items(ctx, direction, need)
            await observe_container(ctx, c, direction)
            continue
        put_back: list[int] = []
        for _ in range(MAX_SUCKS):
            now = await have()
            if all(now.get(k, 0) >= v for k, v in wanted.items()):
                break
            slot = await _empty_slot(ctx)
            if slot is None:
                break
            await ctx.turtle.select(slot)
            if not (await act(ctx, "suck", direction)()).ok:
                break
            stack = await ctx.turtle.get_item_detail(slot)
            if stack is not None and stack.name not in wanted:
                put_back.append(slot)
        for slot in put_back:
            await ctx.turtle.select(slot)
            await act(ctx, "drop", direction)()
    got = await have()
    missing = {k: v - got.get(k, 0) for k, v in wanted.items() if got.get(k, 0) < v}
    if missing:
        ctx.need_help("items not found in storage", missing=missing)
    return {"fetched": {k: got.get(k, 0) - start.get(k, 0) for k in p.items}}


class DeliverParams(TaasModel):
    container_id: str
    items: dict[str, int] | None = None
    """Name → count; None delivers everything."""


@skill(name="deliver", params=DeliverParams, description="Put items into a given container.")
async def deliver(ctx: SkillContext, p: DeliverParams) -> dict[str, Any]:
    c = ctx.swarms.container(p.container_id)
    direction = await go_to_container(ctx, c)
    if direction is None:
        ctx.need_help(f"container {c.id} is unreachable")
    left = dict(p.items) if p.items is not None else None
    delivered: dict[str, int] = {}
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if stack is None or (left is not None and left.get(stack.name, 0) <= 0):
            continue
        n = stack.count if left is None else min(stack.count, left[stack.name])
        await ctx.turtle.select(slot)
        r = await act(ctx, "drop", direction)(n)
        if not r.ok:
            ctx.need_help(f"container {c.id} is full", delivered=delivered)
        moved = stack.count - await ctx.turtle.get_item_count(slot)
        delivered[stack.name] = delivered.get(stack.name, 0) + moved
        if left is not None:
            left[stack.name] -= moved
    await observe_container(ctx, c, direction)
    if left is not None and any(v > 0 for v in left.values()):
        ctx.need_help("not carrying everything to deliver", missing={k: v for k, v in left.items() if v > 0})
    return {"delivered": delivered}
