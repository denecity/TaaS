"""Simulated turtles plugged into a full `Services` (scheduler, executor, world model, fleet)."""

from __future__ import annotations

from collections.abc import Mapping

from taas.app import Services
from taas.core import Heading, Vec3
from taas.drivers import SimDriver
from taas.protocol import Fuel
from taas.sim import Scenario, SimWorld
from taas.sim.world import Stack
from taas.swarms import ContainerRef, Swarm


async def add_turtle(
    services: Services,
    sc: Scenario,
    turtle_id: int,
    pos: Vec3,
    swarm: Swarm,
    *,
    heading: Heading = Heading.NORTH,
    fuel: Fuel = 5000,
    items: Mapping[str, int] | None = None,
) -> SimDriver:
    """Spawns a simulated turtle, registers its driver, marks it online and puts it in `swarm`."""
    t = sc.turtles.get(turtle_id) or sc.spawn(turtle_id, pos, heading, fuel=fuel, items=items)
    return await attach(services, sc, t.id, swarm)


async def attach(services: Services, sc: Scenario, turtle_id: int, swarm: Swarm) -> SimDriver:
    t = sc.turtles[turtle_id]
    d = SimDriver(
        t,
        clock=services.clock,
        hooks=services.hooks,
        peripheral_types=lambda: dict(services.plugins.registries.peripheral_types.items()),
    )
    services.sim_drivers[t.id] = d
    services.fleet.set_online(t.id, True, pose=d.pose)
    services.swarms.assign_turtle(t.id, swarm.id)
    await d.sync()
    return d


async def add_chest(
    services: Services,
    sim: SimWorld,
    pos: Vec3,
    *,
    role: str = "storage",
    owner: Swarm | None = None,
    items: Mapping[str, int] | None = None,
) -> ContainerRef:
    """A chest in the simulated world, known to the world model and registered as a container."""
    sim.set(pos, "minecraft:chest")
    slots = sim.container(pos)
    assert slots is not None
    i = 0
    for name, count in (items or {}).items():
        left = count
        while left > 0:
            n = min(64, left)
            slots[i] = Stack(name, n)
            left -= n
            i += 1
    return await services.swarms.add_container(
        x=pos.x, y=pos.y, z=pos.z, role=role, owner_swarm_id=owner.id if owner else None
    )


def chest_items(sim: SimWorld, pos: Vec3) -> dict[str, int]:
    out: dict[str, int] = {}
    for s in sim.container(pos) or []:
        if s is not None:
            out[s.name] = out.get(s.name, 0) + s.count
    return out
