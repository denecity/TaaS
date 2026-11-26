"""World model, observed registry, profiles and reservations (ARCHITECTURE 12, 13.3).

Sections go to clients in a compact form: the palette as `[name, state]` pairs and base64 arrays of 4096 cells
(`blocks`: uint16 little-endian palette indices, `sources`: uint8), indexed `(y * 16 + z) * 16 + x`.
"""

from __future__ import annotations

import base64
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import Field

from taas.api.deps import Svc
from taas.core import OVERWORLD, BlockPos, Box, TaasModel, ValidationFailed, Vec3
from taas.world import RegistryEntry, Section, Source

router = APIRouter(tags=["world"])

MAX_SECTIONS = 512


class SectionData(TaasModel):
    key: tuple[int, int, int]
    palette: list[tuple[str | None, dict[str, str]]]
    blocks: str
    """base64 uint16 LE, 4096 entries."""
    sources: str
    """base64 uint8, 4096 entries (0 unknown, 1 blueprint plan, 2 inferred, 3 geo scan, 4 placed, 5 inspect)."""
    known: int


class SectionsOut(TaasModel):
    dim: str
    sections: list[SectionData]
    truncated: bool = False


class CellOut(TaasModel):
    dim: str
    x: int
    y: int
    z: int
    block: str | None
    state: dict[str, str] = Field(default_factory=dict)
    source: str
    t: int
    category: str | None = None


def encode_section(s: Section) -> SectionData:
    return SectionData(
        key=s.key,
        palette=[(b.name, b.state_dict) for b in s.palette],
        blocks=base64.b64encode(s.blocks.astype("<u2").tobytes()).decode("ascii"),
        sources=base64.b64encode(s.sources.astype("u1").tobytes()).decode("ascii"),
        known=s.known_count(),
    )


def region_box(a: Vec3, b: Vec3) -> Box:
    box = Box.of(a, b)
    size = box.max - box.min + Vec3(1, 1, 1)
    if (size.x // 16 + 2) * (size.y // 16 + 2) * (size.z // 16 + 2) > MAX_SECTIONS * 4:
        raise ValidationFailed("region too large; request fewer sections at a time", details={"max": MAX_SECTIONS})
    return box


@router.get("/world/sections", response_model=SectionsOut)
async def sections(  # noqa: PLR0917
    svc: Svc, x1: int, y1: int, z1: int, x2: int, y2: int, z2: int, dim: str = OVERWORLD
) -> SectionsOut:
    """The stored sections in a box (sections nothing is known about are left out)."""
    box = region_box(Vec3(x1, y1, z1), Vec3(x2, y2, z2))
    found = [s for s in await svc.world.load_region(dim, box) if s.known_count() > 0]
    found.sort(key=lambda s: s.key)
    return SectionsOut(
        dim=dim, sections=[encode_section(s) for s in found[:MAX_SECTIONS]], truncated=len(found) > MAX_SECTIONS
    )


@router.get("/world/block", response_model=CellOut)
async def block(svc: Svc, x: int, y: int, z: int, dim: str = OVERWORLD) -> CellOut:
    c = await svc.world.get(BlockPos(dim, x, y, z))
    return CellOut(
        dim=dim,
        x=x,
        y=y,
        z=z,
        block=c.block.name,
        state=c.block.state_dict,
        source=Source(c.source).name.lower(),
        t=c.t,
        category=svc.world.category(c) if c.known else None,
    )


class Located(TaasModel):
    dim: str
    x: int
    y: int
    z: int


@router.get("/world/find", response_model=list[Located])
async def find_block(svc: Svc, block: str, dim: str | None = None, limit: int = 100) -> list[Located]:
    """Known cells holding a block (any state), in every stored section (or one dimension's)."""
    found = await svc.world.locate(block, dim=dim, limit=max(1, min(limit, 1000)))
    return [Located(dim=p.dim, x=p.x, y=p.y, z=p.z) for p in found]


@router.get("/world/dims", response_model=list[str])
async def dims(svc: Svc) -> list[str]:
    """Dimensions the world model has cells in (live simulated swarms use `taas:sim_<n>`)."""
    return svc.world.dims()


@router.get("/world/stats", response_model=dict[str, Any])
async def world_stats(svc: Svc) -> dict[str, Any]:
    return svc.world.stats()


# -- registry


class CategoryIn(TaasModel):
    category: str | None
    """None removes the operator override (the profile rules apply again)."""


class PlacementIn(TaasModel):
    item: str
    block: str | None


@router.get("/registry", response_model=list[RegistryEntry])
async def registry(
    svc: Svc, kind: Literal["block", "item"] | None = None, category: str | None = None
) -> list[RegistryEntry]:
    return svc.registry.all(kind, category)


class RegistryDiff(TaasModel):
    """What turtles saw in the running game against what the content snapshot declares."""

    snapshot_id: str | None
    declared: dict[str, int] = Field(default_factory=dict)
    """Blocks and items in the content snapshot."""
    observed: dict[str, int] = Field(default_factory=dict)
    unknown_to_content: dict[str, list[str]] = Field(default_factory=dict)
    """Observed names the snapshot doesn't have (a mod added or updated since the import)."""
    unknown_mods: list[str] = Field(default_factory=list)
    """Namespaces seen in the game that no mod in the snapshot provides."""
    unseen_mods: list[str] = Field(default_factory=list)
    """Mods in the snapshot that nothing observed comes from yet."""


@router.get("/registry/diff", response_model=RegistryDiff)
async def registry_diff(svc: Svc) -> RegistryDiff:
    blocks = [e.name for e in svc.registry.all("block", None)]
    items = [e.name for e in svc.registry.all("item", None)]
    out = RegistryDiff(snapshot_id=svc.content.active_id, observed={"block": len(blocks), "item": len(items)})
    mods = svc.content.mod_ids()
    if out.snapshot_id is None or mods is None:
        return out
    block_ids = {b.id for b in await svc.content.blocks()}
    item_ids = await svc.content.item_ids()
    out.declared = {"block": len(block_ids), "item": len(item_ids)}
    out.unknown_to_content = {
        "block": sorted(n for n in blocks if n not in block_ids),
        "item": sorted(n for n in items if n not in item_ids),
    }
    seen = {n.split(":", 1)[0] for n in blocks + items if ":" in n}
    out.unknown_mods = sorted(seen - mods)
    out.unseen_mods = sorted(mods - seen)
    return out


@router.patch("/registry/{kind}/{name:path}", response_model=RegistryEntry)
async def set_category(svc: Svc, kind: Literal["block", "item"], name: str, body: CategoryIn) -> RegistryEntry:
    svc.registry.require(kind, name)
    return svc.registry.set_category(kind, name, body.category)


@router.put("/registry/placements", response_model=RegistryEntry)
async def set_placement(svc: Svc, body: PlacementIn) -> RegistryEntry:
    """Which block an item places (or None to forget it)."""
    svc.registry.set_placement(body.item, body.block)
    return svc.registry.require("item", body.item)


# -- profiles


class ProfileInfo(TaasModel):
    name: str
    extends: str | None
    description: str
    rules: int
    active: bool
    path: str | None


class ActiveProfileIn(TaasModel):
    name: str


def _profiles(svc: Svc) -> list[ProfileInfo]:
    p = svc.profiles
    return [
        ProfileInfo(
            name=x.name,
            extends=x.extends,
            description=x.description,
            rules=len(x.rules),
            active=x.name == p.active_name,
            path=str(x.path) if x.path else None,
        )
        for x in sorted(p.profiles.values(), key=lambda x: x.name)
    ]


@router.get("/profiles", response_model=list[ProfileInfo])
async def profiles(svc: Svc) -> list[ProfileInfo]:
    return _profiles(svc)


@router.post("/profiles/active", response_model=list[ProfileInfo])
async def set_active_profile(svc: Svc, body: ActiveProfileIn) -> list[ProfileInfo]:
    svc.profiles.set_active(body.name)
    return _profiles(svc)


@router.post("/profiles/reload", response_model=list[ProfileInfo])
async def reload_profiles(svc: Svc) -> list[ProfileInfo]:
    await svc.clock.run_sync(svc.profiles.reload)
    return _profiles(svc)


# -- reservations


class ReservationOut(TaasModel):
    dim: str
    x: int
    y: int
    z: int
    turtle_id: int
    swarm_id: str | None
    kind: str
    until_ms: int


@router.get("/reservations", response_model=list[ReservationOut])
async def reservations(svc: Svc, turtle_id: int | None = None) -> list[ReservationOut]:
    out: list[ReservationOut] = []
    for r in svc.reservations.all():
        if turtle_id is not None and r.turtle_id != turtle_id:
            continue
        dim, x, y, z = r.cell
        out.append(
            ReservationOut(
                dim=dim, x=x, y=y, z=z, turtle_id=r.turtle_id, swarm_id=r.swarm_id, kind=r.kind, until_ms=r.until_ms
            )
        )
    return out
