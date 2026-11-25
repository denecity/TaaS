"""Observations: what turtles learn about blocks and items (ARCHITECTURE 6.4, 12.2).

Drivers produce them (both the real and the simulated driver, the same way); the world model and the observed
registry consume them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Literal

from taas.core import BlockPos

ObservationSource = Literal["inspect", "geo_scan", "inferred", "placed", "blueprint_plan"]


class Source(IntEnum):
    """Stored per cell (uint8). The order is the order of trust for equal timestamps."""

    UNKNOWN = 0
    BLUEPRINT_PLAN = 1
    INFERRED = 2
    GEO_SCAN = 3
    PLACED = 4
    INSPECT = 5

    @staticmethod
    def of(name: ObservationSource) -> Source:
        return _SOURCE_BY_NAME[name]

    @property
    def label(self) -> str:
        return self.name.lower()


_SOURCE_BY_NAME: dict[str, Source] = {
    "inspect": Source.INSPECT,
    "geo_scan": Source.GEO_SCAN,
    "inferred": Source.INFERRED,
    "placed": Source.PLACED,
    "blueprint_plan": Source.BLUEPRINT_PLAN,
}


@dataclass(frozen=True, slots=True)
class BlockObservation:
    """One cell. `block=None` means air (or anything passable). `item` is set for `placed` when the block's
    name isn't known yet, only the item that placed it."""

    pos: BlockPos
    block: str | None
    source: ObservationSource
    t: int
    state: Mapping[str, str] | None = None
    tags: tuple[str, ...] = ()
    turtle_id: int | None = None
    item: str | None = None


@dataclass(frozen=True, slots=True)
class ItemObservation:
    """An item seen in an inventory (for the observed registry)."""

    name: str
    display_name: str | None = None
    tags: tuple[str, ...] = ()
    max_count: int | None = None


@dataclass(frozen=True, slots=True)
class GeoScan:
    """One Geo Scanner result: every non-air block in `radius` around `origin`; everything else inside is air."""

    origin: BlockPos
    radius: int
    blocks: tuple[BlockObservation, ...] = field(default_factory=tuple)
    t: int = 0
    turtle_id: int | None = None
