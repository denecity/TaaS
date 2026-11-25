"""Geometry in Minecraft's convention: -z is north, +x is east, +y is up (IMPLEMENTATION_PLAN 3.5)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import Enum, IntEnum

OVERWORLD = "minecraft:overworld"


@dataclass(frozen=True, slots=True, order=True)
class Vec3:
    """An integer block position or offset. Hashable, ordered, with vector arithmetic."""

    x: int
    y: int
    z: int

    def __add__(self, o: Vec3) -> Vec3:
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o: Vec3) -> Vec3:
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __neg__(self) -> Vec3:
        return Vec3(-self.x, -self.y, -self.z)

    def scale(self, k: int) -> Vec3:
        return Vec3(self.x * k, self.y * k, self.z * k)

    def manhattan(self, o: Vec3) -> int:
        return abs(self.x - o.x) + abs(self.y - o.y) + abs(self.z - o.z)

    def chebyshev(self, o: Vec3) -> int:
        return max(abs(self.x - o.x), abs(self.y - o.y), abs(self.z - o.z))

    def neighbors(self) -> Iterator[Vec3]:
        for f in Face:
            yield self + f.delta

    def t(self) -> tuple[int, int, int]:
        return (self.x, self.y, self.z)

    @staticmethod
    def of(t: tuple[int, int, int] | list[int]) -> Vec3:
        return Vec3(int(t[0]), int(t[1]), int(t[2]))

    def __str__(self) -> str:
        return f"({self.x}, {self.y}, {self.z})"


ZERO = Vec3(0, 0, 0)
UP = Vec3(0, 1, 0)
DOWN = Vec3(0, -1, 0)


@dataclass(frozen=True, slots=True)
class BlockPos:
    """A position in a dimension. Stored positions always carry their dimension."""

    dim: str
    x: int
    y: int
    z: int

    @property
    def vec(self) -> Vec3:
        return Vec3(self.x, self.y, self.z)

    @staticmethod
    def at(v: Vec3, dim: str = OVERWORLD) -> BlockPos:
        return BlockPos(dim, v.x, v.y, v.z)


class Heading(IntEnum):
    """Turtle heading, as in the firmware: 0 = north (-z), 1 = east (+x), 2 = south (+z), 3 = west (-x)."""

    NORTH = 0
    EAST = 1
    SOUTH = 2
    WEST = 3

    @property
    def delta(self) -> Vec3:
        return _HEADING_DELTA[self]

    def left(self) -> Heading:
        return Heading((self - 1) % 4)

    def right(self) -> Heading:
        return Heading((self + 1) % 4)

    def opposite(self) -> Heading:
        return Heading((self + 2) % 4)

    @property
    def face(self) -> Face:
        return Face(self.name.lower())

    @staticmethod
    def from_delta(d: Vec3) -> Heading:
        for h, v in _HEADING_DELTA.items():
            if v == d:
                return h
        raise ValueError(f"not a horizontal unit vector: {d}")

    @staticmethod
    def parse(s: str | int) -> Heading:
        if isinstance(s, int):
            return Heading(s % 4)
        key = s.strip().lower()
        for h in Heading:
            if key in (h.name.lower(), h.name[0].lower()):
                return h
        return Heading(int(key) % 4)

    def turns_to(self, target: Heading) -> int:
        """Signed number of right turns (-1, 0, 1, 2) to face `target` with the fewest turns."""
        diff = (target - self) % 4
        return {0: 0, 1: 1, 2: 2, 3: -1}[diff]


_HEADING_DELTA: dict[Heading, Vec3] = {
    Heading.NORTH: Vec3(0, 0, -1),
    Heading.EAST: Vec3(1, 0, 0),
    Heading.SOUTH: Vec3(0, 0, 1),
    Heading.WEST: Vec3(-1, 0, 0),
}


class Face(Enum):
    UP = "up"
    DOWN = "down"
    NORTH = "north"
    SOUTH = "south"
    EAST = "east"
    WEST = "west"

    @property
    def delta(self) -> Vec3:
        return _FACE_DELTA[self]

    def opposite(self) -> Face:
        return _FACE_OPPOSITE[self]

    @property
    def horizontal(self) -> bool:
        return self not in (Face.UP, Face.DOWN)

    @property
    def heading(self) -> Heading:
        if not self.horizontal:
            raise ValueError(f"{self} has no heading")
        return Heading[self.name]

    @staticmethod
    def from_delta(d: Vec3) -> Face:
        for f, v in _FACE_DELTA.items():
            if v == d:
                return f
        raise ValueError(f"not a unit vector: {d}")


_FACE_DELTA: dict[Face, Vec3] = {
    Face.UP: Vec3(0, 1, 0),
    Face.DOWN: Vec3(0, -1, 0),
    Face.NORTH: Vec3(0, 0, -1),
    Face.SOUTH: Vec3(0, 0, 1),
    Face.EAST: Vec3(1, 0, 0),
    Face.WEST: Vec3(-1, 0, 0),
}
_FACE_OPPOSITE: dict[Face, Face] = {
    Face.UP: Face.DOWN,
    Face.DOWN: Face.UP,
    Face.NORTH: Face.SOUTH,
    Face.SOUTH: Face.NORTH,
    Face.EAST: Face.WEST,
    Face.WEST: Face.EAST,
}


@dataclass(frozen=True, slots=True)
class Box:
    """Axis-aligned box of blocks, inclusive on both corners."""

    min: Vec3
    max: Vec3

    @staticmethod
    def of(a: Vec3, b: Vec3) -> Box:
        return Box(
            Vec3(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)),
            Vec3(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)),
        )

    @staticmethod
    def sized(origin: Vec3, size: Vec3) -> Box:
        return Box(origin, origin + size - Vec3(1, 1, 1))

    @property
    def size(self) -> Vec3:
        return self.max - self.min + Vec3(1, 1, 1)

    @property
    def volume(self) -> int:
        s = self.size
        return s.x * s.y * s.z

    def contains(self, p: Vec3) -> bool:
        return self.min.x <= p.x <= self.max.x and self.min.y <= p.y <= self.max.y and self.min.z <= p.z <= self.max.z

    def intersects(self, o: Box) -> bool:
        return not (
            o.min.x > self.max.x
            or o.max.x < self.min.x
            or o.min.y > self.max.y
            or o.max.y < self.min.y
            or o.min.z > self.max.z
            or o.max.z < self.min.z
        )

    def intersection(self, o: Box) -> Box | None:
        if not self.intersects(o):
            return None
        return Box(
            Vec3(max(self.min.x, o.min.x), max(self.min.y, o.min.y), max(self.min.z, o.min.z)),
            Vec3(min(self.max.x, o.max.x), min(self.max.y, o.max.y), min(self.max.z, o.max.z)),
        )

    def union(self, o: Box) -> Box:
        return Box(
            Vec3(min(self.min.x, o.min.x), min(self.min.y, o.min.y), min(self.min.z, o.min.z)),
            Vec3(max(self.max.x, o.max.x), max(self.max.y, o.max.y), max(self.max.z, o.max.z)),
        )

    def expand(self, n: int) -> Box:
        d = Vec3(n, n, n)
        return Box(self.min - d, self.max + d)

    def __iter__(self) -> Iterator[Vec3]:
        for y in range(self.min.y, self.max.y + 1):
            for z in range(self.min.z, self.max.z + 1):
                for x in range(self.min.x, self.max.x + 1):
                    yield Vec3(x, y, z)

    def layer(self, y: int) -> Box:
        return Box(Vec3(self.min.x, y, self.min.z), Vec3(self.max.x, y, self.max.z))

    def center(self) -> Vec3:
        return Vec3((self.min.x + self.max.x) // 2, (self.min.y + self.max.y) // 2, (self.min.z + self.max.z) // 2)


# ------------------------------------------------------------------ rotation and mirroring

_HORIZONTAL_CW = ["north", "east", "south", "west"]
_RAIL_SHAPES_CW = {
    # straight
    "north_south": "east_west",
    "east_west": "north_south",
    # ascending
    "ascending_north": "ascending_east",
    "ascending_east": "ascending_south",
    "ascending_south": "ascending_west",
    "ascending_west": "ascending_north",
    # curves
    "south_east": "south_west",
    "south_west": "north_west",
    "north_west": "north_east",
    "north_east": "south_east",
}
_SIDE_PROPS = ("north", "east", "south", "west")


def _rotate_dir(value: str, steps: int) -> str:
    if value in _HORIZONTAL_CW:
        return _HORIZONTAL_CW[(_HORIZONTAL_CW.index(value) + steps) % 4]
    return value


class Rotation(IntEnum):
    """Clockwise rotation around +Y, seen from above (north turns to east)."""

    NONE = 0
    CW_90 = 90
    CW_180 = 180
    CCW_90 = 270

    @property
    def steps(self) -> int:
        return self.value // 90

    def then(self, other: Rotation) -> Rotation:
        return Rotation(((self.steps + other.steps) % 4) * 90)

    def inverse(self) -> Rotation:
        return Rotation(((4 - self.steps) % 4) * 90)

    def apply(self, v: Vec3) -> Vec3:
        """Rotates a position around the origin."""
        x, z = v.x, v.z
        for _ in range(self.steps):
            x, z = -z, x
        return Vec3(x, v.y, z)

    def apply_heading(self, h: Heading) -> Heading:
        return Heading((h + self.steps) % 4)

    def apply_state(self, props: Mapping[str, str]) -> dict[str, str]:
        """Rotates block state properties (facing, axis, rotation, rail shape, side connections)."""
        steps = self.steps
        out = dict(props)
        if steps == 0:
            return out
        for key in ("facing", "horizontal_facing"):
            if key in out:
                out[key] = _rotate_dir(out[key], steps)
        if "axis" in out and steps % 2 == 1 and out["axis"] in ("x", "z"):
            out["axis"] = "z" if out["axis"] == "x" else "x"
        if "rotation" in out and out["rotation"].isdigit():
            out["rotation"] = str((int(out["rotation"]) + 4 * steps) % 16)
        if "shape" in out and out["shape"] in _RAIL_SHAPES_CW:
            shape = out["shape"]
            for _ in range(steps):
                shape = _RAIL_SHAPES_CW[shape]
            out["shape"] = shape
        if any(k in out for k in _SIDE_PROPS):
            for k in _SIDE_PROPS:
                if k in props:
                    out[_rotate_dir(k, steps)] = props[k]
        return out


class Mirror(Enum):
    """Mirroring as in Minecraft: LEFT_RIGHT flips z (north <-> south), FRONT_BACK flips x (east <-> west)."""

    NONE = "none"
    LEFT_RIGHT = "left_right"
    FRONT_BACK = "front_back"

    def apply(self, v: Vec3) -> Vec3:
        if self is Mirror.LEFT_RIGHT:
            return Vec3(v.x, v.y, -v.z)
        if self is Mirror.FRONT_BACK:
            return Vec3(-v.x, v.y, v.z)
        return v

    def _swap_dir(self, value: str) -> str:
        if self is Mirror.LEFT_RIGHT:
            return {"north": "south", "south": "north"}.get(value, value)
        if self is Mirror.FRONT_BACK:
            return {"east": "west", "west": "east"}.get(value, value)
        return value

    def apply_heading(self, h: Heading) -> Heading:
        return Heading[self._swap_dir(h.name.lower()).upper()]

    def apply_state(self, props: Mapping[str, str]) -> dict[str, str]:
        out = dict(props)
        if self is Mirror.NONE:
            return out
        for key in ("facing", "horizontal_facing"):
            if key in out:
                before = out[key]
                out[key] = self._swap_dir(before)
        # Mirroring changes handedness: stairs shapes and door hinges swap left and right.
        if "shape" in out:
            shape = out["shape"]
            if shape.endswith(("_left", "_right")):
                base, side = shape.rsplit("_", 1)
                out["shape"] = f"{base}_{'right' if side == 'left' else 'left'}"
            else:
                out["shape"] = _RAIL_MIRROR[self].get(shape, shape)
        if "hinge" in out:
            out["hinge"] = "right" if out["hinge"] == "left" else "left"
        if "rotation" in out and out["rotation"].isdigit():
            r = int(out["rotation"])
            out["rotation"] = str((8 - r) % 16 if self is Mirror.LEFT_RIGHT else (16 - r) % 16)
        if any(k in out for k in _SIDE_PROPS):
            for k in _SIDE_PROPS:
                if k in props:
                    out[self._swap_dir(k)] = props[k]
        return out


_RAIL_MIRROR: dict[Mirror, dict[str, str]] = {
    Mirror.NONE: {},
    Mirror.LEFT_RIGHT: {
        "ascending_north": "ascending_south",
        "ascending_south": "ascending_north",
        "south_east": "north_east",
        "north_east": "south_east",
        "south_west": "north_west",
        "north_west": "south_west",
    },
    Mirror.FRONT_BACK: {
        "ascending_east": "ascending_west",
        "ascending_west": "ascending_east",
        "south_east": "south_west",
        "south_west": "south_east",
        "north_east": "north_west",
        "north_west": "north_east",
    },
}


@dataclass(frozen=True, slots=True)
class Transform:
    """Mirror first, then rotate, then translate (the order WorldEdit and structure blocks use)."""

    offset: Vec3 = ZERO
    rotation: Rotation = Rotation.NONE
    mirror: Mirror = Mirror.NONE

    def apply(self, v: Vec3) -> Vec3:
        return self.rotation.apply(self.mirror.apply(v)) + self.offset

    def apply_state(self, props: Mapping[str, str]) -> dict[str, str]:
        return self.rotation.apply_state(self.mirror.apply_state(props))

    def apply_heading(self, h: Heading) -> Heading:
        return self.rotation.apply_heading(self.mirror.apply_heading(h))


def section_of(v: Vec3) -> tuple[int, int, int]:
    """16x16x16 section coordinates containing `v` (floor division)."""
    return (v.x >> 4, v.y >> 4, v.z >> 4)
