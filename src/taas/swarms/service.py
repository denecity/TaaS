"""SwarmService: swarms, containers and turtle membership (ARCHITECTURE 6.2)."""

from __future__ import annotations

import logging
from typing import Any

from taas.core import Bus, Clock, Conflict, NotFound, TaasModel, ValidationFailed, new_id
from taas.db import Repositories
from taas.fleet import FleetService, HealthThresholds
from taas.swarms.models import ContainerRef, Swarm

log = logging.getLogger("taas.swarms")


class SwarmUpdated(TaasModel):
    swarm: Swarm | None
    swarm_id: str
    deleted: bool = False


class ContainerUpdated(TaasModel):
    container: ContainerRef | None
    container_id: str
    deleted: bool = False


SWARM_TOPICS = {"swarm.updated": SwarmUpdated, "container.updated": ContainerUpdated}


class SwarmService:
    def __init__(self, clock: Clock, bus: Bus, repos: Repositories | None, fleet: FleetService) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(SWARM_TOPICS)
        self.repos = repos
        self.fleet = fleet
        self.swarms: dict[str, Swarm] = {}
        self.containers: dict[str, ContainerRef] = {}

    async def start(self) -> None:
        if self.repos is not None:
            for doc in await self.repos.swarms.all():
                s = Swarm.load(doc)
                self.swarms[s.id] = s
            for doc in await self.repos.containers.all():
                c = ContainerRef.load(doc)
                self.containers[c.id] = c

    async def stop(self) -> None:
        """Nothing to flush: every change is written when it happens."""

    # -- swarms

    def get(self, swarm_id: str) -> Swarm:
        s = self.swarms.get(swarm_id)
        if s is None:
            raise NotFound(f"swarm {swarm_id} not found", details={"swarm_id": swarm_id})
        return s

    def find(self, swarm_id: str | None) -> Swarm | None:
        return self.swarms.get(swarm_id) if swarm_id else None

    def all(self) -> list[Swarm]:
        return sorted(self.swarms.values(), key=lambda s: s.name)

    def by_name(self, name: str) -> Swarm | None:
        return next((s for s in self.swarms.values() if s.name == name), None)

    async def _save(self, s: Swarm) -> None:
        if self.repos is not None:
            await self.repos.swarms.put(s.id, s.dump(), t=self.clock.now_ms(), name=s.name)
        self.bus.publish("swarm.updated", SwarmUpdated(swarm=s.model_copy(deep=True), swarm_id=s.id))

    async def create(self, name: str, **fields: Any) -> Swarm:
        if not name.strip():
            raise ValidationFailed("swarm name is empty")
        if self.by_name(name) is not None:
            raise Conflict(f"a swarm named {name!r} exists", details={"name": name})
        s = Swarm.model_validate({**fields, "id": new_id("swarm"), "name": name, "created_at": self.clock.now_ms()})
        self.swarms[s.id] = s
        await self._save(s)
        return s

    async def update(self, swarm_id: str, **fields: Any) -> Swarm:
        s = self.get(swarm_id)
        if "name" in fields and fields["name"] != s.name and self.by_name(fields["name"]) is not None:
            raise Conflict(f"a swarm named {fields['name']!r} exists")
        merged = Swarm.model_validate({**s.model_dump(), **fields, "id": s.id})
        for cid in (*merged.storage, *merged.fuel_sources):
            if cid not in self.containers:
                raise ValidationFailed(f"container {cid} not found", details={"container_id": cid})
        self.swarms[swarm_id] = merged
        await self._save(merged)
        return merged

    async def delete(self, swarm_id: str) -> None:
        self.get(swarm_id)
        for rec in self.fleet.in_swarm(swarm_id):
            self.fleet.set_swarm(rec.id, None)
        del self.swarms[swarm_id]
        if self.repos is not None:
            await self.repos.swarms.delete(swarm_id)
        self.bus.publish("swarm.updated", SwarmUpdated(swarm=None, swarm_id=swarm_id, deleted=True))

    def assign_turtle(self, turtle_id: int, swarm_id: str | None) -> None:
        if swarm_id is not None:
            self.get(swarm_id)
        self.fleet.set_swarm(turtle_id, swarm_id)

    def priority(self, swarm_id: str | None) -> int:
        s = self.find(swarm_id)
        return s.priority if s is not None else 0

    def thresholds(self, swarm_id: str | None) -> HealthThresholds:
        s = self.find(swarm_id)
        if s is None:
            return HealthThresholds()
        p = s.policies
        return HealthThresholds(
            low_fuel=p.low_fuel,
            min_free_slots=max(0, p.unload_free_slots - 1),
            pose_stale_moves=p.pose_stale_moves,
            stuck_s=p.stuck_s,
        )

    # -- containers

    def container(self, container_id: str) -> ContainerRef:
        c = self.containers.get(container_id)
        if c is None:
            raise NotFound(f"container {container_id} not found", details={"container_id": container_id})
        return c

    def containers_for(self, swarm_id: str | None, role: str | None = None) -> list[ContainerRef]:
        """Containers a swarm may use: its own (in the swarm's preference order), then shared ones."""
        s = self.find(swarm_id)
        ordered: list[ContainerRef] = []
        if s is not None:
            if role == "storage":
                ids = s.storage
            elif role == "fuel":
                ids = s.fuel_sources
            else:
                ids = [*s.storage, *s.fuel_sources]
            ordered = [self.containers[i] for i in ids if i in self.containers]
        rest = [
            c
            for c in sorted(self.containers.values(), key=lambda c: c.id)
            if c not in ordered
            and (c.owner_swarm_id is None or c.owner_swarm_id == swarm_id)
            and (role is None or c.role == role)
        ]
        return ordered + rest

    async def add_container(self, **fields: Any) -> ContainerRef:
        c = ContainerRef.model_validate({**fields, "id": new_id("ct")})
        if any(o.pos == c.pos for o in self.containers.values()):
            raise Conflict(f"a container at {c.x} {c.y} {c.z} exists")
        self.containers[c.id] = c
        await self._save_container(c)
        return c

    async def update_container(self, container_id: str, **fields: Any) -> ContainerRef:
        c = self.container(container_id)
        merged = ContainerRef.model_validate({**c.model_dump(), **fields, "id": c.id})
        self.containers[c.id] = merged
        await self._save_container(merged)
        return merged

    async def remove_container(self, container_id: str) -> None:
        self.container(container_id)
        del self.containers[container_id]
        for s in self.swarms.values():
            if container_id in s.storage or container_id in s.fuel_sources:
                s.storage = [i for i in s.storage if i != container_id]
                s.fuel_sources = [i for i in s.fuel_sources if i != container_id]
                await self._save(s)
        if self.repos is not None:
            await self.repos.containers.delete(container_id)
        self.bus.publish("container.updated", ContainerUpdated(container=None, container_id=container_id, deleted=True))

    async def _save_container(self, c: ContainerRef) -> None:
        if self.repos is not None:
            await self.repos.containers.put(
                c.id, c.dump(), t=self.clock.now_ms(), swarm_id=c.owner_swarm_id, dim=c.dim, x=c.x, y=c.y, z=c.z
            )
        self.bus.publish("container.updated", ContainerUpdated(container=c.model_copy(), container_id=c.id))
