"""StockService: what a swarm has, from known container contents and turtle inventories
(IMPLEMENTATION_PLAN 5.8).

Container contents are learned when a turtle stands next to a container and lists it through the generic inventory
peripheral (after unloading, fetching or delivering), or reported directly. Further sources (ME/RS bridges,
BACKLOG-1) plug in as `StockSource`s.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from taas.core import Bus, Clock
from taas.db import Repositories
from taas.fleet import FleetService
from taas.processes.models import PROCESS_TOPICS, StockChanged


class ContainerLike(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def owner_swarm_id(self) -> str | None: ...


class ContainerDirectory(Protocol):
    """The swarm service's container registry (a sibling module, so only its shape is known here)."""

    @property
    def containers(self) -> Mapping[str, ContainerLike]: ...

    def containers_for(self, swarm_id: str | None, role: str | None = None) -> Sequence[ContainerLike]: ...


class StockSource(Protocol):
    async def items(self, swarm_id: str | None) -> dict[str, int]: ...


def _add(into: dict[str, int], items: Mapping[str, int]) -> None:
    for k, v in items.items():
        if v > 0:
            into[k] = into.get(k, 0) + v


class StockService:
    def __init__(
        self, clock: Clock, bus: Bus, repos: Repositories | None, swarms: ContainerDirectory, fleet: FleetService
    ) -> None:
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.swarms = swarms
        self.fleet = fleet
        self.contents: dict[str, dict[str, int]] = {}
        self.sources: list[StockSource] = []
        bus.register_topics(PROCESS_TOPICS)

    async def start(self) -> None:
        if self.repos is not None:
            for doc in await self.repos.container_stock.all():
                cid = str(doc.get("id", ""))
                items = doc.get("items", {})
                if cid and isinstance(items, dict):
                    self.contents[cid] = {str(k): int(v) for k, v in items.items()}  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]

    async def stop(self) -> None:
        return None

    async def observe_container(self, container_id: str, items: Mapping[str, int]) -> None:
        """The full contents of a container, as just listed."""
        clean = {k: int(v) for k, v in items.items() if v > 0}
        if self.contents.get(container_id) == clean:
            return
        self.contents[container_id] = clean
        if self.repos is not None:
            await self.repos.container_stock.put(
                container_id, {"id": container_id, "items": clean}, t=self.clock.now_ms()
            )
        owner = self.swarms.containers.get(container_id)
        self.bus.publish(
            "stock.changed",
            StockChanged(swarm_id=owner.owner_swarm_id if owner else None, container_id=container_id),
        )

    def container(self, container_id: str) -> dict[str, int]:
        return dict(self.contents.get(container_id, {}))

    def storage(self, swarm_id: str | None) -> dict[str, int]:
        """Items in the containers the swarm uses for storage."""
        out: dict[str, int] = {}
        for c in self.swarms.containers_for(swarm_id, "storage"):
            _add(out, self.contents.get(c.id, {}))
        return out

    def turtles(self, swarm_id: str | None) -> dict[str, int]:
        out: dict[str, int] = {}
        for rec in self.fleet.all():
            if swarm_id is not None and rec.swarm_id != swarm_id:
                continue
            for s in rec.inventory:
                if s is not None:
                    _add(out, {s.name: s.count})
        return out

    async def for_swarm(self, swarm_id: str | None, *, include_turtles: bool = True) -> dict[str, int]:
        out = self.storage(swarm_id)
        if include_turtles:
            _add(out, self.turtles(swarm_id))
        for src in self.sources:
            _add(out, await src.items(swarm_id))
        return out

    def where(self, item: str, swarm_id: str | None) -> list[tuple[str, int]]:
        """Storage containers holding `item`, most first."""
        found = [
            (c.id, self.contents.get(c.id, {}).get(item, 0)) for c in self.swarms.containers_for(swarm_id, "storage")
        ]
        return sorted([f for f in found if f[1] > 0], key=lambda f: -f[1])
