"""Scenario: `llm_drive` steers a simulated turtle from a scripted model (P11)."""

from __future__ import annotations

from typing import Any

from taas.app import Services, build_services
from taas.core import Config, Vec3, VirtualClock
from taas.db import SettingsPatch
from taas.sim import Flat, Scenario, SimWorld
from taas.swarms import Swarm
from tests.support.fake_llm import FakeOpenRouter, call
from tests.support.simswarm import add_turtle


async def drive(services: Services, sc: Scenario, swarm: Swarm, replies: list[Any], **params: Any) -> Any:
    fake = FakeOpenRouter(replies)
    services.llm.client.transport = fake.transport
    spec = {"title": "drive", "skill": "llm_drive", "params": {"instruction": "dig the block ahead-below", **params}}
    goal = await services.tasks.create_goal(swarm.id, "custom", {"tasks": [spec]})
    await services.tasks.commit(goal.id)
    await sc.run_until(
        lambda: any(
            t.status in ("done", "blocked", "failed") for t in services.tasks.graph(goal.graph_id).tasks.values()
        ),
        timeout_s=600,
        poll_s=1,
    )
    return next(iter(services.tasks.graph(goal.graph_id).tasks.values()))


async def setup(config: Config, vclock: VirtualClock) -> tuple[Services, Scenario]:
    services = await build_services(config, vclock, configure_logging=False)
    return services, Scenario(SimWorld(Flat(ground=64)), vclock)


async def test_the_model_moves_and_digs(config: Config, vclock: VirtualClock) -> None:
    services, sc = await setup(config, vclock)
    async with services.running():
        await services.settings.update(SettingsPatch(openrouter_api_key="sk-test"))
        swarm = await services.swarms.create("drivers", policies={"llm_drive": True})
        await add_turtle(services, sc, 1, Vec3(0, 64, 0), swarm)  # facing north (-z)
        sc.world.set(Vec3(0, 64, -2), "minecraft:chest")
        sc.world.set(Vec3(0, 63, -1), "minecraft:stone")
        replies = [
            call("inspect", {"side": "forward"}),
            call("move", {"direction": "forward"}),
            call("dig", {"side": "down"}),
            call("dig", {"side": "forward"}),  # the chest: refused
            call("done", {"summary": "dug the block below (0, 63, -1)"}),
        ]
        task = await drive(services, sc, swarm, replies)
        assert task.status == "done", task.error
        assert task.result["summary"] == "dug the block below (0, 63, -1)" and task.result["steps"] == 5
        trace = task.result["trace"]
        assert trace[1]["result"]["ok"] is True, trace
        assert trace[2]["result"]["ok"] is True and trace[2]["result"]["cell"] == [0, 63, -1], trace[2]
        assert trace[3]["result"]["ok"] is False
        t = sc.turtles[1]
        assert (t.pos.x, t.pos.y, t.pos.z) == (0, 64, -1)
        assert sc.world.name(Vec3(0, 63, -1)) is None
        assert sc.world.name(Vec3(0, 64, -2)) == "minecraft:chest"


async def test_it_needs_the_swarm_policy_and_stops_at_its_budget(config: Config, vclock: VirtualClock) -> None:
    services, sc = await setup(config, vclock)
    async with services.running():
        await services.settings.update(SettingsPatch(openrouter_api_key="sk-test"))
        off = await services.swarms.create("off")
        await add_turtle(services, sc, 1, Vec3(0, 64, 0), off)
        task = await drive(services, sc, off, [])
        assert task.status == "blocked" and "llm_drive is off" in task.error.message

        on = await services.swarms.create("on", policies={"llm_drive": True})
        await add_turtle(services, sc, 2, Vec3(4, 64, 0), on)
        task = await drive(services, sc, on, [call("turn", {"direction": "left"})] * 3, max_steps=3)
        assert task.status == "blocked" and "all its steps" in task.error.message

        task = await drive(services, sc, on, [call("give_up", {"reason": "no blocks here"})])
        assert task.status == "blocked" and "no blocks here" in task.error.message
