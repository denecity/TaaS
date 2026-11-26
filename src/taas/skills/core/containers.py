"""Container helpers (P9): listing through the generic inventory peripheral, taking exact items, storing everything,
and reporting what containers hold to the stock service."""

from __future__ import annotations

from typing import Any

from taas.core import TaasError
from taas.fleet import ItemStack
from taas.skills.context import SkillContext
from taas.skills.core.common import Direction, act, go_to_container, inventory
from taas.swarms import ContainerRef

SIDE_NAMES: dict[str, str] = {"forward": "front", "up": "top", "down": "bottom"}
MAX_TAKE_ROUNDS = 64


def service(ctx: SkillContext, name: str) -> Any:
    """A higher-level service from `ctx.services` (content, machines, stock, ...); asks for help if it's missing."""
    svc = getattr(ctx.services, name, None) if ctx.services is not None else None
    if svc is None:
        ctx.need_help(f"the {name} service is not available to skills")
    return svc


def optional_service(ctx: SkillContext, name: str) -> Any:
    return getattr(ctx.services, name, None) if ctx.services is not None else None


def parse_listing(value: Any) -> dict[int, tuple[str, int]]:
    """An inventory peripheral's `list()` result (a table keyed by slot) as slot → (item, count)."""
    pairs: list[tuple[Any, Any]] = []
    if isinstance(value, dict):
        pairs = list(value.items())  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    elif isinstance(value, list):
        pairs = [(i + 1, v) for i, v in enumerate(value)]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    out: dict[int, tuple[str, int]] = {}
    for k, v in pairs:
        if not isinstance(v, dict):
            continue
        try:
            out[int(k)] = (str(v["name"]), int(v.get("count", 1)))  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType]
        except (KeyError, TypeError, ValueError):
            continue
    return out


def totals(listing: dict[int, tuple[str, int]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, count in listing.values():
        out[name] = out.get(name, 0) + count
    return out


async def list_container(ctx: SkillContext, direction: Direction) -> dict[int, tuple[str, int]] | None:
    """Lists the adjacent inventory; None if it can't be wrapped as a peripheral."""
    try:
        values = await ctx.turtle.peripheral(SIDE_NAMES[direction]).call("list")
    except TaasError:
        return None
    return parse_listing(values[0]) if values else None


async def observe_container(ctx: SkillContext, c: ContainerRef, direction: Direction) -> dict[str, int] | None:
    """Lists a container the turtle stands next to and reports its contents to the stock service."""
    listing = await list_container(ctx, direction)
    if listing is None:
        return None
    contents = totals(listing)
    stock = optional_service(ctx, "stock")
    if stock is not None:
        await stock.observe_container(c.id, contents)
    return contents


async def _size(ctx: SkillContext, side: str) -> int:
    try:
        return int(await ctx.turtle.peripheral(side).call1("size"))
    except (TaasError, TypeError, ValueError):
        return 0


async def _count(ctx: SkillContext, name: str) -> int:
    return sum(s.count for s in await inventory(ctx) if s is not None and s.name == name)


async def take_items(
    ctx: SkillContext, direction: Direction, wanted: dict[str, int], *, slot: int | None = None
) -> dict[str, int]:
    """Takes exactly the wanted items from the adjacent container.

    `suck` always takes from the container's first non-empty slot, so the wanted stack is moved to slot 1 first with
    the container's own `pushItems` (IN_GAME_CHECKLIST X2). With `slot`, items go into that turtle slot (empty or
    holding the same item). Returns what was taken."""
    side = SIDE_NAMES[direction]
    taken: dict[str, int] = {}
    for _ in range(MAX_TAKE_ROUNDS):
        need = {k: v - taken.get(k, 0) for k, v in wanted.items() if v - taken.get(k, 0) > 0}
        if not need:
            break
        listing = await list_container(ctx, direction)
        if listing is None:
            break
        found = sorted(s for s, (name, _n) in listing.items() if name in need)
        if not found:
            break
        src = found[0]
        name, count = listing[src]
        if src != 1:
            if 1 in listing:
                size = await _size(ctx, side)
                free = next((i for i in range(2, size + 1) if i not in listing), None)
                if free is None:
                    break
                await ctx.turtle.peripheral(side).call("pushItems", side, 1, 64, free)
            await ctx.turtle.peripheral(side).call("pushItems", side, src, 64, 1)
        if slot is None:
            empty = next((i for i, s in enumerate(await inventory(ctx), start=1) if s is None), None)
            if empty is None:
                break
            await ctx.turtle.select(empty)
        else:
            await ctx.turtle.select(slot)
        before = await _count(ctx, name)
        r = await act(ctx, "suck", direction)(min(need[name], count))
        after = await _count(ctx, name)
        taken[name] = taken.get(name, 0) + max(0, after - before)
        if not r.ok or after <= before:
            break
    return taken


async def _leftovers(ctx: SkillContext, keep: dict[str, int]) -> list[tuple[int, ItemStack]]:
    left = dict(keep)
    out: list[tuple[int, ItemStack]] = []
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if stack is None:
            continue
        if left.get(stack.name, 0) > 0:
            left[stack.name] -= min(left[stack.name], stack.count)
            continue
        out.append((slot, stack))
    return out


async def store_all(ctx: SkillContext, *, keep: dict[str, int] | None = None) -> dict[str, int]:
    """Puts the whole inventory (except `keep`) into the swarm's storage and reports the containers' contents."""
    keep = keep or {}
    stored: dict[str, int] = {}
    if not await _leftovers(ctx, keep):
        return stored
    containers = ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage")
    if not containers:
        ctx.need_help("no storage container for this swarm")
    for c in containers:
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        for slot, stack in await _leftovers(ctx, keep):
            await ctx.turtle.select(slot)
            r = await act(ctx, "drop", direction)()
            moved = stack.count - await ctx.turtle.get_item_count(slot)
            stored[stack.name] = stored.get(stack.name, 0) + moved
            if not r.ok:
                break
        await observe_container(ctx, c, direction)
        if not await _leftovers(ctx, keep):
            break
    if await _leftovers(ctx, keep):
        ctx.need_help("storage is full or unreachable", stored=stored)
    await ctx.turtle.select(1)
    return stored


async def take_from_storage(ctx: SkillContext, wanted: dict[str, int], *, slot: int | None = None) -> dict[str, int]:
    """Takes items from the swarm's storage containers (the ones known to hold them first)."""
    swarm_id = ctx.swarm.id if ctx.swarm else None
    containers = list(ctx.swarms.containers_for(swarm_id, "storage"))
    stock = optional_service(ctx, "stock")
    if stock is not None:
        holding = {cid for item in wanted for cid, _n in stock.where(item, swarm_id)}
        containers.sort(key=lambda c: c.id not in holding)
    got: dict[str, int] = {}
    for c in containers:
        need = {k: v - got.get(k, 0) for k, v in wanted.items() if v - got.get(k, 0) > 0}
        if not need:
            break
        known: dict[str, int] = stock.container(c.id) if stock is not None else {}
        if known and not any(known.get(k, 0) for k in need):
            continue
        direction = await go_to_container(ctx, c)
        if direction is None:
            continue
        for k, v in (await take_items(ctx, direction, need, slot=slot)).items():
            got[k] = got.get(k, 0) + v
        await observe_container(ctx, c, direction)
    return got
