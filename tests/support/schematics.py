"""Blueprint test fixtures: writers for Sponge schematics v2/v3, vanilla structures and Litematica files, and a
small house that exercises every placement rule kind."""

from __future__ import annotations

import gzip
import io
from collections.abc import Mapping

import nbtlib
from nbtlib.tag import ByteArray, Compound, Int, List, LongArray, Short, String

from taas.blueprints import parse_state_string
from taas.core import Vec3

Grid = Mapping[Vec3, str]
"""Relative cell → block state string (`minecraft:air` for air); missing cells are don't-care."""

VOID = "minecraft:structure_void"


def _gz(f: nbtlib.File) -> bytes:
    buf = io.BytesIO()
    f.write(buf)
    return gzip.compress(buf.getvalue())


def _varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _signed_bytes(data: bytes) -> ByteArray:
    return ByteArray([b - 256 if b > 127 else b for b in data])


def _dense(grid: Grid, size: Vec3, fill: str) -> tuple[list[str], list[int]]:
    palette: list[str] = []
    index: dict[str, int] = {}
    values: list[int] = []
    for y in range(size.y):
        for z in range(size.z):
            for x in range(size.x):
                s = grid.get(Vec3(x, y, z), fill)
                if s not in index:
                    index[s] = len(palette)
                    palette.append(s)
                values.append(index[s])
    return palette, values


def write_schem(grid: Grid, size: Vec3, *, version: int = 2) -> bytes:
    """A Sponge schematic (cells missing from `grid` are air: schematics have no don't-care cells)."""
    palette, values = _dense(grid, size, "minecraft:air")
    pal = Compound({s: Int(i) for i, s in enumerate(palette)})
    data = _signed_bytes(b"".join(_varint(v) for v in values))
    dims = {"Width": Short(size.x), "Height": Short(size.y), "Length": Short(size.z)}
    if version == 2:
        body = Compound(
            {"Version": Int(2), "DataVersion": Int(3700), **dims, "Palette": pal, "PaletteMax": Int(len(palette))}
        )
        body["BlockData"] = data
        body["BlockEntities"] = List[Compound]([])
        return _gz(nbtlib.File(body, root_name="Schematic"))
    blocks = Compound({"Palette": pal, "Data": data, "BlockEntities": List[Compound]([])})
    body = Compound({"Version": Int(3), "DataVersion": Int(3953), **dims, "Blocks": blocks})
    return _gz(nbtlib.File({"Schematic": body}))


def _state_compound(s: str) -> Compound:
    name, props = parse_state_string(s)
    c = Compound({"Name": String(name)})
    if props:
        c["Properties"] = Compound({k: String(v) for k, v in props.items()})
    return c


def write_structure(grid: Grid, size: Vec3) -> bytes:
    """A vanilla structure file; cells missing from `grid` get no entry (don't-care)."""
    palette: list[str] = []
    index: dict[str, int] = {}
    blocks: list[Compound] = []
    for v, s in sorted(grid.items(), key=lambda kv: (kv[0].y, kv[0].z, kv[0].x)):
        if s not in index:
            index[s] = len(palette)
            palette.append(s)
        entry = Compound({"pos": List[Int]([Int(v.x), Int(v.y), Int(v.z)]), "state": Int(index[s])})
        if s.startswith("minecraft:chest"):
            entry["nbt"] = Compound({"id": String("minecraft:chest"), "Items": List[Compound]([])})
        blocks.append(entry)
    root = Compound(
        {
            "DataVersion": Int(3700),
            "size": List[Int]([Int(size.x), Int(size.y), Int(size.z)]),
            "palette": List[Compound]([_state_compound(s) for s in palette]),
            "blocks": List[Compound](blocks),
            "entities": List[Compound]([]),
        }
    )
    return _gz(nbtlib.File(root))


def pack_litematic(values: list[int], bits: int) -> list[int]:
    """Litematica's packing: `bits` per entry from the low end, entries spanning long boundaries; signed longs."""
    total = len(values) * bits
    words = [0] * ((total + 63) // 64)
    for i, v in enumerate(values):
        start = i * bits
        w, off = divmod(start, 64)
        words[w] |= (v << off) & 0xFFFFFFFFFFFFFFFF
        if off + bits > 64:
            words[w + 1] |= v >> (64 - off)
    return [w - (1 << 64) if w >= 1 << 63 else w for w in words]


def _region(grid: Grid, lo: Vec3, size: Vec3, *, negative: bool = False) -> Compound:
    sub = {v - lo: s for v, s in grid.items() if _inside(v, lo, size)}
    palette, values = _dense(sub, size, "minecraft:air")
    if palette[0] != "minecraft:air":
        palette = ["minecraft:air", *palette]
        values = [v + 1 for v in values]
    bits = max(2, (len(palette) - 1).bit_length())
    if negative:  # a region whose Size is negative: Position is the far corner
        pos = lo + size - Vec3(1, 1, 1)
        sz = Vec3(-size.x, -size.y, -size.z)
    else:
        pos, sz = lo, size
    return Compound(
        {
            "Position": Compound({"x": Int(pos.x), "y": Int(pos.y), "z": Int(pos.z)}),
            "Size": Compound({"x": Int(sz.x), "y": Int(sz.y), "z": Int(sz.z)}),
            "BlockStatePalette": List[Compound]([_state_compound(s) for s in palette]),
            "BlockStates": LongArray(pack_litematic(values, bits)),
            "TileEntities": List[Compound]([]),
            "Entities": List[Compound]([]),
        }
    )


def _inside(v: Vec3, lo: Vec3, size: Vec3) -> bool:
    return lo.x <= v.x < lo.x + size.x and lo.y <= v.y < lo.y + size.y and lo.z <= v.z < lo.z + size.z


def write_litematic(grid: Grid, regions: Mapping[str, tuple[Vec3, Vec3]], *, negative: str | None = None) -> bytes:
    """A Litematica file with one region per (corner, size); `negative` names a region stored with a negative
    size."""
    regs = Compound({name: _region(grid, lo, size, negative=name == negative) for name, (lo, size) in regions.items()})
    root = Compound(
        {
            "Version": Int(6),
            "MinecraftDataVersion": Int(3700),
            "Metadata": Compound({"Name": String("test")}),
            "Regions": regs,
        }
    )
    return _gz(nbtlib.File(root))


# -- the test house

HOUSE_SIZE = Vec3(7, 5, 7)


def house() -> dict[Vec3, str]:
    """A 7x5x7 house: cobblestone floor, log corners, plank walls with glass windows, a log beam lying along x
    over the door, a door (impossible), a wall torch (approximate), a furnace facing south, and a roof of stairs
    and bottom slabs. Everything else inside is air."""
    g: dict[Vec3, str] = {}
    for x in range(7):
        for z in range(7):
            g[Vec3(x, 0, z)] = "minecraft:cobblestone"
            edge_x, edge_z = x in {0, 6}, z in {0, 6}
            for y in (1, 2, 3):
                if edge_x and edge_z:
                    g[Vec3(x, y, z)] = "minecraft:oak_log[axis=y]"
                elif edge_x or edge_z:
                    g[Vec3(x, y, z)] = "minecraft:glass" if y == 2 and (x == 3 or z == 3) else "minecraft:oak_planks"
                else:
                    g[Vec3(x, y, z)] = "minecraft:air"
            if z == 0:
                g[Vec3(x, 4, z)] = "minecraft:oak_stairs[facing=south,half=bottom,shape=straight,waterlogged=false]"
            elif z == 6:
                g[Vec3(x, 4, z)] = "minecraft:oak_stairs[facing=north,half=bottom,shape=straight,waterlogged=false]"
            else:
                g[Vec3(x, 4, z)] = "minecraft:oak_slab[type=bottom,waterlogged=false]"
    for x in range(1, 6):
        g[Vec3(x, 3, 0)] = "minecraft:oak_log[axis=x]"
    g[Vec3(3, 1, 0)] = "minecraft:oak_door[facing=north,half=lower,hinge=left,open=false,powered=false]"
    g[Vec3(3, 2, 0)] = "minecraft:oak_door[facing=north,half=upper,hinge=left,open=false,powered=false]"
    g[Vec3(1, 1, 5)] = "minecraft:wall_torch[facing=south]"
    g[Vec3(5, 1, 1)] = "minecraft:furnace[facing=south,lit=false]"
    return g


__all__ = [
    "HOUSE_SIZE",
    "VOID",
    "Grid",
    "house",
    "pack_litematic",
    "write_litematic",
    "write_schem",
    "write_structure",
]
