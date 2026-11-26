"""Scenarios: building blueprints in the simulator (P10): clear the site, build layer by layer, verify."""

from __future__ import annotations

from typing import Any

from taas.app import Services, build_services
from taas.blueprints import Placement
from taas.core import Box, Config, Heading, Rotation, Vec3, VirtualClock
from taas.sim import Flat, Scenario, SimWorld
from taas.swarms import Swarm
from taas.tasks import Goal
from tests.support.schematics import HOUSE_SIZE, house, write_schem
from tests.support.simswarm import add_chest, attach, chest_items
from tests.support.worldhooks import reveal

PICKAXE = "minecraft:diamond_pickaxe"


async def builders(
    services: Services, sim: SimWorld, sc: Scenario, materials: dict[str, int], n: int = 1
) -> tuple[Swarm, Vec3]:
    swarm = await services.swarms.create("builders")
    at = Vec3(-3, 64, 0)
    chest = await add_chest(services, sim, at, owner=swarm, items=materials)
    swarm = await services.swarms.update(swarm.id, storage=[chest.id])
    for i in range(1, n + 1):
        sc.spawn(i, Vec3(-1, 64, i), Heading.NORTH, equipment={"left": PICKAXE})
        await attach(services, sc, i, swarm)
    return swarm, at


async def run(services: Services, sc: Scenario, goal: Goal, *, timeout_s: float) -> float:
    await services.tasks.commit(goal.id)
    try:
        return await sc.run_until(
            lambda: services.tasks.goal(goal.id).status in ("done", "failed"), timeout_s=timeout_s, poll_s=5
        )
    except TimeoutError:
        return timeout_s


def stuck(services: Services, goal: Goal) -> list[tuple[str, str, Any]]:
    return [
        (t.title, t.status, t.error) for t in services.tasks.graph(goal.graph_id).tasks.values() if t.status != "done"
    ]


async def _build_house(
    config: Config, vclock: VirtualClock, *, rotation: Rotation, turtles: int, sections: int | None
) -> None:
    services = await build_services(config, vclock, configure_logging=False)
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    origin = Vec3(2, 64, 3)
    async with services.running():
        meta = await services.blueprints.import_file(write_schem(house(), HOUSE_SIZE), "house.schem")
        placement = Placement(x=origin.x, y=origin.y, z=origin.z, rotation=rotation)
        preview = await services.blueprints.preview(meta.id, placement)
        assert {r.block.split("[")[0]: r.placeability for r in preview.palette}["minecraft:oak_door"] == "impossible"
        box = preview.box
        # things in the way: a dirt mound inside, a stone where the floor goes
        sim.set(Vec3(box.min.x + 3, 65, box.min.z + 3), "minecraft:dirt")
        sim.set(Vec3(box.min.x + 3, 66, box.min.z + 3), "minecraft:dirt")
        sim.set(Vec3(box.min.x + 1, 64, box.min.z + 2), "minecraft:stone")
        swarm, chest = await builders(services, sim, sc, dict(preview.bom), turtles)
        reveal(services.world, sim, Box.of(box.min - Vec3(5, 1, 5), box.max + Vec3(5, 3, 5)))

        params: dict[str, Any] = {"blueprint_id": meta.id, **placement.model_dump(mode="json")}
        if sections:
            params |= {"sections": sections, "min_section_width": 3}
        goal = await services.tasks.create_goal(swarm.id, "build_blueprint", params)
        t = await run(services, sc, goal, timeout_s=4 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck(services, goal)
        assert t < 4 * 3600

        verify = next(x for x in services.tasks.graph(goal.graph_id).tasks.values() if x.skill == "verify_build")
        result = verify.result
        assert result is not None
        assert result["differences"] == [] and result["unknown"] == [], result["differences"][:5]
        assert len(result["impossible"]) == 2  # the door's two halves
        assert {a["block"].split("[")[0] for a in result["approximate"]} == {"minecraft:wall_torch"}
        assert result["ok"]

        # the simulator agrees, block by block
        bp = await services.blueprints.get(meta.id)
        for rel, idx in bp.cells():
            want = placement.state(bp.palette[idx])
            got = sim.get(placement.to_world(rel))
            if want.name is None or want.name == "minecraft:oak_door":
                assert got.name is None, (rel, got)
            elif want.name == "minecraft:wall_torch":
                assert got.name == "minecraft:torch"
            else:
                assert got.name == want.name, (rel, want, got)
                for k in ("facing", "axis", "type", "half"):
                    if k in want.state_dict:
                        assert dict(got.state).get(k) == want.state_dict[k], (rel, k, want, got)
        # every material was used; what clearing dug up (the dirt, the stone's cobblestone) was stored
        assert chest_items(sim, chest) == {"minecraft:dirt": 2, "minecraft:cobblestone": 1}


async def test_build_a_house(config: Config, vclock: VirtualClock) -> None:
    await _build_house(config, vclock, rotation=Rotation.NONE, turtles=1, sections=None)


async def test_build_a_rotated_house_with_two_turtles(config: Config, vclock: VirtualClock) -> None:
    await _build_house(config, vclock, rotation=Rotation.CW_90, turtles=2, sections=2)
