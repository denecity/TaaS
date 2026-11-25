"""Voxel sections: 16x16x16 cells with a palette, per-cell source and time (ARCHITECTURE 12.1, 12.2).

The simulator uses the same format (with every cell `INSPECT`), so a world-model copy can seed a simulated world.
"""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from taas.core import Box, Vec3
from taas.world.observations import BlockObservation, Source

SECTION = 16
CELLS = SECTION**3
FORMAT_VERSION = 1
_MAGIC = b"TSEC"

SectionKey = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class BlockState:
    """A palette entry: block name (None = air) plus sorted state properties."""

    name: str | None
    state: tuple[tuple[str, str], ...] = ()

    @staticmethod
    def of(name: str | None, state: Mapping[str, str] | None = None) -> BlockState:
        if name is None:
            return AIR
        return BlockState(name, tuple(sorted((str(k), str(v)) for k, v in (state or {}).items())))

    @property
    def is_air(self) -> bool:
        return self.name is None

    @property
    def state_dict(self) -> dict[str, str]:
        return dict(self.state)

    def to_json(self) -> list[Any]:
        return [self.name, [list(p) for p in self.state]]

    @staticmethod
    def from_json(v: list[Any]) -> BlockState:
        return BlockState(v[0], tuple((str(a), str(b)) for a, b in v[1]))


AIR = BlockState(None)


@dataclass(frozen=True, slots=True)
class Cell:
    """What the world model knows about one cell."""

    block: BlockState
    source: Source
    t: int

    @property
    def known(self) -> bool:
        return self.source != Source.UNKNOWN

    @property
    def name(self) -> str | None:
        return self.block.name


UNKNOWN_CELL = Cell(AIR, Source.UNKNOWN, 0)


def section_key(v: Vec3) -> SectionKey:
    return (v.x >> 4, v.y >> 4, v.z >> 4)


def local_index(v: Vec3) -> int:
    return ((v.y & 15) * SECTION + (v.z & 15)) * SECTION + (v.x & 15)


def index_pos(key: SectionKey, i: int) -> Vec3:
    y, rest = divmod(i, SECTION * SECTION)
    z, x = divmod(rest, SECTION)
    return Vec3(key[0] * SECTION + x, key[1] * SECTION + y, key[2] * SECTION + z)


def section_box(key: SectionKey) -> Box:
    o = Vec3(key[0] * SECTION, key[1] * SECTION, key[2] * SECTION)
    return Box(o, o + Vec3(SECTION - 1, SECTION - 1, SECTION - 1))


def keys_in(box: Box) -> Iterator[SectionKey]:
    lo, hi = section_key(box.min), section_key(box.max)
    for sy in range(lo[1], hi[1] + 1):
        for sz in range(lo[2], hi[2] + 1):
            for sx in range(lo[0], hi[0] + 1):
                yield (sx, sy, sz)


def should_apply(old_source: Source, old_t: int, new_source: Source, new_t: int) -> bool:
    """The update rule (ARCHITECTURE 12.2): newer wins; for equal times the more trusted source wins.

    A plan (`blueprint_plan`) only ever fills cells nothing real has been observed in.
    """
    if old_source == Source.UNKNOWN:
        return True
    if new_source == Source.BLUEPRINT_PLAN:
        return old_source == Source.BLUEPRINT_PLAN
    if old_source == Source.BLUEPRINT_PLAN:
        return True
    return (new_t, int(new_source)) >= (old_t, int(old_source))


class Section:
    """One section. Arrays are indexed by `local_index`."""

    __slots__ = ("_lookup", "blocks", "dirty", "key", "palette", "sources", "times", "updated_at")

    def __init__(self, key: SectionKey) -> None:
        self.key = key
        self.palette: list[BlockState] = [AIR]
        self._lookup: dict[BlockState, int] = {AIR: 0}
        self.blocks: npt.NDArray[np.uint16] = np.zeros(CELLS, dtype=np.uint16)
        self.sources: npt.NDArray[np.uint8] = np.zeros(CELLS, dtype=np.uint8)
        self.times: npt.NDArray[np.int64] = np.zeros(CELLS, dtype=np.int64)
        self.updated_at = 0
        self.dirty = False

    def palette_index(self, b: BlockState) -> int:
        i = self._lookup.get(b)
        if i is None:
            if len(self.palette) >= 65535:
                self.compact()
            i = len(self.palette)
            self.palette.append(b)
            self._lookup[b] = i
        return i

    def cell(self, i: int) -> Cell:
        src = Source(int(self.sources[i]))
        if src == Source.UNKNOWN:
            return UNKNOWN_CELL
        return Cell(self.palette[int(self.blocks[i])], src, int(self.times[i]))

    def set(self, i: int, block: BlockState, source: Source, t: int) -> bool:
        """Sets a cell unconditionally. Returns whether anything visible (block or source) changed."""
        pi = self.palette_index(block)
        changed = int(self.blocks[i]) != pi or int(self.sources[i]) != int(source)
        self.blocks[i] = pi
        self.sources[i] = int(source)
        self.times[i] = t
        self.updated_at = max(self.updated_at, t)
        self.dirty = True
        return changed

    def apply(self, i: int, block: BlockState, source: Source, t: int) -> bool | None:
        """Applies an observation under the update rule. None = rejected, else whether it changed the cell."""
        if not should_apply(Source(int(self.sources[i])), int(self.times[i]), source, t):
            return None
        return self.set(i, block, source, t)

    def known_count(self) -> int:
        return int(np.count_nonzero(self.sources))

    def iter_known(self) -> Iterator[tuple[int, Cell]]:
        for i in np.flatnonzero(self.sources):
            yield int(i), self.cell(int(i))

    def compact(self) -> None:
        """Drops unused palette entries."""
        used = np.unique(self.blocks)
        if len(used) == len(self.palette):
            return
        keep = [0, *(int(u) for u in used if u != 0)]
        remap = np.zeros(len(self.palette), dtype=np.uint16)
        for new, old in enumerate(keep):
            remap[old] = new
        self.blocks = remap[self.blocks]
        self.palette = [self.palette[o] for o in keep]
        self._lookup = {b: i for i, b in enumerate(self.palette)}

    # -- serialisation

    def encode(self) -> bytes:
        self.compact()
        palette = json.dumps([b.to_json() for b in self.palette], separators=(",", ":")).encode()
        body = (
            struct.pack("<4sHqI", _MAGIC, FORMAT_VERSION, self.updated_at, len(palette))
            + palette
            + self.blocks.astype("<u2").tobytes()
            + self.sources.tobytes()
            + self.times.astype("<i8").tobytes()
        )
        return zlib.compress(body, 6)

    @staticmethod
    def decode(key: SectionKey, data: bytes) -> Section:
        raw = zlib.decompress(data)
        magic, version, updated_at, plen = struct.unpack_from("<4sHqI", raw)
        if magic != _MAGIC or version != FORMAT_VERSION:
            raise ValueError(f"section {key}: unsupported format {magic!r} v{version}")
        off = struct.calcsize("<4sHqI")
        palette = [BlockState.from_json(v) for v in json.loads(raw[off : off + plen])]
        off += plen
        s = Section(key)
        s.palette = palette
        s._lookup = {b: i for i, b in enumerate(palette)}
        s.blocks = np.frombuffer(raw, dtype="<u2", count=CELLS, offset=off).astype(np.uint16)
        off += CELLS * 2
        s.sources = np.frombuffer(raw, dtype=np.uint8, count=CELLS, offset=off).copy()
        off += CELLS
        s.times = np.frombuffer(raw, dtype="<i8", count=CELLS, offset=off).astype(np.int64)
        s.updated_at = int(updated_at)
        return s


def observation_state(obs: BlockObservation) -> BlockState:
    """The palette entry an observation stands for. A `placed` cell whose block isn't known yet is recorded under
    the item name that placed it (the registry learns `places_as` once it is inspected)."""
    name = obs.block if obs.block is not None else (obs.item if obs.source == "placed" else None)
    return BlockState.of(name, obs.state)
