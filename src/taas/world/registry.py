"""The observed registry: every block and item name turtles have seen, with tags and categories (ARCHITECTURE 6.4,
11). Nothing is hard-coded to vanilla."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import Field

from taas.core import Bus, Clock, NotFound, TaasModel, Versioned
from taas.db import ObservedRegistryRepo
from taas.world.classifier import Classifier
from taas.world.observations import BlockObservation, ItemObservation
from taas.world.profiles import EntryKind

log = logging.getLogger("taas.world.registry")

FLUSH_S = 2.0


class RegistryEntry(Versioned):
    name: str
    kind: EntryKind
    tags: list[str] = Field(default_factory=list)
    display_name: str | None = None
    max_count: int | None = None
    category: str = "unknown"
    category_reason: str = ""
    first_seen: int = 0
    last_seen: int = 0
    places_as: str | None = None  # item → block it places
    placed_by: str | None = None  # block → item that places it


class RegistryUpdated(TaasModel):
    entries: list[RegistryEntry]


REGISTRY_TOPICS = {"registry.updated": RegistryUpdated}


class ObservedRegistry:
    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        classifier: Classifier,
        repo: ObservedRegistryRepo | None = None,
    ) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(REGISTRY_TOPICS)
        self.classifier = classifier
        self.repo = repo
        self.entries: dict[tuple[EntryKind, str], RegistryEntry] = {}
        self._dirty: set[tuple[EntryKind, str]] = set()
        self._changed: set[tuple[EntryKind, str]] = set()
        self._task: asyncio.Task[None] | None = None
        classifier.profiles.on_change(self.reclassify)

    # -- lifecycle

    async def start(self) -> None:
        if self.repo is not None:
            for doc in await self.repo.all():
                e = RegistryEntry.load(doc)
                self.entries[(e.kind, e.name)] = e
        self.reclassify()
        self._changed.clear()
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="registry")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.flush()

    async def _loop(self) -> None:
        while True:
            await self.clock.sleep(FLUSH_S)
            try:
                await self.flush()
            except Exception:
                log.exception("registry flush failed")

    async def flush(self) -> None:
        if self._changed:
            changed = [self.entries[k].model_copy() for k in sorted(self._changed)]
            self._changed.clear()
            self.bus.publish("registry.updated", RegistryUpdated(entries=changed))
        if self.repo is None or not self._dirty:
            return
        keys, self._dirty = self._dirty, set()
        await self.repo.put_many(
            ((k[0], k[1], self.entries[k].dump()) for k in keys if k in self.entries), t=self.clock.now_ms()
        )

    # -- queries

    def get(self, kind: EntryKind, name: str) -> RegistryEntry | None:
        return self.entries.get((kind, name))

    def require(self, kind: EntryKind, name: str) -> RegistryEntry:
        e = self.get(kind, name)
        if e is None:
            raise NotFound(f"{kind} {name} not in the registry", details={"kind": kind, "name": name})
        return e

    def all(self, kind: EntryKind | None = None, category: str | None = None) -> list[RegistryEntry]:
        return [
            e
            for (k, _), e in sorted(self.entries.items())
            if (kind is None or k == kind) and (category is None or e.category == category)
        ]

    def category(self, name: str | None, kind: EntryKind = "block") -> str | None:
        """The category of a name, seen or not (unseen names are classified by name alone)."""
        if name is None:
            return None
        e = self.entries.get((kind, name))
        if e is not None:
            return e.category
        return self.classifier.classify(name, kind)

    # -- learning

    def _touch(self, kind: EntryKind, name: str, tags: Iterable[str], t: int, **fields: Any) -> RegistryEntry:
        key = (kind, name)
        e = self.entries.get(key)
        new_tags = sorted(set(tags))
        if e is None:
            e = RegistryEntry(name=name, kind=kind, tags=new_tags, first_seen=t, last_seen=t)
            self.entries[key] = e
            self._classify(e)
            self._dirty.add(key)
            self._changed.add(key)
        else:
            if new_tags and not set(new_tags) <= set(e.tags):
                e.tags = sorted(set(e.tags) | set(new_tags))
                self._classify(e)
                self._changed.add(key)
            if t - e.last_seen > 60_000:
                e.last_seen = t
                self._dirty.add(key)
        for f, v in fields.items():
            if v is not None and getattr(e, f) != v:
                setattr(e, f, v)
                self._dirty.add(key)
                self._changed.add(key)
        if key in self._changed:
            self._dirty.add(key)
        return e

    def _classify(self, e: RegistryEntry) -> None:
        e.category, e.category_reason = self.classifier.explain(e.name, e.kind, e.tags)

    def observe_blocks(self, observations: Sequence[BlockObservation]) -> None:
        for o in observations:
            if o.block is not None:
                self._touch("block", o.block, o.tags, o.t)

    def observe_items(self, items: Sequence[ItemObservation]) -> None:
        t = self.clock.now_ms()
        for i in items:
            self._touch("item", i.name, i.tags, t, display_name=i.display_name, max_count=i.max_count)

    def learn_placement(self, item: str, block: str) -> None:
        """`item` placed `block` (seen by inspecting a cell after a `place`)."""
        t = self.clock.now_ms()
        self._touch("item", item, (), t, places_as=block)
        self._touch("block", block, (), t, placed_by=item)

    def set_placement(self, item: str, block: str | None) -> None:
        """Operator edit of the placement mapping."""
        e = self.require("item", item)
        old = e.places_as
        e.places_as = block
        self._dirty.add(("item", item))
        self._changed.add(("item", item))
        if old is not None and (b := self.entries.get(("block", old))) is not None and b.placed_by == item:
            b.placed_by = None
            self._dirty.add(("block", old))
            self._changed.add(("block", old))
        if block is not None:
            self._touch("block", block, (), self.clock.now_ms(), placed_by=item)

    def set_category(self, kind: EntryKind, name: str, category: str | None) -> RegistryEntry:
        """Operator override (None clears it). Saved with the active profile."""
        self.require(kind, name)
        self.classifier.profiles.set_override(kind, name, category)  # triggers reclassify
        return self.require(kind, name)

    def reclassify(self) -> None:
        for key, e in self.entries.items():
            before = (e.category, e.category_reason)
            self._classify(e)
            if (e.category, e.category_reason) != before:
                self._dirty.add(key)
                self._changed.add(key)
