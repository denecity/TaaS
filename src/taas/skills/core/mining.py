"""Mining skills: `mine_region`, `tunnel`, `strip_mine`, `mine_vein`, `mine_resource` (ARCHITECTURE 8.4)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field, model_validator

from taas.coord import DigPolicy
from taas.core import Box, Heading, TaasModel, Vec3
from taas.skills.context import SkillContext
from taas.skills.core.common import clear, ensure_capacity, go_next_to, toward
from taas.skills.framework import skill
from taas.world import AIR, VALUABLE, Cell

ROW_RESERVE_WAIT_S = 5.0
VEIN_LIMIT = 256

SaveFn = Callable[[dict[str, Any]], Awaitable[None]]
CellHook = Callable[[Vec3], Awaitable[None]]


# -- box mining (shared by mine_region, tunnel and strip_mine)


def layer_groups(ymin: int, ymax: int) -> list[tuple[int, int, int]]:
    """Top-down groups of up to three layers: `(stand_y, top_y, bottom_y)`. The turtle walks the middle layer and
    digs up and down, so one pass clears three layers."""
    out: list[tuple[int, int, int]] = []
    top = ymax
    while top >= ymin:
        mid = max(top - 1, ymin)
        bottom = max(mid - 1, ymin)
        out.append((mid, top, bottom))
        top = bottom - 1
    return out


def serpentine(box: Box, y: int, *, reverse: bool = False) -> list[list[Vec3]]:
    """The rows of one layer in serpentine order. Rows run along the longer horizontal axis."""
    lo, hi = box.min, box.max
    along_x = (hi.x - lo.x) >= (hi.z - lo.z)
    outer = range(lo.z, hi.z + 1) if along_x else range(lo.x, hi.x + 1)
    inner = list(range(lo.x, hi.x + 1)) if along_x else list(range(lo.z, hi.z + 1))
    rows: list[list[Vec3]] = []
    for i, o in enumerate(outer):
        seq = inner if i % 2 == 0 else inner[::-1]
        rows.append([Vec3(a, y, o) if along_x else Vec3(o, y, a) for a in seq])
    if reverse:
        rows = [row[::-1] for row in rows[::-1]]
    return rows


@dataclass
class BoxStats:
    cells: int = 0
    dug: int = 0
    skipped: list[tuple[int, int, int]] = field(default_factory=list)

    def dump(self) -> dict[str, Any]:
        return {"cells": self.cells, "dug": self.dug, "skipped": [list(s) for s in self.skipped]}

    @staticmethod
    def load(d: dict[str, Any] | None) -> BoxStats:
        d = d or {}
        return BoxStats(
            cells=int(d.get("cells", 0)),
            dug=int(d.get("dug", 0)),
            skipped=[(int(s[0]), int(s[1]), int(s[2])) for s in d.get("skipped", [])],
        )


async def mine_box(
    ctx: SkillContext,
    box: Box,
    *,
    restored: dict[str, Any] | None,
    save: SaveFn,
    on_cell: CellHook | None = None,
    approach: DigPolicy | None = None,
    progress: tuple[float, float] = (0.0, 1.0),
) -> BoxStats:
    """Digs out every block of `box`, three layers per pass, in serpentine rows.

    Saves `{group, row, stats}` at every row start; a resumed run continues at that row. Drops junk, burns
    carried fuel and stops for maintenance (unload/refuel) between rows when needed."""
    groups = layer_groups(box.min.y, box.max.y)
    rows_per_group = len(serpentine(box, box.min.y))
    total_rows = max(1, len(groups) * rows_per_group)
    r = restored or {}
    g0, row0 = int(r.get("group", 0)), int(r.get("row", 0))
    stats = BoxStats.load(r.get("stats"))
    lo_p, hi_p = progress
    for gi in range(g0, len(groups)):
        stand_y, top, bottom = groups[gi]
        rows = serpentine(box, stand_y, reverse=gi % 2 == 1)
        for ri in range(row0 if gi == g0 else 0, len(rows)):
            row = rows[ri]
            await save({"group": gi, "row": ri, "stats": stats.dump()})
            await ensure_capacity(ctx, extra_fuel=2 * len(row) + abs(ctx.pos.y - stand_y))
            done = gi * rows_per_group + ri
            await ctx.progress(lo_p + (hi_p - lo_p) * done / total_rows, f"layer {top}..{bottom}, row {ri + 1}")
            cells = [Vec3(c.x, y, c.z) for c in row for y in range(bottom, top + 1)]
            if not await ctx.reserve(cells, kind="work_area", wait_s=ROW_RESERVE_WAIT_S):
                ctx.log.info("row %s..%s is reserved by another turtle; mining it anyway", row[0], row[-1])
            try:
                for c in row:
                    await _mine_column(ctx, box, c, top, bottom, stats, on_cell, approach)
            finally:
                ctx.release(cells)
    await save({"group": len(groups), "row": 0, "stats": stats.dump()})
    return stats


async def _mine_column(  # noqa: PLR0917
    ctx: SkillContext,
    box: Box,
    c: Vec3,
    top: int,
    bottom: int,
    stats: BoxStats,
    on_cell: CellHook | None,
    approach: DigPolicy | None,
) -> None:
    stats.cells += top - bottom + 1
    if ctx.pos != c:
        moved = False
        if ctx.pos.manhattan(c) == 1:
            dug_before = ctx.world.cell_at(c, ctx.turtle.dim)
            moved = await ctx.path.step_to(c, dig="always")
            if moved and dug_before.known and not dug_before.block.is_air:
                stats.dug += 1
        if not moved:
            inside = box.contains(ctx.pos)
            r = await ctx.path.go_to(c, dig="always" if inside else approach, check=False)
            moved = r.ok
            stats.dug += r.digs
        if not moved:
            stats.skipped.extend((c.x, y, c.z) for y in range(bottom, top + 1))
            return
    if top > c.y:
        res = await clear(ctx, "up")
        if res == "dug":
            stats.dug += 1
        elif res == "skipped":
            stats.skipped.append((c.x, c.y + 1, c.z))
    if bottom < c.y:
        res = await clear(ctx, "down")
        if res == "dug":
            stats.dug += 1
        elif res == "skipped":
            stats.skipped.append((c.x, c.y - 1, c.z))
    if on_cell is not None:
        await on_cell(c)


class BoxParams(TaasModel):
    x1: int
    y1: int
    z1: int
    x2: int
    y2: int
    z2: int

    @property
    def box(self) -> Box:
        return Box.of(Vec3(self.x1, self.y1, self.z1), Vec3(self.x2, self.y2, self.z2))


def _box_hint(p: BoxParams) -> tuple[int, int, int]:
    b = p.box
    return (b.min.x, b.max.y, b.min.z)


class MineRegionParams(BoxParams):
    max_volume: int = 65_536

    @model_validator(mode="after")
    def _size(self) -> MineRegionParams:
        if self.box.volume > self.max_volume:
            raise ValueError(f"region has {self.box.volume} blocks, more than max_volume {self.max_volume}")
        return self


@skill(
    name="mine_region",
    params=MineRegionParams,
    requires={"can_dig"},
    description="Dig out every block in an axis-aligned box, three layers per pass, top down.",
    min_fuel=200,
    free_slots=4,
    position_hint=_box_hint,
)
async def mine_region(ctx: SkillContext, p: MineRegionParams) -> dict[str, Any]:
    stats = await mine_box(ctx, p.box, restored=ctx.restored, save=ctx.checkpoint)
    return stats.dump()


# -- tunnels and strip mines


class TunnelParams(TaasModel):
    x: int
    y: int
    z: int
    heading: int = Field(ge=0, le=3)
    length: int = Field(ge=1, le=4096)
    width: int = Field(default=1, ge=1, le=16)
    height: int = Field(default=2, ge=1, le=16)
    check_walls: bool = False
    """Look at the side walls and follow ore veins found there."""


def tunnel_box(start: Vec3, heading: Heading, length: int, width: int, height: int) -> Box:
    """The tunnel's box: `length` along `heading` from `start`, `width` to the right, `height` up."""
    end = start + heading.delta.scale(length - 1) + heading.right().delta.scale(width - 1) + Vec3(0, height - 1, 0)
    return Box.of(start, end)


@skill(
    name="tunnel",
    params=TunnelParams,
    requires={"can_dig"},
    description="Dig a straight tunnel (width to the right of the heading, height upwards).",
    min_fuel=100,
    free_slots=2,
    position_hint=lambda p: (p.x, p.y, p.z),
)
async def tunnel(ctx: SkillContext, p: TunnelParams) -> dict[str, Any]:
    box = tunnel_box(Vec3(p.x, p.y, p.z), Heading(p.heading), p.length, p.width, p.height)
    veins = VeinQueue(ctx) if p.check_walls else None
    stats = await mine_box(
        ctx,
        box,
        restored=(ctx.restored or {}).get("box"),
        save=lambda s: ctx.checkpoint({"box": s}),
        on_cell=veins.look_around if veins else None,
    )
    out = stats.dump()
    if veins is not None:
        out["vein_blocks"] = await veins.mine_all()
    return out


class StripMineParams(TaasModel):
    x: int
    y: int
    z: int
    heading: int = Field(ge=0, le=3)
    length: int = Field(default=32, ge=1, le=1024)
    branch_spacing: int = Field(default=3, ge=2, le=64)
    branch_length: int = Field(default=16, ge=1, le=256)
    height: int = Field(default=2, ge=1, le=4)
    check_walls: bool = True


def strip_boxes(p: StripMineParams) -> list[Box]:
    """The main tunnel, then branches to both sides every `branch_spacing` blocks."""
    h = Heading(p.heading)
    start = Vec3(p.x, p.y, p.z)
    boxes = [tunnel_box(start, h, p.length, 1, p.height)]
    for i in range(p.branch_spacing, p.length, p.branch_spacing):
        at = start + h.delta.scale(i)
        for side in (h.left(), h.right()):
            boxes.append(tunnel_box(at + side.delta, side, p.branch_length, 1, p.height))
    return boxes


@skill(
    name="strip_mine",
    params=StripMineParams,
    requires={"can_dig"},
    description="A main tunnel with side branches every few blocks; follows ore veins seen in the walls.",
    min_fuel=300,
    free_slots=4,
    position_hint=lambda p: (p.x, p.y, p.z),
)
async def strip_mine(ctx: SkillContext, p: StripMineParams) -> dict[str, Any]:
    boxes = strip_boxes(p)
    restored = ctx.restored or {}
    start = int(restored.get("part", 0))
    total = BoxStats.load(restored.get("total"))
    vein_blocks = int(restored.get("vein_blocks", 0))
    for i in range(start, len(boxes)):
        veins = VeinQueue(ctx) if p.check_walls else None

        async def save(s: dict[str, Any], i: int = i, veins_so_far: int = vein_blocks) -> None:
            await ctx.checkpoint({"part": i, "box": s, "total": total.dump(), "vein_blocks": veins_so_far})

        stats = await mine_box(
            ctx,
            boxes[i],
            restored=restored.get("box") if i == start else None,
            save=save,
            on_cell=veins.look_around if veins else None,
            progress=(i / len(boxes), (i + 1) / len(boxes)),
        )
        total.cells += stats.cells
        total.dug += stats.dug
        total.skipped.extend(stats.skipped)
        if veins is not None:
            vein_blocks += await veins.mine_all()
        await ctx.checkpoint({"part": i + 1, "box": None, "total": total.dump(), "vein_blocks": vein_blocks})
    return {**total.dump(), "vein_blocks": vein_blocks}


# -- veins


class VeinQueue:
    """Collects valuable blocks seen next to a tunnel and mines their veins afterwards."""

    def __init__(self, ctx: SkillContext) -> None:
        self.ctx = ctx
        self.found: list[Vec3] = []

    async def look_around(self, c: Vec3) -> None:
        """Inspects the four side walls of `c` (cells the world model doesn't know yet) and remembers valuables."""
        ctx = self.ctx
        for h in (Heading(ctx.pose.heading).left(), Heading(ctx.pose.heading).right()):
            n = c + h.delta
            cell = ctx.world.cell_at(n, ctx.turtle.dim)
            if not cell.known:
                await ctx.turtle.face(h)
                await ctx.turtle.inspect()
                cell = ctx.world.cell_at(n, ctx.turtle.dim)
            if _valuable(ctx, cell):
                self.found.append(n)

    async def mine_all(self) -> int:
        mined = 0
        while self.found:
            start = self.found.pop()
            if _valuable(self.ctx, self.ctx.world.cell_at(start, self.ctx.turtle.dim)):
                mined += await mine_connected(self.ctx, start, None, VEIN_LIMIT)
        return mined


def _valuable(ctx: SkillContext, cell: Cell) -> bool:
    return cell.known and not cell.block.is_air and ctx.category(cell.block.name) == VALUABLE


def _matches(ctx: SkillContext, name: str | None, names: frozenset[str] | None) -> bool:
    if name is None:
        return False
    if names is not None:
        return name in names
    return ctx.category(name) == VALUABLE


async def _look(ctx: SkillContext, target: Vec3) -> str | None:
    """The block name in an adjacent cell, from the world model if it was seen recently, else by inspecting."""
    cell = ctx.world.cell_at(target, ctx.turtle.dim)
    if cell.known:
        return None if cell.block.is_air else cell.block.name
    direction = await toward(ctx, target)
    insp = await (
        ctx.turtle.inspect_up()
        if direction == "up"
        else ctx.turtle.inspect_down()
        if direction == "down"
        else ctx.turtle.inspect()
    )
    return insp.block.name if insp.ok and insp.block is not None else None


async def mine_connected(ctx: SkillContext, start: Vec3, names: frozenset[str] | None, limit: int) -> int:
    """Mines the blocks connected to `start` (6-neighbourhood) that match `names` (or, with None, any valuable
    block). Returns how many blocks it dug."""
    frontier = [start]
    seen: set[Vec3] = set()
    mined = 0
    while frontier and mined < limit:
        here = ctx.pos
        frontier.sort(key=lambda v: -v.manhattan(here))
        target = frontier.pop()
        if target in seen:
            continue
        seen.add(target)
        if not await go_next_to(ctx, target):
            continue
        name = await _look(ctx, target)
        if not _matches(ctx, name, names):
            continue
        direction = await toward(ctx, target)
        if await clear(ctx, direction) != "dug":
            continue
        mined += 1
        if not await ctx.path.step_to(target, dig="never"):
            continue
        for n in target.neighbors():
            if n in seen or n in frontier:
                continue
            nn = await _look(ctx, n)
            if _matches(ctx, nn, names):
                frontier.append(n)
        await ensure_capacity(ctx)
    return mined


class MineVeinParams(TaasModel):
    x: int
    y: int
    z: int
    blocks: list[str] | None = None
    """Block names that belong to the vein; default: the block at the start position (or any valuable block)."""
    max_blocks: int = Field(default=64, ge=1, le=VEIN_LIMIT)


@skill(
    name="mine_vein",
    params=MineVeinParams,
    requires={"can_dig"},
    description="Mine an ore vein: every connected block of the same kind, starting at a position.",
    min_fuel=100,
    free_slots=2,
    position_hint=lambda p: (p.x, p.y, p.z),
)
async def mine_vein(ctx: SkillContext, p: MineVeinParams) -> dict[str, Any]:
    start = Vec3(p.x, p.y, p.z)
    names: frozenset[str] | None = frozenset(p.blocks) if p.blocks else None
    if names is None:
        name = ctx.world.cell_at(start, ctx.turtle.dim).name
        if name is not None and name != AIR.name:
            names = frozenset({name})
    mined = await mine_connected(ctx, start, names, p.max_blocks)
    return {"mined": mined}


class MineResourceParams(TaasModel):
    block: str
    """Block to mine, e.g. `minecraft:iron_ore`."""
    count: int = Field(ge=1, le=4096)
    radius: int = Field(default=48, ge=1, le=256)
    also: list[str] = Field(default_factory=list)
    """Other block names that count (e.g. the deepslate variant)."""


def _cube(center: Vec3, r: int) -> Box:
    return Box.of(center - Vec3(r, r, r), center + Vec3(r, r, r))


@skill(
    name="mine_resource",
    params=MineResourceParams,
    requires={"can_dig"},
    description="Mine a number of blocks of one kind, using known (scanned or seen) positions near the turtle.",
    min_fuel=200,
    free_slots=4,
)
async def mine_resource(ctx: SkillContext, p: MineResourceParams) -> dict[str, Any]:
    names = frozenset({p.block, *p.also})
    mined = int((ctx.restored or {}).get("mined", 0))
    origin = ctx.pos
    tried: set[Vec3] = set()
    scanned = False
    while mined < p.count:
        known = [
            v
            for v in await ctx.world.find(
                ctx.turtle.dim, _cube(origin, p.radius), lambda c: c.known and c.name in names
            )
            if v not in tried
        ]
        if not known:
            if not scanned and "geo_scan" in ctx.record.capabilities:
                scanned = True
                await ctx.run("scan_area", {"x": origin.x, "y": origin.y, "z": origin.z, "radius": min(p.radius, 16)})
                continue
            ctx.need_help(
                f"no known {p.block} within {p.radius} blocks: scan or explore first",
                block=p.block,
                mined=mined,
            )
        here = ctx.pos
        target = min(known, key=lambda v: v.manhattan(here))
        tried.add(target)
        mined += await mine_connected(ctx, target, names, p.count - mined)
        await ctx.checkpoint({"mined": mined})
        await ctx.progress(mined / p.count)
    return {"mined": mined}
