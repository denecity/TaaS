"""Scanning: `scan_area` with a geo scanner (ARCHITECTURE 8.4, 12.2)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from taas.core import TaasModel, TurtleCommandFailed, Vec3
from taas.skills.context import SkillContext
from taas.skills.framework import skill

COOLDOWN_RETRIES = 10
COOLDOWN_WAIT_S = 1.0


class ScanAreaParams(TaasModel):
    x: int
    y: int
    z: int
    radius: int = Field(default=8, ge=1, le=16)
    """Scanner radius per scan."""
    extent: int = Field(default=0, ge=0, le=256)
    """Half-size of the square area to cover around (x, z); 0 scans once at (x, y, z)."""


def scan_points(p: ScanAreaParams) -> list[Vec3]:
    """Scan positions on a grid spaced so neighbouring scan cubes touch, in serpentine order."""
    if p.extent == 0:
        return [Vec3(p.x, p.y, p.z)]
    step = 2 * p.radius + 1
    offsets = list(range(-p.extent + p.radius, p.extent - p.radius + 1, step)) or [0]
    if offsets[-1] < p.extent - p.radius:
        offsets.append(p.extent - p.radius)
    out: list[Vec3] = []
    for i, dz in enumerate(offsets):
        xs = offsets if i % 2 == 0 else offsets[::-1]
        out.extend(Vec3(p.x + dx, p.y, p.z + dz) for dx in xs)
    return out


@skill(
    name="scan_area",
    params=ScanAreaParams,
    requires={"geo_scan"},
    description="Scan the blocks around a position (or a square area) with a geo scanner and record them.",
    min_fuel=50,
    position_hint=lambda p: (p.x, p.y, p.z),
)
async def scan_area(ctx: SkillContext, p: ScanAreaParams) -> dict[str, Any]:
    scanner = await ctx.turtle.find("geo_scanner")
    if scanner is None or not hasattr(scanner, "scan"):
        ctx.need_help("no geo scanner attached or equipped")
    points = scan_points(p)
    start = int((ctx.restored or {}).get("point", 0))
    blocks = int((ctx.restored or {}).get("blocks", 0))
    for i in range(start, len(points)):
        await ctx.checkpoint({"point": i, "blocks": blocks})
        await ctx.progress(i / len(points))
        if ctx.pos != points[i]:
            await ctx.path.go_to(points[i])
        for attempt in range(COOLDOWN_RETRIES):
            try:
                found = await scanner.scan(p.radius)
                blocks += len(found)
                break
            except TurtleCommandFailed as e:
                reason = str(e.details.get("reason", ""))
                if "cooldown" not in reason or attempt == COOLDOWN_RETRIES - 1:
                    if "fuel" in reason:
                        ctx.yield_for_maintenance(reason)
                    raise
                await ctx.clock.sleep(COOLDOWN_WAIT_S)
    await ctx.checkpoint({"point": len(points), "blocks": blocks})
    return {"scans": len(points), "blocks": blocks}
