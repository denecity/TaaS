"""Blueprint importers (ARCHITECTURE 14.1): Sponge schematics v2/v3 (`.schem`), vanilla structures (`.nbt`) and
Litematica files (`.litematic`, every region merged into one grid). All are gzipped NBT read with `nbtlib`."""

from __future__ import annotations

import gzip
import io
import math
from collections.abc import Iterable
from typing import Any

import nbtlib
import numpy as np

from taas.blueprints.models import AIR, AIR_NAMES, IGNORE, VOID_NAMES, Blueprint, Format, parse_state_string
from taas.core import ValidationFailed, Vec3
from taas.world import BlockState

MAX_CELLS = 16_000_000


class BlueprintImportError(ValidationFailed):
    default_code = "blueprint_invalid"


def _plain(tag: Any) -> Any:
    """nbtlib tags → plain Python values."""
    if isinstance(tag, dict):
        return {str(k): _plain(v) for k, v in tag.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if isinstance(tag, nbtlib.tag.String):
        return str(tag)
    if isinstance(tag, (nbtlib.tag.ByteArray, nbtlib.tag.IntArray, nbtlib.tag.LongArray)):
        return [int(v) for v in tag]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if isinstance(tag, list):
        return [_plain(v) for v in tag]  # pyright: ignore[reportUnknownVariableType]
    if isinstance(tag, (nbtlib.tag.Float, nbtlib.tag.Double)):
        return float(tag)
    if isinstance(tag, int):
        return int(tag)
    return tag


def read_nbt(data: bytes) -> dict[str, Any]:
    """Parses (gzipped or plain) NBT into plain values."""
    try:
        raw = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
        root = nbtlib.File.parse(io.BytesIO(raw))
    except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise BlueprintImportError(f"not a readable NBT file: {e}") from None
    out = _plain(root)
    if not isinstance(out, dict):
        raise BlueprintImportError("the NBT root is not a compound")
    return out  # pyright: ignore[reportUnknownVariableType]


class _Builder:
    """Collects blocks into a palette and an index grid."""

    def __init__(self, size: Vec3, fill: int = IGNORE) -> None:
        if size.x <= 0 or size.y <= 0 or size.z <= 0:
            raise BlueprintImportError(f"empty structure ({size.x}x{size.y}x{size.z})")
        if size.x * size.y * size.z > MAX_CELLS:
            raise BlueprintImportError(f"structure too large ({size.x}x{size.y}x{size.z})")
        self.blocks = np.full((size.y, size.z, size.x), fill, dtype=np.uint16)
        self.palette: list[BlockState] = [BlockState.of(None)]
        self._index: dict[BlockState, int] = {self.palette[0]: AIR}

    def index(self, name: str, props: dict[str, str] | None = None) -> int:
        if name in VOID_NAMES:
            return IGNORE
        b = BlockState.of(None if name in AIR_NAMES else name, props or {})
        i = self._index.get(b)
        if i is None:
            i = len(self.palette)
            if i >= IGNORE:
                raise BlueprintImportError("too many distinct block states")
            self.palette.append(b)
            self._index[b] = i
        return i

    def build(self, name: str, fmt: Format, **kw: Any) -> Blueprint:
        return Blueprint(name=name, blocks=self.blocks, palette=self.palette, format=fmt, **kw)


def _varints(data: Iterable[int]) -> list[int]:
    out: list[int] = []
    value = shift = 0
    for raw in data:
        b = raw & 0xFF
        value |= (b & 0x7F) << shift
        if b & 0x80:
            shift += 7
            continue
        out.append(value)
        value = shift = 0
    return out


def _props(raw: Any) -> dict[str, str]:
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def import_schem(data: bytes, name: str) -> Blueprint:
    """Sponge schematic v2 (`Palette`/`BlockData` at the root) or v3 (`Schematic.Blocks`)."""
    root = read_nbt(data)
    s = root.get("Schematic", root)
    w, h, ln = int(s.get("Width", 0)), int(s.get("Height", 0)), int(s.get("Length", 0))
    blocks_tag = s.get("Blocks") if isinstance(s.get("Blocks"), dict) else None
    if blocks_tag is not None:
        palette_raw, data_raw, be_raw = (
            blocks_tag.get("Palette", {}),
            blocks_tag.get("Data", []),
            blocks_tag.get("BlockEntities", []),
        )
    else:
        palette_raw, data_raw, be_raw = s.get("Palette", {}), s.get("BlockData", []), s.get("BlockEntities", [])
    if not isinstance(palette_raw, dict) or not palette_raw:
        raise BlueprintImportError("schematic has no block palette")
    b = _Builder(Vec3(w, h, ln))
    remap: dict[int, int] = {}
    for state, idx in palette_raw.items():  # pyright: ignore[reportUnknownVariableType]
        bname, props = parse_state_string(str(state))  # pyright: ignore[reportUnknownArgumentType]
        remap[int(idx)] = b.index(bname, props)  # pyright: ignore[reportUnknownArgumentType]
    values = _varints(data_raw)  # pyright: ignore[reportUnknownArgumentType]
    if len(values) < w * h * ln:
        raise BlueprintImportError(f"block data has {len(values)} entries for {w * h * ln} cells")
    arr = np.array([remap.get(v, IGNORE) for v in values[: w * h * ln]], dtype=np.uint16)
    b.blocks[:] = arr.reshape((h, ln, w))
    entities: list[dict[str, Any]] = []
    for e in be_raw if isinstance(be_raw, list) else []:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(e, dict) and "Pos" in e:
            px, py, pz = (int(v) for v in e["Pos"])  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            entities.append({"pos": [px, py, pz], "id": str(e.get("Id", "")), "data": e})  # pyright: ignore[reportUnknownMemberType]
    return b.build(name, "schem", block_entities=entities)


def import_structure(data: bytes, name: str) -> Blueprint:
    """A vanilla structure file (structure blocks, jigsaw pieces). Cells without an entry are don't-care."""
    root = read_nbt(data)
    size = root.get("size")
    if not isinstance(size, list) or len(size) != 3:  # pyright: ignore[reportUnknownArgumentType]
        raise BlueprintImportError("structure file has no size")
    palette_raw = root.get("palette")
    if palette_raw is None and root.get("palettes"):
        palette_raw = root["palettes"][0]  # variants (shipwrecks): the first one
    if not isinstance(palette_raw, list):
        raise BlueprintImportError("structure file has no palette")
    b = _Builder(Vec3(*(int(v) for v in size)))  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    remap = [b.index(str(p.get("Name", "")), _props(p.get("Properties"))) for p in palette_raw]  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType, reportUnknownVariableType]
    entities: list[dict[str, Any]] = []
    for e in root.get("blocks", []):
        x, y, z = (int(v) for v in e["pos"])
        b.blocks[y, z, x] = remap[int(e["state"])]
        if "nbt" in e:
            entities.append({"pos": [x, y, z], "id": str(e["nbt"].get("id", "")), "data": e["nbt"]})
    return b.build(name, "nbt", block_entities=entities)


def _unpack_litematic(longs: list[int], bits: int, count: int) -> list[int]:
    """Litematica's bit array: entries of `bits` bits, packed from the low end, spanning long boundaries."""
    mask = (1 << bits) - 1
    words = [v & 0xFFFFFFFFFFFFFFFF for v in longs]
    out: list[int] = []
    for i in range(count):
        start = i * bits
        w, off = divmod(start, 64)
        if w >= len(words):
            raise BlueprintImportError("litematic block states are truncated")
        v = words[w] >> off
        if off + bits > 64 and w + 1 < len(words):
            v |= words[w + 1] << (64 - off)
        out.append(v & mask)
    return out


def import_litematic(data: bytes, name: str) -> Blueprint:
    root = read_nbt(data)
    regions = root.get("Regions")
    if not isinstance(regions, dict) or not regions:
        raise BlueprintImportError("litematic has no regions")
    boxes: list[tuple[str, Vec3, Vec3, dict[str, Any]]] = []
    for rname, r in regions.items():  # pyright: ignore[reportUnknownVariableType]
        pos, size = r["Position"], r["Size"]  # pyright: ignore[reportUnknownVariableType]
        p = Vec3(int(pos["x"]), int(pos["y"]), int(pos["z"]))
        s = Vec3(int(size["x"]), int(size["y"]), int(size["z"]))
        lo = Vec3(
            p.x + (s.x + 1 if s.x < 0 else 0), p.y + (s.y + 1 if s.y < 0 else 0), p.z + (s.z + 1 if s.z < 0 else 0)
        )
        boxes.append((str(rname), lo, Vec3(abs(s.x), abs(s.y), abs(s.z)), r))  # pyright: ignore[reportUnknownArgumentType]
    lo = Vec3(min(b[1].x for b in boxes), min(b[1].y for b in boxes), min(b[1].z for b in boxes))
    hi = Vec3(
        max(b[1].x + b[2].x for b in boxes), max(b[1].y + b[2].y for b in boxes), max(b[1].z + b[2].z for b in boxes)
    )
    b = _Builder(hi - lo)
    entities: list[dict[str, Any]] = []
    for _rname, rlo, rsize, r in boxes:
        pal = [b.index(str(p.get("Name", "")), _props(p.get("Properties"))) for p in r.get("BlockStatePalette", [])]
        if not pal:
            continue
        bits = max(2, math.ceil(math.log2(len(pal))))
        n = rsize.x * rsize.y * rsize.z
        values = _unpack_litematic(list(r.get("BlockStates", [])), bits, n)
        arr = np.array([pal[v] if v < len(pal) else IGNORE for v in values], dtype=np.uint16).reshape(
            (rsize.y, rsize.z, rsize.x)
        )
        off = rlo - lo
        target = b.blocks[off.y : off.y + rsize.y, off.z : off.z + rsize.z, off.x : off.x + rsize.x]
        # air from one region must not erase another region's blocks
        np.copyto(target, arr, where=(arr != AIR) | (target == IGNORE))
        for e in r.get("TileEntities", []):
            x, y, z = int(e.get("x", 0)) + off.x, int(e.get("y", 0)) + off.y, int(e.get("z", 0)) + off.z
            entities.append({"pos": [x, y, z], "id": str(e.get("id", "")), "data": e})
    return b.build(name, "litematic", block_entities=entities, regions=[r[0] for r in boxes])


def import_blueprint(data: bytes, filename: str, name: str | None = None) -> Blueprint:
    """Picks the importer by file extension."""
    lower = filename.lower()
    title = name or filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if lower.endswith((".schem", ".schematic")):
        return import_schem(data, title)
    if lower.endswith(".nbt"):
        return import_structure(data, title)
    if lower.endswith(".litematic"):
        return import_litematic(data, title)
    raise BlueprintImportError(f"unsupported blueprint file {filename!r} (.schem, .nbt or .litematic)")
