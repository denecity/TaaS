"""Machines, port access, the process registry, stock and the planning service (P9)."""

from __future__ import annotations

import pytest

from taas.app import build_services
from taas.core import Bus, Config, Conflict, Face, Heading, Rotation, ValidationFailed, Vec3, VirtualClock
from taas.fleet import FleetService
from taas.processes import Machine, MachineService, PortSpec, ProcessRegistry, StockService, port_access
from taas.swarms import SwarmService
from tests.support.production import write_snapshot


def test_port_access_rotates_with_the_machine() -> None:
    side = PortSpec(name="fuel", face=Face.NORTH)
    top = PortSpec(name="input", face=Face.UP)
    bottom = PortSpec(name="output", face=Face.DOWN)
    m = Machine(id="m", type="t", x=10, y=64, z=10)
    a = port_access(m, side)
    assert (a.stand, a.direction, a.heading) == (Vec3(10, 64, 9), "forward", Heading.SOUTH)
    assert port_access(m, top).stand == Vec3(10, 65, 10) and port_access(m, top).direction == "down"
    assert port_access(m, bottom).stand == Vec3(10, 63, 10) and port_access(m, bottom).direction == "up"
    turned = m.model_copy(update={"rotation": Rotation.CW_90})
    b = port_access(turned, side)
    assert (b.stand, b.heading) == (Vec3(11, 64, 10), Heading.WEST)
    offset = PortSpec(name="x", offset=Vec3(1, 0, 0), face=Face.EAST)
    c = port_access(turned, offset)
    assert c.cell == Vec3(10, 64, 11) and c.stand == Vec3(10, 64, 12) and c.heading == Heading.NORTH


def test_registry_drops_malformed_registrations() -> None:
    reg = ProcessRegistry(
        lambda: [{"id": "a:m", "title": "M", "ports": [{"name": "input"}]}, {"title": "no id"}, 42],
        lambda: [{"id": "a:p", "machine_types": ["a:m"], "skill": "operate_inventory_machine"}],
    )
    assert list(reg.machine_types()) == ["a:m"]
    assert reg.process_type("a:p") is not None and reg.machine_type("a:m") is not None
    assert reg.machine_types()["a:m"].port("input") is not None


async def test_machine_service_rules(vclock: VirtualClock) -> None:
    bus = Bus(vclock)
    reg = ProcessRegistry(
        lambda: [
            {"id": "a:m", "title": "M", "block": "a:m"},
            {"id": "a:t", "title": "T", "kind": "turtle"},
        ]
    )
    svc = MachineService(vclock, bus, None, reg)
    m = await svc.add(type="a:m", x=1, y=2, z=3, swarm_id="s1")
    with pytest.raises(Conflict):
        await svc.add(type="a:m", x=1, y=2, z=3)
    with pytest.raises(ValidationFailed):
        await svc.add(type="a:nope", x=0, y=0, z=0)
    with pytest.raises(ValidationFailed):
        await svc.add(type="a:t", x=0, y=0, z=0)
    other = await svc.add(type="a:m", x=9, y=2, z=3, swarm_id="s1")
    await svc.set_status(other.id, "broken")
    assert svc.ready(["a:m"], "s1", Vec3(9, 2, 3)) == svc.get(m.id)
    assert svc.list(swarm_id="s2") == []
    await svc.remove(m.id)
    assert svc.ready(["a:m"], "s1") is None


async def test_stock_from_containers_and_turtles(vclock: VirtualClock) -> None:
    bus = Bus(vclock)
    fleet = FleetService(vclock, bus)
    swarms = SwarmService(vclock, bus, None, fleet)
    swarm = await swarms.create("s")
    a = await swarms.add_container(x=0, y=64, z=0, owner_swarm_id=swarm.id)
    b = await swarms.add_container(x=2, y=64, z=0, owner_swarm_id=swarm.id)
    await swarms.add_container(x=4, y=64, z=0, owner_swarm_id=swarm.id, role="fuel")
    stock = StockService(vclock, bus, None, swarms, fleet)
    seen: list[str | None] = []
    bus.subscribe_callback("stock.changed", lambda e: seen.append(getattr(e.payload, "container_id", None)))
    await stock.observe_container(a.id, {"minecraft:coal": 10, "minecraft:dirt": 0})
    await stock.observe_container(a.id, {"minecraft:coal": 10})  # unchanged: no event
    await stock.observe_container(b.id, {"minecraft:coal": 30, "minecraft:stick": 2})
    assert seen == [a.id, b.id]
    assert stock.storage(swarm.id) == {"minecraft:coal": 40, "minecraft:stick": 2}
    assert stock.where("minecraft:coal", swarm.id) == [(b.id, 30), (a.id, 10)]
    assert await stock.for_swarm(swarm.id) == {"minecraft:coal": 40, "minecraft:stick": 2}


async def test_state_survives_a_restart_and_plans_use_stock(config: Config, vclock: VirtualClock) -> None:
    write_snapshot(config.data_dir / "content")
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        await services.content.set_active("snap_production")
        swarm = await services.swarms.create("s")
        chest = await services.swarms.add_container(x=0, y=64, z=0, owner_swarm_id=swarm.id)
        await services.stock.observe_container(chest.id, {"minecraft:stick": 64, "minecraft:coal": 2})
        m = await services.machines.add(type="minecraft:furnace", x=5, y=64, z=5, swarm_id=swarm.id)
        assert "minecraft:furnace" in services.planning.available_machine_types(swarm.id)
        plan = await services.planning.plan({"minecraft:torch": 16}, swarm.id)
        assert plan.from_stock == {"minecraft:coal": 2, "minecraft:stick": 4}
        assert plan.raw == {"minecraft:coal": 2}
        assert await services.planning.cheapest(["minecraft:charcoal", "minecraft:coal"], swarm.id) == "minecraft:coal"
        # progression reads stock through the same service
        assert services.progression.stock_provider is not None
        assert (await services.progression.stock_provider(swarm.id))["minecraft:stick"] == 64
    again = await build_services(config, vclock, configure_logging=False)
    async with again.running():
        assert again.machines.get(m.id).type == "minecraft:furnace"
        assert again.stock.container(chest.id) == {"minecraft:stick": 64, "minecraft:coal": 2}
        assert again.content.active_id == "snap_production"
