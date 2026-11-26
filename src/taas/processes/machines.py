"""MachineService: machine instances in the world, their status and how turtles reach their ports
(IMPLEMENTATION_PLAN 6.1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from taas.core import Bus, Clock, Conflict, Face, Heading, NotFound, ValidationFailed, Vec3, new_id
from taas.db import Repositories
from taas.processes.models import PROCESS_TOPICS, Machine, MachineStatus, MachineType, MachineUpdated, PortSpec
from taas.processes.registry import ProcessRegistry

Direction = Literal["forward", "up", "down"]


@dataclass(frozen=True)
class PortAccess:
    """Where a turtle stands to use a port, which way it faces and which direction it acts in."""

    stand: Vec3
    direction: Direction
    heading: Heading | None
    cell: Vec3


def port_access(machine: Machine, port: PortSpec) -> PortAccess:
    """The rotated port cell and the turtle position next to the port face."""
    cell = machine.vec + machine.rotation.apply(port.offset)
    face = Face.from_delta(machine.rotation.apply(port.face.delta))
    stand = cell + face.delta
    if face == Face.UP:
        return PortAccess(stand, "down", None, cell)
    if face == Face.DOWN:
        return PortAccess(stand, "up", None, cell)
    # the turtle stands on the `face` side and looks back at the cell
    return PortAccess(stand, "forward", face.heading.opposite(), cell)


class MachineService:
    def __init__(self, clock: Clock, bus: Bus, repos: Repositories | None, registry: ProcessRegistry) -> None:
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.registry = registry
        self.machines: dict[str, Machine] = {}
        bus.register_topics(PROCESS_TOPICS)

    async def start(self) -> None:
        if self.repos is not None:
            for doc in await self.repos.machines.all():
                m = Machine.load(doc)
                self.machines[m.id] = m

    async def stop(self) -> None:
        return None

    def get(self, machine_id: str) -> Machine:
        m = self.machines.get(machine_id)
        if m is None:
            raise NotFound(f"machine {machine_id} not found", details={"machine_id": machine_id})
        return m

    def type_of(self, machine: Machine) -> MachineType:
        mt = self.registry.machine_type(machine.type)
        if mt is None:
            raise NotFound(f"machine type {machine.type} is not registered (is its plugin active?)")
        return mt

    def list(self, *, swarm_id: str | None = None, type_id: str | None = None) -> list[Machine]:
        return [
            m
            for m in sorted(self.machines.values(), key=lambda m: m.id)
            if (swarm_id is None or m.swarm_id in (None, swarm_id)) and (type_id is None or m.type == type_id)
        ]

    def ready(self, type_ids: list[str], swarm_id: str | None, near: Vec3 | None = None) -> Machine | None:
        """A ready (or busy, since tasks queue on it) machine of one of the types, nearest first."""
        found = [m for t in type_ids for m in self.list(swarm_id=swarm_id, type_id=t) if m.status in ("ready", "busy")]
        if not found:
            return None
        return min(found, key=lambda m: (m.vec.manhattan(near) if near else 0, m.id))

    async def add(self, *, type: str, x: int, y: int, z: int, **fields: Any) -> Machine:
        mt = self.registry.machine_type(type)
        if mt is None:
            raise ValidationFailed(f"unknown machine type {type}", details={"type": type})
        if mt.kind == "turtle":
            raise ValidationFailed(f"{type} is the turtle itself; it has no placed instance")
        m = Machine.model_validate({**fields, "id": new_id("mach"), "type": type, "x": x, "y": y, "z": z})
        if any(o.anchor == m.anchor for o in self.machines.values()):
            raise Conflict(f"a machine at {x} {y} {z} exists")
        await self._save(m)
        return m

    async def update(self, machine_id: str, **fields: Any) -> Machine:
        m = self.get(machine_id)
        merged = Machine.model_validate({**m.model_dump(), **fields, "id": m.id})
        await self._save(merged)
        return merged

    async def set_status(self, machine_id: str, status: MachineStatus) -> Machine:
        return await self.update(machine_id, status=status)

    async def remove(self, machine_id: str) -> None:
        self.get(machine_id)
        del self.machines[machine_id]
        if self.repos is not None:
            await self.repos.machines.delete(machine_id)
        self.bus.publish("machine.updated", MachineUpdated(machine=None, machine_id=machine_id, deleted=True))

    async def _save(self, m: Machine) -> None:
        self.machines[m.id] = m
        if self.repos is not None:
            await self.repos.machines.put(
                m.id, m.dump(), t=self.clock.now_ms(), swarm_id=m.swarm_id, type=m.type, status=m.status
            )
        self.bus.publish("machine.updated", MachineUpdated(machine=m.model_copy(), machine_id=m.id))

    def access(self, machine: Machine, port_name: str) -> PortAccess:
        mt = self.type_of(machine)
        port = mt.port(port_name)
        if port is None:
            raise NotFound(f"machine type {mt.id} has no port {port_name!r}")
        return port_access(machine, port)
