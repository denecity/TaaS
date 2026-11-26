"""Driver behaviour that must be identical for the simulator and the real firmware (ARCHITECTURE 15.1)."""

from __future__ import annotations

from typing import Any

import pytest

from taas.core import Heading, TurtleCommandFailed, Vec3
from tests.conformance.conftest import START, Rig

NORTH = Vec3(0, 0, -1)


def cells(rig: Rig) -> dict[tuple[int, int, int], tuple[str | None, str]]:
    return {(o.pos.x, o.pos.y, o.pos.z): (o.block, o.source) for o in rig.hooks.observations}


def pos(rig: Rig) -> tuple[int, int, int, int]:
    p = rig.driver.pose
    assert p is not None
    return (p.x, p.y, p.z, p.heading)


async def test_movement(rig: Rig) -> None:
    d = rig.driver
    assert (await d.forward()).ok
    assert (await d.up()).ok
    assert (await d.turn_right()).ok
    assert (await d.back()).ok
    assert (await d.down()).ok
    assert pos(rig) == (-1, 64, -1, int(Heading.EAST))
    await d.face(Heading.SOUTH)
    assert pos(rig)[3] == int(Heading.SOUTH)
    assert d.pose is not None and d.pose.source == "dead_reckoning" and d.pose.moves_since_fix == 6


async def test_blocked_and_out_of_fuel(rig: Rig) -> None:
    rig.set_block(START + NORTH, "minecraft:cobblestone")
    r = await rig.driver.forward()
    assert not r.ok and r.reason == "Movement obstructed"
    assert pos(rig)[:3] == START.t()
    rig.set_fuel(0)
    r = await rig.driver.up()
    assert not r.ok and r.reason == "Out of fuel"


async def test_dig_inspect_detect(rig: Rig) -> None:
    d = rig.driver
    target = START + NORTH
    rig.set_block(target, "minecraft:cobblestone")
    assert await d.detect()
    insp = await d.inspect()
    assert insp.ok and insp.block is not None and insp.block.name == "minecraft:cobblestone"
    assert cells(rig)[target.t()] == ("minecraft:cobblestone", "inspect")
    assert (await d.dig()).ok
    assert rig.block_at(target) is None
    assert rig.count_in(1) == 1
    assert cells(rig)[target.t()] == (None, "inferred")
    r = await d.dig()
    assert not r.ok and r.reason == "Nothing to dig here"
    assert not await d.detect()
    up = await d.inspect_up()
    assert not up.ok and up.reason == "No block to inspect"


async def test_place_and_inventory(rig: Rig) -> None:
    d = rig.driver
    rig.give(2, "minecraft:dirt", 3)
    inv = await d.inventory()
    assert inv[1] is not None and (inv[1].name, inv[1].count) == ("minecraft:dirt", 3)
    assert await d.get_item_count(2) == 3
    assert await d.get_item_space(2) == 61
    assert await d.select(2)
    assert (await d.place()).ok
    assert rig.block_at(START + NORTH) == "minecraft:dirt"
    assert rig.count_in(2) == 2
    placed = [o for o in rig.hooks.observations if o.source == "placed"]
    assert placed[-1].item == "minecraft:dirt"
    r = await d.place()
    assert not r.ok and r.reason == "Cannot place block here"
    assert await d.transfer_to(5, 1)
    assert rig.count_in(5) == 1 and rig.count_in(2) == 1
    assert (await d.drop()).ok
    assert rig.count_in(2) == 0
    r = await d.place_up()
    assert not r.ok and r.reason == "No items to place"
    detail = await d.get_item_detail(5, detailed=True)
    assert detail is not None and detail.name == "minecraft:dirt" and detail.max_count == 64


async def test_refuel(rig: Rig) -> None:
    rig.set_fuel(10)
    rig.give(1, "minecraft:coal", 2)
    assert (await rig.driver.refuel(1)).ok
    assert await rig.driver.get_fuel_level() == 90
    rig.give(3, "minecraft:dirt", 1)
    await rig.driver.select(3)
    r = await rig.driver.refuel()
    assert not r.ok and r.reason == "Items not combustible"


async def test_pipeline_stops_at_failure(rig: Rig) -> None:
    rig.set_block(START + NORTH.scale(3), "minecraft:cobblestone")
    trips = rig.driver.round_trips
    async with rig.driver.pipeline(max_steps=8) as p:
        for _ in range(3):
            await p.forward()
        await p.turn_left()
    assert rig.driver.round_trips == trips + 1
    assert [r.ok for r in p.results] == [True, True, False, False]
    assert pos(rig) == (0, 64, -2, 0)
    seen: Any = cells(rig)
    assert seen[(0, 64, -2)] == (None, "inferred")


async def test_select_out_of_range_is_a_lua_error(rig: Rig) -> None:
    with pytest.raises(TurtleCommandFailed) as e:
        await rig.driver.call("turtle.select", 17)
    assert e.value.code == "lua_error"
