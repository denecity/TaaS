"""Blueprints (ARCHITECTURE 14.1): a palette of block states and a grid of palette indices.

The grid is a `uint16` array indexed `[y, z, x]`. Index `AIR` (0) means "air here" (the build clears the cell);
`IGNORE` (0xFFFF) means "don't care" (structure voids, cells outside every region): the build leaves those cells
alone.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
from pydantic import Field

from taas.core import OVERWORLD, Box, Mirror, Rotation, TaasModel, Vec3
from taas.world import BlockState

AIR = 0
IGNORE = 0xFFFF
AIR_NAMES = frozenset({"minecraft:air", "minecraft:cave_air", "minecraft:void_air"})
VOID_NAMES = frozenset({"minecraft:structure_void"})

Format = Literal["schem", "nbt", "litematic", "generated"]
Placeability = Literal["ok", "ok_oriented", "approximate", "impossible"]


def parse_state_string(s: str) -> tuple[str, dict[str, str]]:
    """`minecraft:oak_stairs[facing=east,half=bottom]` → name and properties."""
    if "[" not in s:
        return s, {}
    name, rest = s.split("[", 1)
    props: dict[str, str] = {}
    for part in rest.rstrip("]").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            props[k.strip()] = v.strip()
    return name, props


def state_string(b: BlockState) -> str:
    if b.name is None:
        return "minecraft:air"
    if not b.state:
        return b.name
    return f"{b.name}[{','.join(f'{k}={v}' for k, v in b.state)}]"


@dataclass
class Blueprint:
    """An imported structure. `palette[0]` is always air."""

    name: str
    blocks: npt.NDArray[np.uint16]
    """Palette indices `[y, z, x]` (`IGNORE` for don't-care cells)."""
    palette: list[BlockState]
    format: Format = "generated"
    block_entities: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    """Block-entity data as imported (kept, not placed: BACKLOG-13); each has `pos` relative to the origin."""
    regions: list[str] = field(default_factory=list[str])
    id: str = ""

    @property
    def size(self) -> Vec3:
        sy, sz, sx = self.blocks.shape
        return Vec3(int(sx), int(sy), int(sz))

    def at(self, v: Vec3) -> BlockState | None:
        """The block at a relative cell, or None for don't-care."""
        i = int(self.blocks[v.y, v.z, v.x])
        return None if i == IGNORE else self.palette[i]

    def cells(self) -> list[tuple[Vec3, int]]:
        """Every cell that isn't don't-care, as (relative position, palette index), bottom layer first."""
        ys, zs, xs = np.nonzero(self.blocks != IGNORE)
        return [(Vec3(int(x), int(y), int(z)), int(self.blocks[y, z, x])) for y, z, x in zip(ys, zs, xs, strict=True)]

    def counts(self) -> dict[int, int]:
        idx, n = np.unique(self.blocks[self.blocks != IGNORE], return_counts=True)
        return {int(i): int(c) for i, c in zip(idx, n, strict=True)}

    # -- storage

    def meta(self) -> BlueprintMeta:
        counts = self.counts()
        return BlueprintMeta(
            id=self.id,
            name=self.name,
            format=self.format,
            size=self.size,
            palette=[state_string(b) for b in self.palette],
            counts={str(k): v for k, v in counts.items()},
            solid=sum(v for k, v in counts.items() if k != AIR),
            block_entities=self.block_entities,
            regions=self.regions,
        )

    def data(self) -> bytes:
        return zlib.compress(self.blocks.astype("<u2").tobytes(), 6)

    @staticmethod
    def load(meta: BlueprintMeta, data: bytes) -> Blueprint:
        arr = np.frombuffer(zlib.decompress(data), dtype="<u2").astype(np.uint16)
        s = meta.size
        palette = [
            BlockState.of(*parse_state_string(p)) if i else BlockState.of(None) for i, p in enumerate(meta.palette)
        ]
        return Blueprint(
            name=meta.name,
            blocks=arr.reshape((s.y, s.z, s.x)).copy(),
            palette=palette,
            format=meta.format,
            block_entities=list(meta.block_entities),
            regions=list(meta.regions),
            id=meta.id,
        )


class BlueprintMeta(TaasModel):
    id: str
    name: str
    format: Format
    size: Vec3
    palette: list[str]
    """Block state strings; index 0 is air."""
    counts: dict[str, int] = Field(default_factory=dict)
    """Palette index → cells."""
    solid: int = 0
    block_entities: list[dict[str, Any]] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    mapping: dict[str, str] = Field(default_factory=dict)
    """Operator renames for block names this pack doesn't know (source name → pack name)."""
    created_at: int = 0


class Placement(TaasModel):
    """Where a blueprint goes: its origin cell in the world, then mirror, then rotation around that origin."""

    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    mirror: Mirror = Mirror.NONE
    dim: str = OVERWORLD

    @property
    def anchor(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)

    def to_world(self, rel: Vec3) -> Vec3:
        return self.anchor + self.rotation.apply(self.mirror.apply(rel))

    def state(self, b: BlockState) -> BlockState:
        if b.name is None or not b.state:
            return b
        return BlockState.of(b.name, self.rotation.apply_state(self.mirror.apply_state(b.state_dict)))

    def box(self, size: Vec3) -> Box:
        a = self.to_world(Vec3(0, 0, 0))
        b = self.to_world(Vec3(size.x - 1, size.y - 1, size.z - 1))
        return Box.of(a, b)


class PaletteReport(TaasModel):
    index: int
    block: str
    """The block state string after mapping and transform."""
    item: str | None
    count: int
    placeability: Placeability
    reason: str = ""
    known: bool = True
    """False when the active content snapshot has no such block (map it, or it'll be skipped)."""


class BlueprintUpdated(TaasModel):
    blueprint_id: str
    meta: BlueprintMeta | None = None
    deleted: bool = False


BLUEPRINT_TOPICS: dict[str, type[TaasModel]] = {"blueprint.updated": BlueprintUpdated}


class Conflict(TaasModel):
    x: int
    y: int
    z: int
    found: str
    wanted: str
    protected: bool = False


class Preview(TaasModel):
    blueprint_id: str
    placement: Placement
    box: Box
    palette: list[PaletteReport]
    bom: dict[str, int]
    """Item → count for every placeable (non-impossible) cell."""
    conflicts: list[Conflict] = Field(default_factory=list)
    conflicts_total: int = 0
    unknown_cells: int = 0
    """Footprint cells the world model hasn't seen."""
    unknown_blocks: list[str] = Field(default_factory=list)
    est_time_s: float = 0.0
    est_fuel: int = 0


__all__ = [
    "AIR",
    "AIR_NAMES",
    "BLUEPRINT_TOPICS",
    "IGNORE",
    "VOID_NAMES",
    "Blueprint",
    "BlueprintMeta",
    "BlueprintUpdated",
    "Conflict",
    "Format",
    "PaletteReport",
    "Placeability",
    "Placement",
    "Preview",
    "parse_state_string",
    "state_string",
]
