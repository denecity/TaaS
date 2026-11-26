"""The world model: sections in memory (LRU) and in SQLite, observation ingestion, region queries and deltas
(ARCHITECTURE 12)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from taas.core import OVERWORLD, BlockPos, Box, Bus, Clock, TaasModel, Vec3
from taas.db import WorldSectionRepo
from taas.world.observations import BlockObservation, GeoScan, Source
from taas.world.registry import ObservedRegistry
from taas.world.sections import (
    AIR,
    UNKNOWN_CELL,
    BlockState,
    Cell,
    Section,
    SectionKey,
    index_pos,
    keys_in,
    local_index,
    observation_state,
    section_key,
)

log = logging.getLogger("taas.world")

DELTA_INTERVAL_S = 0.25
FLUSH_INTERVAL_S = 5.0
DEFAULT_CACHE_SECTIONS = 2048
MAX_DELTA_CELLS = 20_000


class DeltaCell(TaasModel):
    x: int
    y: int
    z: int
    block: str | None
    state: dict[str, str] | None = None
    source: str


class WorldDelta(TaasModel):
    """Changed cells since the last delta (batched every 250 ms)."""

    dim: str
    cells: list[DeltaCell]


WORLD_TOPICS = {"world.delta": WorldDelta}

_Key = tuple[str, SectionKey]


@dataclass(slots=True)
class _Pending:
    i: int
    block: BlockState
    source: Source
    t: int
    item: str | None


def _delta_cell(v: Vec3, c: Cell) -> DeltaCell:
    return DeltaCell(x=v.x, y=v.y, z=v.z, block=c.block.name, state=c.block.state_dict or None, source=c.source.label)


class WorldService:
    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        repo: WorldSectionRepo | None = None,
        *,
        registry: ObservedRegistry | None = None,
        cache_sections: int = DEFAULT_CACHE_SECTIONS,
    ) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(WORLD_TOPICS)
        self.repo = repo
        self.registry = registry
        self.cache_sections = cache_sections
        self._cache: OrderedDict[_Key, Section] = OrderedDict()
        self._stored: set[_Key] = set()
        self._pending: dict[_Key, list[_Pending]] = {}
        self._loading: dict[_Key, asyncio.Task[Section]] = {}
        self._placed_items: dict[tuple[str, int, int, int], str] = {}
        self._delta: dict[str, set[Vec3]] = {}
        self._region_subs: list[tuple[str, Box, Callable[[list[DeltaCell]], None]]] = []
        self._task: asyncio.Task[None] | None = None

    # -- lifecycle

    async def start(self) -> None:
        if self.repo is not None:
            self._stored = {(d, (x, y, z)) for d, x, y, z in await self.repo.all_keys()}
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="world")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.settle()
        self.publish_deltas()
        await self.flush()

    async def _loop(self) -> None:
        since_flush = 0.0
        while True:
            await self.clock.sleep(DELTA_INTERVAL_S)
            self.publish_deltas()
            since_flush += DELTA_INTERVAL_S
            if since_flush >= FLUSH_INTERVAL_S:
                since_flush = 0.0
                try:
                    await self.flush()
                except Exception:
                    log.exception("world flush failed")

    async def flush(self) -> None:
        """Saves dirty sections."""
        dirty = [(k, s) for k, s in self._cache.items() if s.dirty]
        if not dirty:
            return
        items = [(dim, *key, s.encode()) for (dim, key), s in dirty]
        for _, s in dirty:
            s.dirty = False
        if self.repo is not None:
            await self.repo.put_many(items, t=self.clock.now_ms())
            self._stored.update(k for k, _ in dirty)
        self._evict()

    async def settle(self) -> None:
        """Waits until observations for sections being loaded have been applied."""
        while self._loading:
            await asyncio.gather(*self._loading.values(), return_exceptions=True)

    async def clear(self) -> None:
        """Forgets the whole world model."""
        await self.settle()
        self._cache.clear()
        self._stored.clear()
        self._placed_items.clear()
        self._delta.clear()
        if self.repo is not None:
            await self.repo.delete_all()

    # -- section access

    def _evict(self) -> None:
        excess = len(self._cache) - self.cache_sections
        if excess <= 0:
            return
        for k in [k for k, s in self._cache.items() if not s.dirty][:excess]:
            del self._cache[k]

    def loaded(self, dim: str, key: SectionKey) -> Section | None:
        s = self._cache.get((dim, key))
        if s is not None:
            self._cache.move_to_end((dim, key))
        return s

    def _exists(self, k: _Key) -> bool:
        return k in self._cache or k in self._stored

    async def section(self, dim: str, key: SectionKey, *, create: bool = False) -> Section | None:
        k = (dim, key)
        s = self.loaded(dim, key)
        if s is not None:
            return s
        if k in self._stored:
            return await self._load(k)
        if not create:
            return None
        return self._new(k)

    def _new(self, k: _Key) -> Section:
        """A new, empty section. Not evicted before the caller writes to it (only clean sections are evicted)."""
        s = Section(k[1])
        s.dirty = True
        self._cache[k] = s
        return s

    def _load(self, k: _Key) -> asyncio.Task[Section]:
        task = self._loading.get(k)
        if task is None:
            task = asyncio.get_running_loop().create_task(self._do_load(k))
            self._loading[k] = task
        return task

    async def _do_load(self, k: _Key) -> Section:
        try:
            data = await self.repo.get(k[0], *k[1]) if self.repo is not None else None
            s = Section.decode(k[1], data) if data is not None else Section(k[1])
            if k in self._cache:  # created meanwhile
                s = self._cache[k]
            else:
                self._cache[k] = s
            for p in self._pending.pop(k, []):
                self._apply(k[0], s, p)
            self._evict()
            return s
        finally:
            self._loading.pop(k, None)

    async def load_region(self, dim: str, box: Box) -> list[Section]:
        """Loads every stored section in `box` into memory (call before synchronous queries such as A*)."""
        out: list[Section] = []
        for key in keys_in(box):
            s = await self.section(dim, key)
            if s is not None:
                out.append(s)
        return out

    # -- queries

    def cell(self, pos: BlockPos) -> Cell:
        """Synchronous lookup in loaded sections. Cells in sections that aren't loaded read as unknown."""
        s = self._cache.get((pos.dim, section_key(pos.vec)))
        return UNKNOWN_CELL if s is None else s.cell(local_index(pos.vec))

    def cell_at(self, v: Vec3, dim: str = OVERWORLD) -> Cell:
        s = self._cache.get((dim, section_key(v)))
        return UNKNOWN_CELL if s is None else s.cell(local_index(v))

    async def get(self, pos: BlockPos) -> Cell:
        s = await self.section(pos.dim, section_key(pos.vec))
        return UNKNOWN_CELL if s is None else s.cell(local_index(pos.vec))

    async def region(self, dim: str, box: Box) -> list[tuple[Vec3, Cell]]:
        """Every known cell in `box`."""
        out: list[tuple[Vec3, Cell]] = []
        for s in await self.load_region(dim, box):
            for i, c in s.iter_known():
                v = index_pos(s.key, i)
                if box.contains(v):
                    out.append((v, c))
        return out

    async def find(self, dim: str, box: Box, predicate: Callable[[Cell], bool]) -> list[Vec3]:
        return [v for v, c in await self.region(dim, box) if predicate(c)]

    async def locate(self, block: str, *, dim: str | None = None, limit: int = 100) -> list[BlockPos]:
        """Known cells holding `block` (in any state), searched through every stored section in key order."""
        out: list[BlockPos] = []
        for d, key in self.stored_keys(dim):
            s = await self.section(d, key)
            if s is None:
                continue
            idx = [i for i, b in enumerate(s.palette) if b.name == block]
            if not idx:
                continue
            hits = np.flatnonzero(np.isin(s.blocks, idx) & (s.sources != Source.UNKNOWN))
            for i in hits[: limit - len(out)]:
                v = index_pos(key, int(i))
                out.append(BlockPos(d, v.x, v.y, v.z))
            if len(out) >= limit:
                break
        return out

    def dims(self) -> list[str]:
        """Dimensions with stored or loaded sections."""
        return sorted({k[0] for k in self.stored_keys()})

    def category(self, cell: Cell) -> str | None:
        """The registry category of a cell's block (None for air or unknown cells)."""
        if not cell.known or cell.block.is_air or self.registry is None:
            return None
        return self.registry.category(cell.block.name)

    def stored_keys(self, dim: str | None = None) -> list[_Key]:
        keys = set(self._stored) | set(self._cache)
        return sorted(k for k in keys if dim is None or k[0] == dim)

    # -- ingestion

    def observe(self, observations: Sequence[BlockObservation]) -> None:
        for o in observations:
            v = o.pos.vec
            item = o.item if o.source == "placed" and o.block is None else None
            self._ingest(o.pos.dim, v, observation_state(o), Source.of(o.source), o.t, item)

    def observe_scan(self, scan: GeoScan) -> None:
        """Every listed block, and air for every other cell inside the scanned cube (except the scanner's cell)."""
        dim = scan.origin.dim
        listed = {o.pos.vec: o for o in scan.blocks}
        o = scan.origin.vec
        r = scan.radius
        box = Box(o - Vec3(r, r, r), o + Vec3(r, r, r))
        for v in box:
            if v == o:
                continue
            obs = listed.get(v)
            block = observation_state(obs) if obs is not None else AIR
            self._ingest(dim, v, block, Source.GEO_SCAN, scan.t, None)

    def set_block(self, pos: BlockPos, block: str | None, source: Source, t: int | None = None) -> None:
        """Direct write (tests, operator edits, simulator seeding)."""
        self._ingest(pos.dim, pos.vec, BlockState.of(block), source, self.clock.now_ms() if t is None else t, None)

    def _ingest(self, dim: str, v: Vec3, block: BlockState, source: Source, t: int, item: str | None = None) -> None:  # noqa: PLR0917
        k = (dim, section_key(v))
        p = _Pending(local_index(v), block, source, t, item)
        s = self.loaded(*k)
        if s is not None:
            self._apply(dim, s, p)
        elif k in self._stored:
            self._pending.setdefault(k, []).append(p)
            self._load(k)
        else:
            self._apply(dim, self._new(k), p)
            self._evict()

    def _apply(self, dim: str, s: Section, p: _Pending) -> None:
        old = s.cell(p.i)
        changed = s.apply(p.i, p.block, p.source, p.t)
        if changed is None:
            return
        v = index_pos(s.key, p.i)
        pk = (dim, v.x, v.y, v.z)
        if p.item is not None:
            self._placed_items[pk] = p.item
        elif pk in self._placed_items:
            item = self._placed_items.pop(pk)
            learned = p.source == Source.INSPECT and old.source == Source.PLACED and p.block.name is not None
            if learned and self.registry is not None and p.block.name is not None:
                self.registry.learn_placement(item, p.block.name)
        if changed:
            self._delta.setdefault(dim, set()).add(v)

    # -- deltas

    def subscribe_region(self, dim: str, box: Box, cb: Callable[[list[DeltaCell]], None]) -> Callable[[], None]:
        """Calls `cb` with the changed cells inside `box` on every delta batch."""
        entry = (dim, box, cb)
        self._region_subs.append(entry)

        def remove() -> None:
            with contextlib.suppress(ValueError):
                self._region_subs.remove(entry)

        return remove

    def publish_deltas(self) -> None:
        if not self._delta:
            return
        pending, self._delta = self._delta, {}
        for dim, cells in pending.items():
            out = [_delta_cell(v, self.cell_at(v, dim)) for v in sorted(cells)[:MAX_DELTA_CELLS]]
            self.bus.publish("world.delta", WorldDelta(dim=dim, cells=out))
            for sdim, box, cb in list(self._region_subs):
                if sdim != dim:
                    continue
                inside = [c for c in out if box.contains(Vec3(c.x, c.y, c.z))]
                if inside:
                    try:
                        cb(inside)
                    except Exception:
                        log.exception("world region subscriber failed")

    # -- copies (simulator seeding, sim runs on a copy of the model)

    async def copy_region(self, dim: str, box: Box) -> dict[SectionKey, Section]:
        out: dict[SectionKey, Section] = {}
        for s in await self.load_region(dim, box):
            c = Section.decode(s.key, s.encode())
            out[s.key] = c
        return out

    def stats(self) -> dict[str, Any]:
        return {
            "loaded_sections": len(self._cache),
            "stored_sections": len(self._stored),
            "loading": len(self._loading),
            "pending_cells": sum(len(v) for v in self._pending.values()),
        }
