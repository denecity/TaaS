"""Movement and pose skills: `move_to`, `park`, `calibrate_pose`."""

from __future__ import annotations

from typing import Any

from taas.coord import DigPolicy
from taas.core import TaasModel, Vec3
from taas.skills.context import SkillContext
from taas.skills.framework import skill


class MoveToParams(TaasModel):
    x: int
    y: int
    z: int
    heading: int | None = None
    dig_policy: DigPolicy | None = None


@skill(
    name="move_to",
    params=MoveToParams,
    description="Walk to a position (reserving the way, re-planning around obstacles), optionally facing a heading.",
    position_hint=lambda p: (p.x, p.y, p.z),
)
async def move_to(ctx: SkillContext, p: MoveToParams) -> dict[str, Any]:
    r = await ctx.path.go_to(Vec3(p.x, p.y, p.z), dig=p.dig_policy)
    if p.heading is not None:
        await ctx.turtle.face(p.heading)
    return {"moves": r.moves, "digs": r.digs, "replans": r.replans}


class ParkParams(TaasModel):
    pass


@skill(name="park", params=ParkParams, description="Go to the swarm's home and face its heading.")
async def park(ctx: SkillContext, p: ParkParams) -> dict[str, Any]:
    home = ctx.swarm.home if ctx.swarm is not None else None
    if home is None:
        return {"parked": False, "reason": "the swarm has no home"}
    await ctx.path.go_to(home.vec)
    await ctx.turtle.face(home.heading)
    return {"parked": True}


class CalibrateParams(TaasModel):
    pass


@skill(
    name="calibrate_pose",
    params=CalibrateParams,
    description="Re-fix position and heading with GPS (needs a wireless modem and GPS hosts in range).",
    requires={"gps"},
)
async def calibrate_pose(ctx: SkillContext, p: CalibrateParams) -> dict[str, Any]:
    pose = await ctx.turtle.gps_fix()
    if pose is None:
        ctx.need_help("no GPS fix: check the modem and the GPS hosts, or set the pose by hand")
    return {"x": pose.x, "y": pose.y, "z": pose.z, "heading": pose.heading}
