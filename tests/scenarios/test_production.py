"""Scenarios: production goals end to end in the simulator (P9): plan, mine, craft, smelt, store."""

from __future__ import annotations

from typing import Any

from taas.app import Services, build_services
from taas.core import Box, Config, Heading, Vec3, VirtualClock
from taas.drivers import install_content
from taas.sim import Flat, Scenario, SimWorld
from taas.swarms import Swarm
from taas.tasks import Goal
from tests.support.production import ITEM_TAGS, RECIPES, SNAP_ID, write_snapshot
from tests.support.simswarm import add_chest, attach, chest_items
from tests.support.worldhooks import reveal

PICKAXE = "minecraft:diamond_pickaxe"
CRAFTING_TABLE = "minecraft:crafting_table"


async def setup(config: Config, vclock: VirtualClock) -> tuple[Services, SimWorld, Scenario]:
    write_snapshot(config.data_dir / "content")
    services = await build_services(config, vclock, configure_logging=False)
    sim = SimWorld(Flat(ground=64))
    install_content(sim, RECIPES, ITEM_TAGS)
    return services, sim, Scenario(sim, vclock)


async def storage_swarm(services: Services, sim: SimWorld) -> tuple[Swarm, Vec3]:
    await services.content.set_active(SNAP_ID)
    swarm = await services.swarms.create("makers")
    swarm = await services.swarms.update(swarm.id, policies={"drop_junk": True})
    at = Vec3(-3, 64, 0)
    chest = await add_chest(services, sim, at, owner=swarm)
    swarm = await services.swarms.update(swarm.id, storage=[chest.id])
    return swarm, at


async def run(services: Services, sc: Scenario, goal: Goal, *, timeout_s: float) -> float:
    await services.tasks.commit(goal.id)
    try:
        return await sc.run_until(
            lambda: services.tasks.goal(goal.id).status in ("done", "failed"), timeout_s=timeout_s, poll_s=5
        )
    except TimeoutError:
        return timeout_s  # the status assertion that follows lists the stuck tasks


def stuck(services: Services, goal: Goal) -> list[tuple[str, str, Any]]:
    return [
        (t.title, t.status, t.error) for t in services.tasks.graph(goal.graph_id).tasks.values() if t.status != "done"
    ]


async def test_obtain_16_torches_from_scratch(config: Config, vclock: VirtualClock) -> None:
    services, sim, sc = await setup(config, vclock)
    async with services.running():
        swarm, chest = await storage_swarm(services, sim)
        for v in (Vec3(4, 61, 2), Vec3(5, 61, 2), Vec3(5, 60, 2), Vec3(6, 60, 3), Vec3(4, 60, 3)):
            sim.set(v, "minecraft:coal_ore")
        for y in (64, 65, 66):
            sim.set(Vec3(7, y, -4), "minecraft:oak_log")
        reveal(services.world, sim, Box.of(Vec3(-6, 58, -8), Vec3(10, 68, 8)))
        sc.spawn(1, Vec3(0, 64, 0), Heading.NORTH, equipment={"left": PICKAXE, "right": CRAFTING_TABLE})
        await attach(services, sc, 1, swarm)
        assert {"can_dig", "can_craft"} <= set(services.fleet.get(1).capabilities)

        goal = await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:torch": 16}})
        tasks = services.tasks.graph(goal.graph_id).tasks.values()
        assert sorted(t.skill for t in tasks) == sorted(
            [
                "mine_resource",
                "unload",
                "mine_resource",
                "unload",
                "craft_in_turtle",
                "craft_in_turtle",
                "craft_in_turtle",
            ]
        )
        mines = {t.params["block"]: t.params["count"] for t in tasks if t.skill == "mine_resource"}
        assert mines == {"minecraft:coal_ore": 4, "minecraft:oak_log": 1}

        took = await run(services, sc, goal, timeout_s=4 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck(services, goal)
        stored = chest_items(sim, chest)
        assert stored.get("minecraft:torch") == 16
        assert stored.get("minecraft:oak_planks") == 2  # one log makes 4 planks; sticks need 2
        assert services.stock.storage(swarm.id)["minecraft:torch"] == 16  # the stock service saw it
        assert took < 3600


async def test_obtain_32_iron_ingots_with_a_furnace(config: Config, vclock: VirtualClock) -> None:
    services, sim, sc = await setup(config, vclock)
    async with services.running():
        swarm, chest = await storage_swarm(services, sim)
        ore = Box.of(Vec3(6, 58, 1), Vec3(9, 59, 4))
        for v in ore:
            sim.set(v, "minecraft:iron_ore")
        for v in (Vec3(3, 60, -3), Vec3(3, 60, -2), Vec3(4, 60, -3), Vec3(4, 60, -2)):
            sim.set(v, "minecraft:coal_ore")
        furnace = Vec3(2, 65, 5)
        sim.set(furnace, "minecraft:furnace")
        reveal(services.world, sim, Box.of(Vec3(-6, 56, -8), Vec3(12, 68, 10)))
        m = await services.machines.add(
            type="minecraft:furnace", x=furnace.x, y=furnace.y, z=furnace.z, swarm_id=swarm.id
        )
        sc.spawn(1, Vec3(0, 64, 0), Heading.NORTH, equipment={"left": PICKAXE})
        await attach(services, sc, 1, swarm)

        goal = await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:iron_ingot": 32}})
        tasks = list(services.tasks.graph(goal.graph_id).tasks.values())
        smelt = next(t for t in tasks if t.skill == "operate_furnace_like")
        assert smelt.params["batches"] == 32 and smelt.params["fuel"] == "minecraft:coal"
        mines = {t.params["block"]: t.params["count"] for t in tasks if t.skill == "mine_resource"}
        assert mines == {"minecraft:iron_ore": 32, "minecraft:coal_ore": 4}

        await run(services, sc, goal, timeout_s=6 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck(services, goal)
        assert chest_items(sim, chest).get("minecraft:iron_ingot") == 32
        assert services.machines.get(m.id).status == "ready"
        assert smelt.id in services.tasks.graph(goal.graph_id).tasks
        result = services.tasks.graph(goal.graph_id).tasks[smelt.id].result
        assert result["made"] == {"minecraft:iron_ingot": 32} and result["machine_id"] == m.id


async def test_a_missing_furnace_is_crafted_and_placed(config: Config, vclock: VirtualClock) -> None:
    services, sim, sc = await setup(config, vclock)
    async with services.running():
        swarm, chest = await storage_swarm(services, sim)
        for v in Box.of(Vec3(6, 60, 1), Vec3(7, 60, 4)):
            sim.set(v, "minecraft:iron_ore")
        sim.set(Vec3(3, 61, -3), "minecraft:coal_ore")
        reveal(services.world, sim, Box.of(Vec3(-10, 56, -8), Vec3(12, 70, 10)))
        sc.spawn(1, Vec3(0, 64, 0), Heading.NORTH, equipment={"left": PICKAXE, "right": CRAFTING_TABLE})
        await attach(services, sc, 1, swarm)

        goal = await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:iron_ingot": 8}})
        graph = services.tasks.graph(goal.graph_id)
        by_skill = {t.skill: t for t in graph.tasks.values()}
        assert {"place_machine", "operate_furnace_like", "craft_in_turtle"} <= set(by_skill)
        place, smelt = by_skill["place_machine"], by_skill["operate_furnace_like"]
        assert place.params["machine_type"] == "minecraft:furnace" and place.params["x"] is None
        assert place.id in smelt.depends_on and by_skill["craft_in_turtle"].id in place.depends_on

        await run(services, sc, goal, timeout_s=6 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck(services, goal)
        assert chest_items(sim, chest).get("minecraft:iron_ingot") == 8
        [furnace] = services.machines.list(swarm_id=swarm.id)
        assert furnace.type == "minecraft:furnace" and furnace.status == "ready"
        assert sim.name(furnace.vec) == "minecraft:furnace"
        assert furnace.vec.manhattan(chest) <= 2 * 6 + 1  # near the storage
