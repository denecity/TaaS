"""Scenarios: goals run end to end through the scheduler, executor and core skills in the simulator (P7)."""

from __future__ import annotations

from typing import Any, cast

from taas.app import Services, build_services
from taas.core import Box, Config, Envelope, Heading, Vec3, VirtualClock
from taas.sim import Flat, Scenario, SimWorld
from taas.tasks import Goal, TaskUpdated
from tests.support.simswarm import add_chest, add_turtle, attach, chest_items
from tests.support.worldhooks import reveal


def box_params(lo: Vec3, hi: Vec3, **extra: Any) -> dict[str, Any]:
    return {"x1": lo.x, "y1": lo.y, "z1": lo.z, "x2": hi.x, "y2": hi.y, "z2": hi.z, **extra}


async def run_goal(services: Services, sc: Scenario, goal: Goal, *, timeout_s: float) -> float:
    await services.tasks.commit(goal.id)
    return await sc.run_until(
        lambda: services.tasks.goal(goal.id).status in ("done", "failed"), timeout_s=timeout_s, poll_s=5
    )


def stuck_tasks(services: Services, goal: Goal) -> list[tuple[str, str, Any]]:
    return [
        (t.title, t.status, t.error) for t in services.tasks.graph(goal.graph_id).tasks.values() if t.status != "done"
    ]


async def test_one_turtle_mines_an_8x8x8_region(config: Config, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        swarm = await services.swarms.create("miners")
        await add_turtle(services, sc, 1, Vec3(-2, 64, 0), swarm)
        lo, hi = Vec3(0, 56, 0), Vec3(7, 63, 7)
        goal = await services.tasks.create_goal(swarm.id, "mine_region", box_params(lo, hi))
        assert [t.skill for t in services.tasks.graph(goal.graph_id).tasks.values()] == ["mine_region"]
        took = await run_goal(services, sc, goal, timeout_s=3 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck_tasks(services, goal)
        assert sim.count(None, lo, hi) == 512
        result = next(iter(services.tasks.graph(goal.graph_id).tasks.values())).result
        assert result["cells"] == 512 and result["skipped"] == []
        assert services.fleet.get(1).status == "idle"
        assert took < 3600


async def test_three_turtles_mine_16x16x8_in_parallel(config: Config, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        swarm = await services.swarms.create("miners")
        for i in range(3):
            await add_turtle(services, sc, i + 1, Vec3(-2, 64, 2 * i), swarm)
        lo, hi = Vec3(0, 56, 0), Vec3(15, 63, 15)
        goal = await services.tasks.create_goal(swarm.id, "mine_region", box_params(lo, hi))
        tasks = list(services.tasks.graph(goal.graph_id).tasks.values())
        assert len(tasks) == 3
        await run_goal(services, sc, goal, timeout_s=6 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck_tasks(services, goal)
        assert sim.count(None, lo, hi) == 16 * 16 * 8
        assert {t.last_turtle for t in tasks} == {1, 2, 3}  # every turtle mined one slice
        assert all(r.kind == "occupy" for r in services.reservations.all())


async def test_refuel_and_unload_are_injected(config: Config, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        swarm = await services.swarms.create("miners")
        swarm = await services.swarms.update(swarm.id, policies={"drop_junk": False})
        storage = await add_chest(services, sim, Vec3(-4, 64, 0), owner=swarm)
        fuel = await add_chest(services, sim, Vec3(-4, 64, 2), role="fuel", owner=swarm, items={"minecraft:coal": 128})
        swarm = await services.swarms.update(swarm.id, storage=[storage.id], fuel_sources=[fuel.id])
        filler = {
            f"minecraft:{c}_wool": 1
            for c in ("white", "red", "blue", "green", "black", "gray", "pink", "lime", "cyan", "brown")
        }
        await add_turtle(services, sc, 1, Vec3(-2, 64, 0), swarm, fuel=300, items=filler)
        lo, hi = Vec3(0, 58, 0), Vec3(5, 63, 5)
        goal = await services.tasks.create_goal(swarm.id, "mine_region", box_params(lo, hi, unload_after=False))
        await run_goal(services, sc, goal, timeout_s=3 * 3600)
        assert services.tasks.goal(goal.id).status == "done", stuck_tasks(services, goal)
        assert sim.count(None, lo, hi) == 6 * 6 * 6
        maint = [g for g in services.tasks.list_goals(swarm.id, include_maintenance=True) if g.kind == "maintenance"]
        assert len(maint) == 1
        done = [t.skill for t in services.tasks.graph(maint[0].graph_id).tasks.values() if t.status == "done"]
        assert "refuel" in done and "unload" in done
        stored = chest_items(sim, storage.vec)
        assert stored.get("minecraft:cobblestone", 0) > 0 and stored.get("minecraft:white_wool") == 1
        assert chest_items(sim, fuel.vec).get("minecraft:coal", 0) < 128
        assert isinstance(sc.turtles[1].fuel, int) and sc.turtles[1].fuel > 1000


async def test_restart_resumes_from_the_checkpoint(config: Config, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    lo, hi = Vec3(0, 55, 0), Vec3(5, 63, 5)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        swarm = await services.swarms.create("miners")
        await add_turtle(services, sc, 1, Vec3(-2, 64, 0), swarm)
        goal = await services.tasks.create_goal(swarm.id, "mine_region", box_params(lo, hi))
        task_id = next(iter(services.tasks.graph(goal.graph_id).tasks))
        await services.tasks.commit(goal.id)

        def far_enough() -> bool:
            cp = services.tasks.task(task_id).checkpoint or {}
            return cp.get("group", 0) >= 1 and cp.get("row", 0) >= 2

        await sc.run_until(far_enough, timeout_s=3600, poll_s=1)
        before = dict(services.tasks.task(task_id).checkpoint or {})
    # "kill" the server: the task was running; the turtle keeps its place in the simulated world
    assert sim.count(None, lo, hi) < 6 * 6 * 9

    services = await build_services(config, vclock, configure_logging=False)
    first_checkpoint: list[dict[str, Any]] = []

    def watch(env: Envelope) -> None:
        p = cast(TaskUpdated, env.payload)
        if p.task.id == task_id and p.task.checkpoint and not first_checkpoint and p.task.status == "running":
            first_checkpoint.append(dict(p.task.checkpoint))

    services.bus.subscribe_callback("task.updated", watch)
    async with services.running():
        assert services.tasks.resumed_after_restart == [task_id]
        t = services.tasks.task(task_id)
        assert t.status == "ready" and t.checkpoint == before
        swarm = services.swarms.by_name("miners")
        assert swarm is not None
        await attach(services, sc, 1, swarm)
        await sc.run_until(lambda: services.tasks.goal(goal.id).status == "done", timeout_s=3600, poll_s=5)
        assert sim.count(None, lo, hi) == 6 * 6 * 9
        assert first_checkpoint and first_checkpoint[0]["group"] == before["group"]
        assert first_checkpoint[0]["row"] == before["row"]
        log = await services.tasks.task_log(task_id)
        assert any(e["event"] == "resumed_after_restart" for e in log)


async def test_two_swarms_resolve_a_reservation_conflict_by_priority(config: Config, vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sim.fill(Vec3(-14, 64, -2), Vec3(14, 66, 3), "minecraft:stone")
    sim.fill(Vec3(-12, 64, 0), Vec3(12, 64, 0), None)  # a 1x1 tunnel, longer than two path look-aheads
    sim.fill(Vec3(-1, 64, 1), Vec3(1, 64, 1), None)  # with a short bypass in the middle
    sc = Scenario(sim, vclock)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        high = await services.swarms.create("high", priority=10)
        low = await services.swarms.create("low", priority=0)
        for sw in (high, low):
            await services.swarms.update(sw.id, policies={"dig_policy": "never"})
        # the high-priority turtle has the higher id, so the id tie-break would favour the other one
        await add_turtle(services, sc, 2, Vec3(-12, 64, 0), high, heading=Heading.EAST)
        await add_turtle(services, sc, 1, Vec3(12, 64, 0), low, heading=Heading.WEST)
        reveal(services.world, sim, Box(Vec3(-14, 63, -2), Vec3(14, 66, 3)))
        g_high = await services.tasks.create_goal(
            high.id, "custom", {"tasks": [{"title": "east", "skill": "move_to", "params": {"x": 12, "y": 64, "z": 0}}]}
        )
        g_low = await services.tasks.create_goal(
            low.id, "custom", {"tasks": [{"title": "west", "skill": "move_to", "params": {"x": -12, "y": 64, "z": 0}}]}
        )
        await services.tasks.commit(g_high.id)
        await services.tasks.commit(g_low.id)
        await sc.run_until(
            lambda: all(services.tasks.goal(g.id).status in ("done", "failed") for g in (g_high, g_low)),
            timeout_s=1800,
            poll_s=1,
        )
        assert services.tasks.goal(g_high.id).status == "done", stuck_tasks(services, g_high)
        assert services.tasks.goal(g_low.id).status == "done", stuck_tasks(services, g_low)
        assert sc.turtles[2].pos == Vec3(12, 64, 0) and sc.turtles[1].pos == Vec3(-12, 64, 0)
        r_high = next(iter(services.tasks.graph(g_high.graph_id).tasks.values())).result
        r_low = next(iter(services.tasks.graph(g_low.graph_id).tasks.values())).result
        assert r_high["digs"] == 0 and r_low["digs"] == 0
        assert r_high["moves"] == 24  # straight through
        assert r_low["replans"] >= 1 and r_low["moves"] > 24  # gave way through the bypass
