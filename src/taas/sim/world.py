"""The simulated world: the world model's section format, filled by a generator (ARCHITECTURE 15.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import numpy as np
import numpy.typing as npt

from taas.core import OVERWORLD, Vec3
from taas.sim import blocks
from taas.world import AIR, CELLS, SECTION, BlockState, Section, SectionKey, Source, local_index, section_key

if TYPE_CHECKING:
    from taas.sim.turtle import SimTurtle

MIN_Y = -64
MAX_Y = 319


@dataclass
class Stack:
    name: str
    count: int

    def copy(self) -> Stack:
        return Stack(self.name, self.count)


Slots = list[Stack | None]


class Crafter(Protocol):
    """Turtle crafting (`turtle.craft`): turns the 3x3 grid (slots 1-3, 5-7, 9-11) into a result."""

    def craft(self, grid: list[Stack | None], limit: int) -> tuple[Stack, list[Stack | None]] | str:
        """Returns (result, grid after crafting) or a CC failure reason."""
        ...


class SimMachine(Protocol):
    def slots(self, now_ms: int) -> Slots:
        """All slots (the inventory peripheral's `list`)."""
        ...

    def insert(self, face: str, stack: Stack, now_ms: int) -> int:
        """Puts items in through a face; returns how many went in."""
        ...

    def extract(self, face: str, limit: int, now_ms: int) -> Stack | None:
        """Takes items out through a face."""
        ...


class NoRecipes:
    """The crafter until content recipes are plugged in (processes, P9)."""

    def craft(self, grid: list[Stack | None], limit: int) -> tuple[Stack, list[Stack | None]] | str:
        return "No matching recipes"


# ------------------------------------------------------------------ generators


class Generator(Protocol):
    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        """Blocks for one section as (name, mask over the 4096 cells). Later entries win."""
        ...


def _coords(key: SectionKey) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64], npt.NDArray[np.int64]]:
    i = np.arange(CELLS, dtype=np.int64)
    y, rest = np.divmod(i, SECTION * SECTION)
    z, x = np.divmod(rest, SECTION)
    return x + key[0] * SECTION, y + key[1] * SECTION, z + key[2] * SECTION


def _hash(seed: int, *parts: npt.NDArray[np.int64]) -> npt.NDArray[np.float64]:
    """Deterministic per-cell noise in [0, 1)."""
    h = np.full(parts[0].shape, (seed * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF, dtype=np.uint64)
    with np.errstate(over="ignore"):
        for p in parts:
            h ^= p.astype(np.uint64) + np.uint64(0x9E3779B97F4A7C15) + (h << np.uint64(6)) + (h >> np.uint64(2))
            h ^= h >> np.uint64(30)
            h *= np.uint64(0xBF58476D1CE4E5B9)
            h ^= h >> np.uint64(27)
            h *= np.uint64(0x94D049BB133111EB)
            h ^= h >> np.uint64(31)
    return (h >> np.uint64(11)).astype(np.float64) / float(1 << 53)


@dataclass
class Flat:
    """Bedrock, stone (deepslate below 0), three dirt, grass at `ground - 1`, air from `ground`."""

    ground: int = 64
    min_y: int = MIN_Y

    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        _, y, _ = _coords(key)
        g = self.ground
        return [
            ("minecraft:deepslate", y < 0),
            ("minecraft:stone", (y >= 0) & (y < g - 4)),
            ("minecraft:dirt", (y >= g - 4) & (y < g - 1)),
            ("minecraft:grass_block", y == g - 1),
            ("minecraft:bedrock", y == self.min_y),
            (None, (y >= g) | (y < self.min_y)),
        ]


ORES: tuple[tuple[str, int, int, float], ...] = (
    # name (without deepslate_), min y, max y, chance per 2x2x2 cluster
    ("coal_ore", 0, 120, 0.012),
    ("iron_ore", -64, 56, 0.009),
    ("copper_ore", 0, 96, 0.006),
    ("gold_ore", -64, 32, 0.003),
    ("redstone_ore", -64, 16, 0.005),
    ("lapis_ore", -64, 32, 0.0025),
    ("diamond_ore", -64, 16, 0.0015),
)


@dataclass
class LayeredOres(Flat):
    """`Flat` plus ore clusters by height band and gravel pockets."""

    seed: int = 1

    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        out = super().fill(key)
        x, y, z = _coords(key)
        rock = (y > self.min_y) & (y < self.ground - 4)
        cluster = _hash(self.seed, x >> 1, y >> 1, z >> 1)
        cell = _hash(self.seed + 7, x, y, z)
        acc = 0.0
        ores: list[tuple[str | None, npt.NDArray[np.bool_]]] = []
        for name, lo, hi, chance in ORES:
            band = rock & (y >= lo) & (y <= hi) & (cluster >= acc) & (cluster < acc + chance) & (cell < 0.7)
            acc += chance
            ores.append((f"minecraft:{name}", band & (y >= 0)))
            ores.append((f"minecraft:deepslate_{name}", band & (y < 0)))
        gravel = rock & (_hash(self.seed + 3, x >> 2, y >> 2, z >> 2) < 0.004)
        return [*out, ("minecraft:gravel", gravel), *ores]


@dataclass
class Caves(LayeredOres):
    """`LayeredOres` with air pockets (and lava at the bottom)."""

    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        out = super().fill(key)
        x, y, z = _coords(key)
        inside = (y > self.min_y + 4) & (y < self.ground - 10)
        coarse = _hash(self.seed + 11, x >> 2, y >> 2, z >> 2)
        fine = _hash(self.seed + 13, x >> 1, y >> 1, z >> 1)
        cave = inside & (coarse < 0.06) & (fine < 0.8)
        return [*out, (None, cave), ("minecraft:lava", cave & (y < self.min_y + 8))]


@dataclass
class Empty:
    """All air (tests that place their own blocks)."""

    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        return []


@dataclass
class FromSections:
    """A copy of the world model: known cells as observed, unknown cells from `fallback`."""

    sections: Mapping[SectionKey, Section]
    fallback: Generator = field(default_factory=Flat)

    def fill(self, key: SectionKey) -> list[tuple[str | None, npt.NDArray[np.bool_]]]:
        out = self.fallback.fill(key)
        s = self.sections.get(key)
        if s is None:
            return out
        known = s.sources != 0
        for i, b in enumerate(s.palette):
            mask = known & (s.blocks == i)
            if mask.any():
                out.append((b.name, mask))
        return out


GENERATORS: dict[str, Callable[[int], Generator]] = {
    "flat": lambda seed: Flat(),
    "layered_ores": lambda seed: LayeredOres(seed=seed),
    "caves": lambda seed: Caves(seed=seed),
    "empty": lambda seed: Empty(),
}


# ------------------------------------------------------------------ the world


class SimWorld:
    """Blocks, containers, items on the ground and turtle positions. Cells are generated on first access."""

    def __init__(
        self,
        generator: Generator | None = None,
        *,
        dim: str = OVERWORLD,
        min_y: int = MIN_Y,
        max_y: int = MAX_Y,
        gps: bool = True,
        crafter: Crafter | None = None,
        machine_types: Mapping[str, Callable[[], SimMachine]] | None = None,
    ) -> None:
        self.generator: Generator = generator or Flat()
        self.dim = dim
        self.min_y = min_y
        self.max_y = max_y
        self.gps = gps
        self.crafter: Crafter = crafter or NoRecipes()
        self.sections: dict[SectionKey, Section] = {}
        self.containers: dict[Vec3, Slots] = {}
        self.machine_types: dict[str, Callable[[], SimMachine]] = dict(machine_types or {})
        """Block name → factory of its block entity (furnaces, ...)."""
        self.machines: dict[Vec3, SimMachine] = {}
        self.ground_items: dict[Vec3, list[Stack]] = {}
        self.turtles: dict[int, SimTurtle] = {}
        self.changes = 0

    # -- cells

    def section(self, key: SectionKey) -> Section:
        s = self.sections.get(key)
        if s is None:
            s = Section(key)
            for name, mask in self.generator.fill(key):
                idx = s.palette_index(BlockState.of(name))
                s.blocks[mask] = idx
            s.sources[:] = int(Source.INSPECT)
            s.dirty = False
            self.sections[key] = s
        return s

    def get(self, v: Vec3) -> BlockState:
        if v.y < self.min_y or v.y > self.max_y:
            return AIR
        s = self.section(section_key(v))
        return s.palette[int(s.blocks[local_index(v)])]

    def name(self, v: Vec3) -> str | None:
        return self.get(v).name

    def set(self, v: Vec3, name: str | None, state: Mapping[str, str] | None = None) -> None:
        s = self.section(section_key(v))
        i = local_index(v)
        s.blocks[i] = s.palette_index(BlockState.of(name, state))
        s.sources[i] = int(Source.INSPECT)
        self.changes += 1
        if name in blocks.CONTAINERS and v not in self.containers:
            self.containers[v] = [None] * blocks.CONTAINERS[name]
        elif name not in blocks.CONTAINERS:
            self.containers.pop(v, None)
        if name in self.machine_types:
            if v not in self.machines:
                self.machines[v] = self.machine_types[name]()
        else:
            self.machines.pop(v, None)

    def fill(self, a: Vec3, b: Vec3, name: str | None) -> None:
        lo = Vec3(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z))
        hi = Vec3(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z))
        for y in range(lo.y, hi.y + 1):
            for z in range(lo.z, hi.z + 1):
                for x in range(lo.x, hi.x + 1):
                    self.set(Vec3(x, y, z), name)

    def occupant(self, v: Vec3) -> SimTurtle | None:
        for t in self.turtles.values():
            if t.pos == v:
                return t
        return None

    def blocked(self, v: Vec3) -> bool:
        return blocks.is_solid(self.name(v)) or self.occupant(v) is not None

    def count(self, name: str | None, a: Vec3, b: Vec3) -> int:
        n = 0
        for y in range(min(a.y, b.y), max(a.y, b.y) + 1):
            for z in range(min(a.z, b.z), max(a.z, b.z) + 1):
                for x in range(min(a.x, b.x), max(a.x, b.x) + 1):
                    if self.name(Vec3(x, y, z)) == name:
                        n += 1
        return n

    # -- physics

    def settle(self, v: Vec3) -> None:
        """`v` just became free: falling blocks above it drop down as far as they can."""
        if blocks.is_solid(self.name(v)) or self.occupant(v) is not None:
            return
        above = v + Vec3(0, 1, 0)
        while blocks.is_falling(self.name(above)):
            falling = self.get(above)
            target = above
            while target.y > self.min_y:
                below = target - Vec3(0, 1, 0)
                if blocks.is_solid(self.name(below)) or self.occupant(below) is not None:
                    break
                target = below
            self.set(above, None)
            self.set(target, falling.name, falling.state_dict)
            above = above + Vec3(0, 1, 0)

    def spill(self, v: Vec3, stack: Stack) -> None:
        if stack.count > 0:
            self.ground_items.setdefault(v, []).append(stack)

    def take_ground(self, v: Vec3, limit: int) -> Stack | None:
        items = self.ground_items.get(v)
        if not items:
            return None
        first = items[0]
        n = min(limit, first.count)
        first.count -= n
        if first.count == 0:
            items.pop(0)
        if not items:
            del self.ground_items[v]
        return Stack(first.name, n)

    # -- inventories

    def container(self, v: Vec3) -> Slots | None:
        return self.containers.get(v)

    def machine(self, v: Vec3) -> SimMachine | None:
        return self.machines.get(v)
