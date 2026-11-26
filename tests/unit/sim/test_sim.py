from __future__ import annotations

import pytest

from taas.builtin_plugins.advancedperipherals import GeoScanner
from taas.core import BlockPos, Box, Bus, Heading, TurtleCommandFailed, Vec3, VirtualClock
from taas.drivers import RecordingHooks, SimDriver
from taas.sim import (
    Caves,
    Empty,
    Flat,
    FromSections,
    LayeredOres,
    LuaUnsupported,
    SimTurtle,
    SimWorld,
    Stack,
    parse_calls,
    run_chunk,
)
from taas.world import WorldService

ORIGIN = Vec3(0, 64, 0)
N = Vec3(0, 0, -1)


def turtle(world: SimWorld | None = None, **kw: object) -> SimTurtle:
    w = world or SimWorld(Empty())
    return SimTurtle(w, 1, ORIGIN, equipment={"left": "minecraft:diamond_pickaxe"}, **kw)  # pyright: ignore[reportArgumentType]


def test_generators_are_deterministic_and_layered() -> None:
    flat = SimWorld(Flat(ground=64))
    assert flat.name(Vec3(5, 63, 5)) == "minecraft:grass_block"
    assert flat.name(Vec3(5, 61, 5)) == "minecraft:dirt"
    assert flat.name(Vec3(5, 10, 5)) == "minecraft:stone"
    assert flat.name(Vec3(5, -10, 5)) == "minecraft:deepslate"
    assert flat.name(Vec3(5, -64, 5)) == "minecraft:bedrock"
    assert flat.name(Vec3(5, 64, 5)) is None
    a, b = SimWorld(LayeredOres(seed=3)), SimWorld(LayeredOres(seed=3))
    box = Box(Vec3(0, -40, 0), Vec3(47, 40, 47))
    names_a = [a.name(v) for v in box]
    assert names_a == [b.name(v) for v in box]
    ores = {n for n in names_a if n and n.endswith("_ore")}
    assert {"minecraft:coal_ore", "minecraft:iron_ore"} <= ores
    assert any(n and n.startswith("minecraft:deepslate_") and n.endswith("_ore") for n in ores)
    caves = SimWorld(Caves(seed=3))
    assert sum(1 for v in box if caves.name(v) is None and v.y < 50) > 100


def test_dig_needs_a_tool_and_drops() -> None:
    w = SimWorld(Empty())
    t = SimTurtle(w, 1, ORIGIN)
    w.set(ORIGIN + N, "minecraft:iron_ore")
    assert t.call("turtle.dig") == [False, "No tool to dig with"]
    t.equipment["left"] = "minecraft:diamond_shovel"
    assert t.call("turtle.dig") == [False, "Cannot break block with this tool"]
    t.equipment["right"] = "minecraft:diamond_pickaxe"
    assert t.call("turtle.dig") == [True]
    assert t.count_of("minecraft:raw_iron") == 1
    w.set(ORIGIN + N, "minecraft:bedrock")
    assert t.call("turtle.dig") == [False, "Cannot break unbreakable block"]
    w.set(ORIGIN + N, "minecraft:water")
    assert t.call("turtle.dig") == [False, "Nothing to dig here"]
    assert t.call("turtle.forward") == [True]  # liquids don't block


def test_falling_blocks() -> None:
    w = SimWorld(Empty())
    t = turtle(w)
    w.set(ORIGIN + N, "minecraft:stone")
    w.set(ORIGIN + N + Vec3(0, 1, 0), "minecraft:gravel")
    w.set(ORIGIN + N + Vec3(0, 2, 0), "minecraft:sand")
    w.set(ORIGIN + N - Vec3(0, 1, 0), "minecraft:stone")
    assert t.call("turtle.dig") == [True]
    assert w.name(ORIGIN + N) == "minecraft:gravel"
    assert w.name(ORIGIN + N + Vec3(0, 1, 0)) == "minecraft:sand"
    assert w.name(ORIGIN + N + Vec3(0, 2, 0)) is None
    # a placed falling block drops to the ground
    t.give("minecraft:sand", 1, slot=2)
    t.call("turtle.select", (2,))
    w.set(ORIGIN + Vec3(1, -1, 0), "minecraft:stone")
    t.call("turtle.turnRight")
    w.set(ORIGIN + Vec3(1, 0, 0), None)
    assert t.call("turtle.place") == [True]
    assert w.name(ORIGIN + Vec3(1, 0, 0)) == "minecraft:sand"


def test_collisions_and_limits() -> None:
    w = SimWorld(Empty(), max_y=65)
    a = turtle(w)
    b = SimTurtle(w, 2, ORIGIN + N)
    assert a.call("turtle.forward") == [False, "Movement obstructed"]
    assert a.call("turtle.detect") == [True]
    ok, info = a.call("turtle.inspect")
    assert ok and info["name"] == "computercraft:turtle_normal"
    assert a.call("turtle.up") == [True]
    assert a.call("turtle.up") == [False, "Too high to move"]
    b.remove()
    with pytest.raises(ValueError):
        SimTurtle(w, 3, a.pos)


def test_inventory_stacking_and_containers() -> None:
    w = SimWorld(Empty())
    t = turtle(w)
    assert t.give("minecraft:cobblestone", 100) == 0
    assert [s.count if s else 0 for s in t.slots[:3]] == [64, 36, 0]
    assert t.give("minecraft:bucket", 20) == 0
    assert t.slots[2] == Stack("minecraft:bucket", 16)
    w.set(ORIGIN + N, "minecraft:chest")
    assert t.call("turtle.drop", (10,)) == [True]
    assert w.container(ORIGIN + N)[0] == Stack("minecraft:cobblestone", 10)  # pyright: ignore[reportOptionalSubscript]
    assert t.call("peripheral.getType", ("front",)) == ["minecraft:chest"]
    assert t.call("peripheral.call", ("front", "size")) == [27]
    assert t.call("peripheral.call", ("front", "list")) == [{1: {"name": "minecraft:cobblestone", "count": 10}}]
    t.call("turtle.select", (5,))
    assert t.call("turtle.suck", (4,)) == [True]
    assert t.slots[4] == Stack("minecraft:cobblestone", 4)
    # digging a container spills its contents
    assert t.call("turtle.dig") == [True]
    assert w.ground_items[ORIGIN + N][0] == Stack("minecraft:cobblestone", 6)
    assert t.call("turtle.suck") == [True]
    assert t.call("turtle.suck") == [False, "No items to take"]


def test_equip_refuel_craft() -> None:
    t = turtle()
    t.give("minecraft:dirt", 1, slot=1)
    assert t.call("turtle.equipRight") == [False, "Not a valid upgrade"]
    t.slots[0] = Stack("minecraft:crafting_table", 1)
    assert t.call("turtle.equipRight") == [True]
    assert t.call("turtle.getEquippedRight") == [{"name": "minecraft:crafting_table", "count": 1}]
    assert t.call("turtle.craft") == [False, "No matching recipes"]
    t.call("turtle.equipRight")  # unequip back into the inventory
    assert t.count_of("minecraft:crafting_table") == 1
    from taas.sim import SimLuaError

    with pytest.raises(SimLuaError):
        t.call("turtle.craft")
    t.slots[1] = Stack("minecraft:lava_bucket", 1)
    t.call("turtle.select", (2,))
    t.fuel = 0
    assert t.call("turtle.refuel") == [True]
    assert t.fuel == 1000 and t.count_of("minecraft:bucket") == 1
    t.fuel = "unlimited"
    assert t.call("turtle.getFuelLimit") == ["unlimited"]
    assert t.call("turtle.forward") == [True] and t.fuel == "unlimited"


def test_geo_scanner_peripheral() -> None:
    w = SimWorld(Empty())
    now = [0]
    t = SimTurtle(w, 1, ORIGIN, equipment={"right": "advancedperipherals:geo_scanner"}, clock_ms=lambda: now[0])
    w.set(ORIGIN + Vec3(1, -2, 0), "minecraft:diamond_ore")
    assert t.call("taas.peripherals") == [{"right": "geo_scanner"}]
    (found,) = t.call("peripheral.call", ("right", "scanBlocks", 4))
    assert found == [{"name": "minecraft:diamond_ore", "x": 1, "y": -2, "z": 0, "tags": found[0]["tags"], "state": {}}]
    assert "c:ores" in found[0]["tags"]
    assert t.call("peripheral.call", ("right", "scanBlocks", 4))[0] is None  # cooldown
    now[0] = 5000
    assert t.call("peripheral.call", ("right", "cost", 12)) == [3]
    t.fuel = 1
    assert t.call("peripheral.call", ("right", "scanBlocks", 12))[0] is None  # not enough fuel
    assert t.call("peripheral.call", ("right", "scanBlocks", 99)) == [None, "Radius exceeds max value"]


def test_lua_whitelist() -> None:
    t = turtle()
    assert run_chunk("return 1, 'a\\n', nil, true", t.call) == [1, "a\n", None, True]
    assert run_chunk("turtle.turnLeft(); return turtle.getFuelLevel()", t.call) == [1000]
    assert t.heading == Heading.WEST
    assert run_chunk("return turtle.select(2), turtle.getSelectedSlot()", t.call) == [True, 2]
    assert parse_calls("turtle.forward()\nturtle.dig('left') -- go") == [
        ("turtle.forward", ()),
        ("turtle.dig", ("left",)),
    ]
    for bad in ("local x = 1", "for i=1,2 do end", "return turtle.select(turtle.getSelectedSlot())", "x()()"):
        with pytest.raises(LuaUnsupported):
            run_chunk(bad, t.call)


async def test_sim_driver_timing_and_escape_hatches(vclock: VirtualClock) -> None:
    w = SimWorld(Empty())
    hooks = RecordingHooks()
    d = SimDriver(turtle(w), clock=vclock, hooks=hooks)
    t0 = vclock.now_ms()
    await d.forward()
    assert vclock.now_ms() - t0 == (2 + 8) * 50
    t1 = vclock.now_ms()
    async with d.pipeline() as p:
        await p.forward()
        await p.forward()
    assert vclock.now_ms() - t1 == (2 + 16) * 50  # one round trip for both
    assert await d.exec("return turtle.getFuelLevel()") == [997]
    with pytest.raises(TurtleCommandFailed) as e:
        await d.exec("local x = 1")
    assert e.value.code == "sim_unsupported"
    with pytest.raises(TurtleCommandFailed) as e2:
        await d.exec("turtle.select(99)")
    assert e2.value.code == "runtime"
    r = await d.batch(["turtle.forward()", "return turtle.select(40)", "turtle.back()"])
    assert not r.ok and r.completed == 2 and r.steps is not None and not r.steps[1].ok
    assert d.pose is not None and d.pose.z == -4


async def test_geo_scan_through_driver_reaches_world_model(vclock: VirtualClock) -> None:
    w = SimWorld(LayeredOres(seed=5))
    t = SimTurtle(w, 1, Vec3(0, 20, 0), equipment={"right": "advancedperipherals:geo_scanner"})
    world = WorldService(vclock, Bus(vclock))
    from taas.app import ServiceHooks  # the production wiring

    class Hooks(RecordingHooks):
        def observe_scan(self, scan):  # pyright: ignore[reportIncompatibleMethodOverride, reportMissingParameterType]
            world.observe_scan(scan)

    _ = ServiceHooks
    d = SimDriver(t, clock=vclock, hooks=Hooks(), peripheral_types=lambda: {"geo_scanner": GeoScanner})
    scanner = await d.find("geo_scanner")
    assert isinstance(scanner, GeoScanner)
    await scanner.scan(6)
    box = Box(Vec3(-6, 14, -6), Vec3(6, 26, 6))
    for v in box:
        if v == Vec3(0, 20, 0):
            continue
        assert world.cell(BlockPos("minecraft:overworld", v.x, v.y, v.z)).name == w.name(v), v


async def test_world_copy_seeds_a_sim_world(vclock: VirtualClock) -> None:
    world = WorldService(vclock, Bus(vclock))
    world.set_block(BlockPos("minecraft:overworld", 3, 70, 3), "minecraft:diamond_block", source=_inspect())
    copy = await world.copy_region("minecraft:overworld", Box(Vec3(0, 64, 0), Vec3(15, 79, 15)))
    sim = SimWorld(FromSections(copy, Flat(ground=64)))
    assert sim.name(Vec3(3, 70, 3)) == "minecraft:diamond_block"
    assert sim.name(Vec3(3, 71, 3)) is None
    assert sim.name(Vec3(3, 58, 3)) == "minecraft:stone"


def _inspect():
    from taas.world import Source

    return Source.INSPECT


async def test_scenario_budget_and_stats(vclock: VirtualClock) -> None:
    from taas.sim import Scenario

    sc = Scenario(SimWorld(Flat(ground=64)), vclock)
    t = sc.spawn(1, Vec3(0, 64, 0), fuel=100, items={"minecraft:coal": 3})
    d = SimDriver(t, clock=vclock)

    async def walk() -> None:
        for _ in range(5):
            await d.forward()

    await sc.run(walk(), timeout_s=10)
    assert sc.stats()[0].moves == 5 and sc.stats()[0].fuel_used == 5
    assert t.count_of("minecraft:coal") == 3
    with pytest.raises(TimeoutError):
        await sc.run_until(lambda: False, timeout_s=3)
