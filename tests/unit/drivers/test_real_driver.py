"""RealDriver against the real firmware in the emulator (through the gateway)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from taas.builtin_plugins.advancedperipherals import GeoScanner
from taas.core import Bus, Heading, NeedsHelp, TurtleCommandFailed, VirtualClock
from taas.drivers import RealDriver, RecordingHooks
from taas.gateway import GatewayService
from tests.support.emulated import EmulatedTurtle


@pytest.fixture
async def gateway(vclock: VirtualClock) -> AsyncIterator[GatewayService]:
    gw = GatewayService(vclock, Bus(vclock))
    await gw.start()
    yield gw
    await gw.stop()


@pytest.fixture
async def turtle(gateway: GatewayService, vclock: VirtualClock) -> AsyncIterator[EmulatedTurtle]:
    t = EmulatedTurtle(gateway, vclock, computer_id=2, pose=(10, 64, 10, 0))
    async with t.running():
        yield t


@pytest.fixture
def hooks() -> RecordingHooks:
    return RecordingHooks()


@pytest.fixture
def driver(gateway: GatewayService, vclock: VirtualClock, hooks: RecordingHooks, turtle: EmulatedTurtle) -> RealDriver:
    return RealDriver(2, gateway, clock=vclock, hooks=hooks, peripheral_types=lambda: {"geo_scanner": GeoScanner})


def cells(hooks: RecordingHooks) -> dict[tuple[int, int, int], Any]:
    return {(o.pos.x, o.pos.y, o.pos.z): (o.block, o.source) for o in hooks.observations}


async def test_movement_and_observations(driver: RealDriver, hooks: RecordingHooks, turtle: EmulatedTurtle) -> None:
    assert (await driver.forward()).ok
    assert driver.pose is not None and (driver.pose.x, driver.pose.z) == (10, 9)
    turtle.block(10, 64, 8)
    blocked = await driver.forward()
    assert not blocked.ok and blocked.reason == "Movement obstructed"
    seen = cells(hooks)
    assert seen[(10, 64, 10)] == (None, "inferred")
    assert seen[(10, 64, 9)] == (None, "inferred")
    insp = await driver.inspect()
    assert insp.ok and insp.block is not None and insp.block.name == "minecraft:stone"
    assert "minecraft:mineable/pickaxe" in insp.block.tags
    assert cells(hooks)[(10, 64, 8)] == ("minecraft:stone", "inspect")
    assert (await driver.dig()).ok
    assert cells(hooks)[(10, 64, 8)] == (None, "inferred")
    assert not await driver.detect()
    up = await driver.inspect_up()
    assert not up.ok and up.reason == "No block to inspect"


async def test_face_and_turns(driver: RealDriver) -> None:
    await driver.face(Heading.WEST)
    assert driver.pose is not None and driver.pose.heading == Heading.WEST
    await driver.face(Heading.EAST)
    assert driver.pose is not None and driver.pose.heading == Heading.EAST


async def test_face_needs_pose(gateway: GatewayService, vclock: VirtualClock) -> None:
    t = EmulatedTurtle(gateway, vclock, computer_id=8, pose=None)
    async with t.running():
        d = RealDriver(8, gateway, clock=vclock)
        with pytest.raises(NeedsHelp):
            await d.face(1)


async def test_inventory_select_place(driver: RealDriver, hooks: RecordingHooks, turtle: EmulatedTurtle) -> None:
    turtle.world.slots[3] = turtle.fw.lua_table({"name": "minecraft:cobblestone", "count": 10})
    inv = await driver.inventory()
    assert inv[2] is not None and inv[2].name == "minecraft:cobblestone" and inv[2].count == 10
    assert {i.name for i in hooks.items} == {"minecraft:cobblestone"}
    assert await driver.select(3)
    assert driver.selected_slot == 3
    assert (await driver.place()).ok
    placed = [o for o in hooks.observations if o.source == "placed"]
    assert placed[-1].item == "minecraft:cobblestone"
    assert (placed[-1].pos.x, placed[-1].pos.z) == (10, 9)
    assert await driver.get_item_count(3) == 9
    detail = await driver.get_item_detail(3, detailed=True)
    assert detail is not None and detail.max_count == 64
    assert (await driver.drop(4)).ok
    assert await driver.get_item_count() == 5
    assert await driver.transfer_to(1, 2)
    assert await driver.get_item_count(1) == 2


async def test_fuel_and_refuel(driver: RealDriver, turtle: EmulatedTurtle) -> None:
    assert await driver.get_fuel_level() == 1000
    turtle.world.slots[1] = turtle.fw.lua_table({"name": "minecraft:coal", "count": 2})
    await driver.select(1)
    assert (await driver.refuel(1)).ok
    assert driver.fuel == 1080
    assert not (await driver.refuel()).ok or await driver.get_fuel_level() == 1160


async def test_pipeline_batches_and_stops(driver: RealDriver, turtle: EmulatedTurtle) -> None:
    turtle.block(10, 64, 7)
    trips = driver.round_trips
    async with driver.pipeline(max_steps=8) as p:
        await p.forward()
        await p.forward()
        await p.forward()  # blocked at z=7
        await p.turn_left()
    assert driver.round_trips == trips + 1
    assert [r.ok for r in p.results] == [True, True, False, False]
    assert p.results[2].reason == "Movement obstructed"
    assert p.results[3].reason is not None and p.results[3].reason.startswith("skipped")
    assert driver.pose is not None and driver.pose.z == 8 and driver.pose.heading == 0


async def test_pipeline_rejects_queries(driver: RealDriver) -> None:
    async with driver.pipeline() as p:
        with pytest.raises(ValueError):
            await p.add("turtle.detect")


async def test_exec_escape_hatch_and_errors(driver: RealDriver) -> None:
    assert await driver.exec("return 1, nil, 'x'") == [1, None, "x"]
    with pytest.raises(TurtleCommandFailed) as exc:
        await driver.exec("error('bad')")
    assert exc.value.code == "runtime"
    with pytest.raises(ValueError):
        await driver.select(17)
    with pytest.raises(TurtleCommandFailed) as exc2:
        await driver.call("turtle.select", 17)
    assert exc2.value.code == "lua_error"
    r = await driver.batch(["1", "2"])
    assert r.ok and r.completed == 2


async def test_peripherals_and_geo_scan(driver: RealDriver, hooks: RecordingHooks, turtle: EmulatedTurtle) -> None:
    turtle.fw.lua.execute(
        """
        local H = ...
        H.peripherals.right = { type = "geo_scanner", methods = {
          scanBlocks = function(r)
            if r > 8 then return nil, "radius too big" end
            return {
              { name = "minecraft:iron_ore", x = 1, y = -2, z = 0, tags = {"c:ores"}, state = {} },
              { name = "minecraft:stone", x = 0, y = -1, z = 0, tags = {}, state = {lit = false} },
            }
          end,
          getFuelLevel = function() return 42 end,
        } }
        """,
        turtle.H,
    )
    assert await driver.peripherals() == {"right": "geo_scanner"}
    scanner = await driver.find("geo_scanner")
    assert isinstance(scanner, GeoScanner)
    found = await scanner.scan(4)
    assert [b.name for b in found] == ["minecraft:iron_ore", "minecraft:stone"]
    scan = hooks.scans[-1]
    assert (scan.origin.x, scan.origin.y, scan.origin.z, scan.radius) == (10, 64, 10, 4)
    ore = scan.blocks[0]
    assert (ore.pos.x, ore.pos.y, ore.pos.z, ore.source, ore.tags) == (11, 62, 10, "geo_scan", ("c:ores",))
    assert scan.blocks[1].state == {"lit": "false"}
    with pytest.raises(TurtleCommandFailed):
        await scanner.scan(16)
    assert await scanner.fuel_level() == 42
    assert await scanner.cost(4) is None
    proxy = driver.peripheral("right")
    assert await proxy.type() == "geo_scanner"
    assert await proxy.methods() == ["getFuelLevel", "scanBlocks"]
    with pytest.raises(TurtleCommandFailed):
        await driver.peripheral("left").call("anything")


async def test_gps_fix_without_gps(driver: RealDriver) -> None:
    assert await driver.gps_fix() is None
