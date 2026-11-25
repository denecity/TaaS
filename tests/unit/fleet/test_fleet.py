"""FleetService against emulated turtles through the gateway."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from taas.builtin_plugins.advancedperipherals import ap_capabilities
from taas.builtin_plugins.computercraft import turtle_capabilities
from taas.core import Bus, VirtualClock
from taas.db import Database, migrate
from taas.db.repositories import Repositories
from taas.fleet import FleetService, HealthThresholds, TurtleRecord, TurtleUpdate
from taas.gateway import GatewayService
from tests.support.emulated import EmulatedTurtle


@pytest.fixture
async def repos(tmp_path: Path, vclock: VirtualClock) -> AsyncIterator[Repositories]:
    db = Database(tmp_path / "t.sqlite", vclock)
    await db.open()
    await migrate(db)
    yield Repositories(db)
    await db.close()


@pytest.fixture
async def stack(vclock: VirtualClock, repos: Repositories) -> AsyncIterator[tuple[GatewayService, FleetService, Bus]]:
    bus = Bus(vclock)
    gw = GatewayService(vclock, bus)
    fleet = FleetService(vclock, bus, repos, gw, probes=lambda: (turtle_capabilities, ap_capabilities))
    await gw.start()
    await fleet.start()
    yield gw, fleet, bus
    await fleet.stop()
    await gw.stop()


def equip(t: EmulatedTurtle, left: str | None = None, right: str | None = None) -> None:
    t.world.equipment.left = left
    t.world.equipment.right = right


async def settle(vclock: VirtualClock, s: float = 3) -> None:
    await vclock.sleep(s)


async def test_refresh_on_connect(stack: Any, vclock: VirtualClock) -> None:
    gw, fleet, _ = stack
    t = EmulatedTurtle(gw, vclock, computer_id=4, label="digger", pose=(1, 70, 2, 1))
    equip(t, left="minecraft:diamond_pickaxe", right="advancedperipherals:geo_scanner")
    t.world.slots[2] = t.fw.lua_table({"name": "minecraft:coal", "count": 5})
    async with t.running():
        await t.wait_online()
        await settle(vclock)
        rec: TurtleRecord = fleet.get(4)
        assert rec.online and rec.status == "idle" and rec.label == "digger"
        assert rec.firmware == "2.0.0"
        assert rec.pose is not None and (rec.pose.x, rec.pose.y, rec.pose.z, rec.pose.heading) == (1, 70, 2, 1)
        assert rec.fuel == 1000 and rec.fuel_limit == 100000
        assert rec.count_of("minecraft:coal") == 5
        assert rec.equipment == {"left": "minecraft:diamond_pickaxe", "right": "advancedperipherals:geo_scanner"}
        assert {"can_dig", "geo_scan"} <= set(rec.capabilities)
        assert not rec.has_flag("no_tool") and not rec.has_flag("offline")
        assert fleet.online_count() == 1
    await settle(vclock, 1)
    assert not fleet.get(4).online and fleet.get(4).status == "offline"
    assert fleet.get(4).has_flag("offline")


async def test_health_flags(stack: Any, vclock: VirtualClock) -> None:
    gw, fleet, bus = stack
    seen: list[Any] = []
    bus.subscribe_callback("turtle.health", lambda env: seen.append(env.payload))
    t = EmulatedTurtle(gw, vclock, computer_id=5, pose=None)
    t.world.fuel = 50
    for slot in range(1, 17):
        t.world.slots[slot] = t.fw.lua_table({"name": "minecraft:dirt", "count": 64})
    async with t.running():
        await t.wait_online()
        await settle(vclock)
        rec = fleet.get(5)
        kinds = {f.kind for f in rec.health}
        assert {"low_fuel", "inventory_full", "no_tool", "pose_unknown"} <= kinds
        assert seen and seen[-1].turtle_id == 5
        fleet.flag(5, "pose_mismatch", "GPS disagrees")
        await settle(vclock, 6)
        assert fleet.get(5).has_flag("pose_mismatch")
        fleet.clear_flag(5, "pose_mismatch")
        assert not fleet.get(5).has_flag("pose_mismatch")


async def test_stuck_and_progress(vclock: VirtualClock) -> None:
    fleet = FleetService(vclock, Bus(vclock), thresholds=lambda _s: HealthThresholds(stuck_s=10))
    rec = fleet.ensure(9)
    rec.online = True
    fleet.set_status(9, "busy", "task_1")
    assert rec.current_task_id == "task_1"
    await vclock.sleep(11)
    fleet.apply(9, TurtleUpdate(fuel=5000))
    assert fleet.get(9).has_flag("stuck")
    fleet.note_progress(9)
    assert not fleet.get(9).has_flag("stuck")
    fleet.set_swarm(9, "swarm_a")
    assert [r.id for r in fleet.in_swarm("swarm_a")] == [9]


async def test_inventory_events_refresh_debounced(stack: Any, vclock: VirtualClock) -> None:
    gw, fleet, _ = stack
    t = EmulatedTurtle(gw, vclock, computer_id=6)
    async with t.running():
        await t.wait_online()
        await settle(vclock)
        assert fleet.get(6).count_of("minecraft:cobblestone") == 0
        t.world.slots[1] = t.fw.lua_table({"name": "minecraft:cobblestone", "count": 3})
        for _ in range(5):
            t.queue_event("turtle_inventory")
        await settle(vclock)
        assert fleet.get(6).count_of("minecraft:cobblestone") == 3


async def test_persistence(vclock: VirtualClock, repos: Repositories) -> None:
    bus = Bus(vclock)
    fleet = FleetService(vclock, bus, repos)
    await fleet.start()
    fleet.ensure(11)
    fleet.set_swarm(11, "swarm_b")
    await fleet.stop()
    again = FleetService(vclock, Bus(vclock), repos)
    await again.start()
    rec = again.get(11)
    assert rec.swarm_id == "swarm_b" and not rec.online and rec.status == "offline"
    await again.stop()


def test_capability_probes() -> None:
    caps = set(
        turtle_capabilities(
            {"left": "minecraft:iron_axe", "right": "computercraft:wireless_modem_advanced"}, {"back": "workbench"}
        )
    )
    assert caps == {"can_chop", "wireless_modem", "gps", "can_craft"}
    assert set(ap_capabilities({"left": "advancedperipherals:end_automata_core"}, {"top": "block_reader"})) == {
        "warp",
        "block_reader",
    }
