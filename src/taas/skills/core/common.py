"""Helpers the core skills share: directional calls, clearing a cell, junk, capacity checks, containers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from taas.coord import WalkResult
from taas.core import Vec3
from taas.fleet import ItemStack
from taas.skills.context import SkillContext
from taas.skills.framework import MaintenanceNeeded
from taas.swarms import ContainerRef
from taas.world import CONTAINER, DANGEROUS, FUEL, JUNK, PROTECTED

Direction = Literal["forward", "up", "down"]
NEVER_DIG = frozenset({PROTECTED, DANGEROUS, CONTAINER})
FUEL_RESERVE = 100
MAX_FALLING = 32


def act(ctx: SkillContext, verb: str, direction: Direction) -> Callable[..., Awaitable[Any]]:
    """`ctx.turtle.<verb>` for forward, `<verb>_up` / `<verb>_down` otherwise."""
    return getattr(ctx.turtle, verb if direction == "forward" else f"{verb}_{direction}")


def offset(ctx: SkillContext, direction: Direction) -> Vec3:
    if direction == "up":
        return ctx.pos + Vec3(0, 1, 0)
    if direction == "down":
        return ctx.pos - Vec3(0, 1, 0)
    from taas.core import Heading

    return ctx.pos + Heading(ctx.pose.heading).delta


async def clear(ctx: SkillContext, direction: Direction) -> Literal["air", "dug", "skipped"]:
    """Empties the cell in `direction`: inspects it first and never digs protected, dangerous or container blocks.
    Keeps digging while falling blocks refill the cell."""
    insp = await act(ctx, "inspect", direction)()
    if not insp.ok or insp.block is None:
        return "air"
    if ctx.category(insp.block.name) in NEVER_DIG:
        return "skipped"
    dug = False
    for _ in range(MAX_FALLING):
        r = await act(ctx, "dig", direction)()
        if not r.ok:
            if r.reason == "Nothing to dig here":
                return "dug" if dug else "air"
            return "skipped"
        dug = True
        if direction == "down" or not await act(ctx, "detect", direction)():
            break
        again = await act(ctx, "inspect", direction)()
        if again.ok and again.block is not None and ctx.category(again.block.name) in NEVER_DIG:
            break
    return "dug"


async def inventory(ctx: SkillContext) -> list[ItemStack | None]:
    return await ctx.turtle.inventory(detailed=False)


async def drop_junk(ctx: SkillContext) -> int:
    """Drops items the profile calls junk (unless the swarm keeps them). Returns how many stacks were dropped."""
    if not ctx.policies.drop_junk:
        return 0
    dropped = 0
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if stack is None or stack.name in ctx.policies.keep_items:
            continue
        if ctx.category(stack.name, "item") == JUNK:
            await ctx.turtle.select(slot)
            r = await ctx.turtle.drop_down()
            if not r.ok:
                r = await ctx.turtle.drop_up()
            if r.ok:
                dropped += 1
    return dropped


async def refuel_from_inventory(ctx: SkillContext, target: int) -> int:
    """Burns fuel items from the inventory until `target`. Returns the fuel level."""
    fuel = await ctx.turtle.get_fuel_level()
    if not isinstance(fuel, int):
        return 1 << 30
    for slot, stack in enumerate(await inventory(ctx), start=1):
        if fuel >= target:
            break
        if stack is None or ctx.category(stack.name, "item") != FUEL:
            continue
        await ctx.turtle.select(slot)
        while fuel < target:
            r = await ctx.turtle.refuel(1)
            if not r.ok:
                break
            new = await ctx.turtle.get_fuel_level()
            if not isinstance(new, int) or new == fuel:
                break
            fuel = new
    return fuel


def home_distance(ctx: SkillContext) -> int:
    """Moves needed to get back to storage (or home) from here, roughly."""
    here = ctx.pos
    points = [c.vec for c in ctx.swarms.containers_for(ctx.swarm.id if ctx.swarm else None, "storage")]
    if ctx.swarm is not None and ctx.swarm.home is not None:
        points.append(ctx.swarm.home.vec)
    if not points:
        return 0
    return min(here.manhattan(p) for p in points)


async def ensure_capacity(ctx: SkillContext, *, extra_fuel: int = 0) -> None:
    """Drops junk and burns carried fuel when needed; stops the skill for maintenance when that isn't enough."""
    inv = await inventory(ctx)
    free = sum(1 for s in inv if s is None)
    if free <= ctx.policies.unload_free_slots:
        await drop_junk(ctx)
        free = sum(1 for s in await inventory(ctx) if s is None)
        if free <= ctx.policies.unload_free_slots:
            raise MaintenanceNeeded("inventory full", details={"kind": "unload"})
    need = home_distance(ctx) + FUEL_RESERVE + extra_fuel
    fuel = await ctx.turtle.get_fuel_level()
    if isinstance(fuel, int) and fuel < need:
        fuel = await refuel_from_inventory(ctx, max(need, ctx.policies.refuel_target))
        if fuel < need:
            raise MaintenanceNeeded(f"fuel {fuel} < {need}", details={"kind": "refuel"})


async def toward(ctx: SkillContext, target: Vec3) -> Direction:
    """Faces an adjacent cell and returns the direction to act in (`up`, `down` or `forward`)."""
    from taas.core import Heading

    d = target - ctx.pos
    if d.manhattan(Vec3(0, 0, 0)) != 1:
        raise ValueError(f"{target} is not next to {ctx.pos}")
    if d.y > 0:
        return "up"
    if d.y < 0:
        return "down"
    await ctx.turtle.face(Heading.from_delta(d))
    return "forward"


async def go_next_to(ctx: SkillContext, target: Vec3, *, dig: Any = None) -> bool:
    """Walks to any free cell next to `target` (without entering it). False if none is reachable."""
    if ctx.pos.manhattan(target) == 1:
        return True
    goals = list(target.neighbors())
    r = await ctx.path.go_to(goals, dig=dig, check=False)
    return r.ok


async def go_to_container(ctx: SkillContext, c: ContainerRef) -> Direction | None:
    """Walks next to a container and faces it. Returns the direction to drop or suck in, or None."""
    for stand, direction in c.access_points():
        r: WalkResult = await ctx.path.go_to(stand, check=False)
        if not r.ok:
            continue
        if direction == "forward":
            await ctx.turtle.face(c.facing_from(stand))
        return direction  # pyright: ignore[reportReturnType]
    return None
