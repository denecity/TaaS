"""The whole chain: emulated firmware → gateway → RealDriver → hooks → world model, registry and fleet."""

from __future__ import annotations

from taas.app import build_services
from taas.core import BlockPos, Config, VirtualClock
from taas.world import Source
from tests.support.emulated import EmulatedTurtle


async def test_driver_observations_reach_world_registry_and_fleet(config: Config, vclock: VirtualClock) -> None:
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        t = EmulatedTurtle(services.gateway, vclock, computer_id=3, pose=(0, 64, 0, 0))
        t.block(0, 64, -2, "minecraft:iron_ore")
        t.world.slots[1] = t.fw.lua_table({"name": "minecraft:cobblestone", "count": 4})
        async with t.running():
            await t.wait_online()
            d = services.driver(3)
            assert (await d.forward()).ok
            assert (await d.inspect()).ok
            await d.inventory()
            ore = services.world.cell(BlockPos("minecraft:overworld", 0, 64, -2))
            assert ore.name == "minecraft:iron_ore" and ore.source == Source.INSPECT
            assert services.world.cell(BlockPos("minecraft:overworld", 0, 64, 0)).source == Source.INFERRED
            assert services.registry.require("block", "minecraft:iron_ore").category == "valuable"
            assert services.registry.require("item", "minecraft:cobblestone").category == "junk"
            rec = services.fleet.get(3)
            assert rec.pose is not None and rec.pose.z == -1
            assert rec.count_of("minecraft:cobblestone") == 4
