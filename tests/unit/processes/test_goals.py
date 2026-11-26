"""Production goals: `obtain_items` validation and graph shape, `pursue_node`, manual processes (P9)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from taas.app import Services, build_services
from taas.core import Box, Config, Heading, ValidationFailed, Vec3, VirtualClock
from taas.drivers import install_content
from taas.sim import Flat, Scenario, SimWorld
from taas.sim.world import Stack
from taas.swarms import Swarm
from tests.support.production import ITEM_TAGS, RECIPES, SNAP_ID, write_snapshot
from tests.support.simswarm import add_chest, attach
from tests.support.worldhooks import reveal


@pytest.fixture
async def services(config: Config, vclock: VirtualClock) -> AsyncIterator[Services]:
    write_snapshot(config.data_dir / "content")
    svc = await build_services(config, vclock, configure_logging=False)
    async with svc.running():
        await svc.content.set_active(SNAP_ID)
        yield svc


async def swarm_with_storage(services: Services, sim: SimWorld | None = None) -> tuple[Swarm, str]:
    swarm = await services.swarms.create("s")
    if sim is not None:
        chest = await add_chest(services, sim, Vec3(-3, 64, 0), owner=swarm)
    else:
        chest = await services.swarms.add_container(x=-3, y=64, z=0, owner_swarm_id=swarm.id)
    await services.swarms.update(swarm.id, storage=[chest.id])
    return swarm, chest.id


def skills(services: Services, graph_id: str) -> list[str]:
    return [t.skill for t in services.tasks.graph(graph_id).tasks.values()]


async def test_obtain_items_needs_storage_and_a_source(services: Services) -> None:
    bare = await services.swarms.create("bare")
    with pytest.raises(ValidationFailed, match="storage"):
        await services.tasks.create_goal(bare.id, "obtain_items", {"items": {"minecraft:torch": 4}})
    swarm, _chest = await swarm_with_storage(services)
    with pytest.raises(ValidationFailed, match="minecraft:stone") as e:
        await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:stone": 1}})
    assert e.value.details["unresolved"] == ["minecraft:stone"]


async def test_stock_only_goals(services: Services) -> None:
    swarm, chest = await swarm_with_storage(services)
    await services.stock.observe_container(chest, {"minecraft:torch": 20})
    with pytest.raises(ValidationFailed, match="already"):
        await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:torch": 4}})
    target = await services.swarms.add_container(x=9, y=64, z=9, role="other", owner_swarm_id=swarm.id)
    goal = await services.tasks.create_goal(
        swarm.id, "obtain_items", {"items": {"minecraft:torch": 4}, "deliver_to": target.id}
    )
    assert skills(services, goal.graph_id) == ["fetch_items", "deliver"]


async def test_manual_steps_can_be_refused(services: Services) -> None:
    swarm, chest = await swarm_with_storage(services)
    await services.stock.observe_container(chest, {"minecraft:stone": 8})
    params = {"items": {"minecraft:stone_bricks": 4}, "allow_manual": False}
    with pytest.raises(ValidationFailed, match="manual"):
        await services.tasks.create_goal(swarm.id, "obtain_items", params)
    goal = await services.tasks.create_goal(swarm.id, "obtain_items", {**params, "allow_manual": True})
    [task] = services.tasks.graph(goal.graph_id).tasks.values()
    assert task.skill == "run_process" and task.params["expect"] == {"minecraft:stone_bricks": 4}


async def test_pursue_node_obtains_the_item_tasks(services: Services) -> None:
    swarm, _chest = await swarm_with_storage(services)
    goal = await services.tasks.create_goal(swarm.id, "pursue_node", {"node_id": "ftbquests:light"})
    tasks = services.tasks.graph(goal.graph_id).tasks.values()
    made = {t.title.split(" (")[0] for t in tasks if t.skill == "craft_in_turtle"}
    # 8 torches need 2 sticks (1 plank) and the quest wants 4 planks (the tag resolved to oak planks)
    assert "Make 8 minecraft:torch" in made
    assert any(t.startswith("Make") and "minecraft:oak_planks" in t for t in made)
    with pytest.raises(ValidationFailed, match="no item tasks"):
        await services.tasks.create_goal(swarm.id, "pursue_node", {"node_id": "ftbquests:explore"})


async def test_manual_process_waits_for_the_operator(services: Services, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    install_content(sim, RECIPES, ITEM_TAGS)
    sc = Scenario(sim, vclock)
    swarm, chest_id = await swarm_with_storage(services, sim)
    chest = services.swarms.container(chest_id)
    slots = sim.container(chest.vec)
    assert slots is not None
    slots[0] = Stack("minecraft:stone", 8)
    reveal(services.world, sim, Box.of(Vec3(-6, 62, -4), Vec3(4, 66, 4)))
    sc.spawn(1, Vec3(0, 64, 0), Heading.NORTH)
    await attach(services, sc, 1, swarm)
    await services.stock.observe_container(chest_id, {"minecraft:stone": 8})
    goal = await services.tasks.create_goal(swarm.id, "obtain_items", {"items": {"minecraft:stone_bricks": 4}})
    [task] = services.tasks.graph(goal.graph_id).tasks.values()
    await services.tasks.commit(goal.id)
    await sc.run_until(lambda: services.tasks.task(task.id).status == "blocked", timeout_s=600, poll_s=2)
    blocked = services.tasks.task(task.id)
    assert blocked.error is not None and "by hand" in blocked.error.message
    slots[1] = Stack("minecraft:stone_bricks", 4)  # the operator did it
    await services.tasks.retry_task(task.id)
    await sc.run_until(lambda: services.tasks.goal(goal.id).status == "done", timeout_s=600, poll_s=2)
    assert services.tasks.task(task.id).result["in_storage"] == {"minecraft:stone_bricks": 4}
