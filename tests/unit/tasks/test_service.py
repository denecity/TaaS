"""Task state machine, goals, maintenance and scheduler matching (P7)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from taas.core import Bus, Conflict, NeedsHelp, VirtualClock
from taas.fleet import FleetService
from taas.protocol import Pose
from taas.skills import CORE_SKILLS, SkillRegistry, TaskSpec
from taas.swarms import SwarmService
from taas.tasks import (
    CORE_EXPANDERS,
    AddTask,
    Executor,
    ExpanderRegistry,
    GraphPatch,
    SchedulerService,
    TaskService,
    TaskUpdated,
)


class FakeExecutor:
    def __init__(self) -> None:
        self.started: list[tuple[str, int]] = []
        self.pending_maintenance: dict[int, str] = {}
        self.on_finished: Any = None

    @property
    def busy_turtles(self) -> set[int]:
        return set()

    def start(self, task_id: str, turtle_id: int) -> None:
        self.started.append((task_id, turtle_id))


class Rig:
    def __init__(self, clock: VirtualClock) -> None:
        self.clock = clock
        self.bus = Bus(clock)
        self.fleet = FleetService(clock, self.bus)
        self.swarms = SwarmService(clock, self.bus, None, self.fleet)
        self.skills = SkillRegistry(CORE_SKILLS)
        self.tasks = TaskService(
            clock, self.bus, None, self.skills, ExpanderRegistry(CORE_EXPANDERS), self.swarms, self.fleet
        )
        self.executor = FakeExecutor()
        self.scheduler = SchedulerService(
            clock, self.bus, self.tasks, self.fleet, self.swarms, self.skills, cast(Executor, self.executor)
        )

    def turtle(
        self,
        tid: int,
        swarm_id: str,
        pos: tuple[int, int, int] = (0, 64, 0),
        *,
        caps: tuple[str, ...] = ("can_dig",),
        fuel: int = 5000,
    ) -> None:
        self.fleet.set_online(
            tid, True, pose=Pose(x=pos[0], y=pos[1], z=pos[2], heading=0, source="manual", fix_source="manual")
        )
        self.swarms.assign_turtle(tid, swarm_id)
        rec = self.fleet.get(tid)
        rec.capabilities = list(caps)
        rec.fuel = fuel


def specs(*items: tuple[str, list[str]]) -> list[dict[str, Any]]:
    return [
        TaskSpec(title=k, skill="move_to", params={"x": 0, "y": 64, "z": 0}, key=k, depends_on=deps).model_dump()
        for k, deps in items
    ]


async def test_goal_lifecycle_and_task_states(vclock: VirtualClock) -> None:
    r = Rig(vclock)
    seen: list[tuple[str | None, str]] = []
    r.bus.subscribe_callback(
        "task.updated",
        lambda e: seen.append((cast(TaskUpdated, e.payload).previous_status, cast(TaskUpdated, e.payload).task.status)),
    )
    s = await r.swarms.create("alpha")
    goal = await r.tasks.create_goal(s.id, "custom", {"tasks": specs(("a", []), ("b", ["a"]))})
    gr = r.tasks.graph(goal.graph_id)
    a, b = sorted(gr.tasks.values(), key=lambda t: t.seq)
    assert goal.status == "draft" and a.status == "pending"
    assert r.tasks.schedulable(s.id) == []  # drafts never run
    await r.tasks.commit(goal.id)
    assert a.status == "ready" and b.status == "pending" and goal.status == "planned"
    with pytest.raises(Conflict):
        await r.tasks.commit(goal.id)

    await r.tasks.assign(a.id, 1)
    await r.tasks.mark_running(a.id, 1)
    assert goal.status == "running" and a.attempts == 1
    await r.tasks.fail(a.id, RuntimeError("boom"))
    assert a.status == "ready" and a.error is not None and a.error.message == "boom"  # retried
    await r.tasks.assign(a.id, 1)
    await r.tasks.mark_running(a.id, 1)
    await r.tasks.requeue(a.id, "maintenance")
    assert a.status == "ready" and a.attempts == 1  # maintenance doesn't use an attempt
    await r.tasks.assign(a.id, 1)
    await r.tasks.mark_running(a.id, 1)
    await r.tasks.save_checkpoint(a.id, {"row": 3})
    await r.tasks.finish(a.id, {"ok": True})
    assert a.status == "done" and b.status == "ready" and a.checkpoint == {"row": 3}

    await r.tasks.assign(b.id, 1)
    await r.tasks.mark_running(b.id, 1)
    await r.tasks.block(b.id, NeedsHelp("no path"))
    assert b.status == "blocked" and goal.status == "running"
    await r.tasks.retry_task(b.id)
    assert b.status == "ready" and b.attempts == 0
    await r.tasks.assign(b.id, 1)
    await r.tasks.mark_running(b.id, 1)
    for _ in range(3):
        await r.tasks.fail(b.id, RuntimeError("again"))
        if b.status == "ready":
            await r.tasks.assign(b.id, 1)
            await r.tasks.mark_running(b.id, 1)
    assert b.status == "failed" and goal.status == "failed"
    await r.tasks.retry_task(b.id)
    assert goal.status == "running"
    await r.tasks.assign(b.id, 1)
    await r.tasks.mark_running(b.id, 1)
    await r.tasks.finish(b.id, None)
    assert goal.status == "done"
    assert ("ready", "assigned") in seen and ("running", "done") in seen


async def test_pause_resume_cancel(vclock: VirtualClock) -> None:
    r = Rig(vclock)
    aborted: list[tuple[str, str]] = []
    r.tasks.abort_handlers.append(lambda tid, why: aborted.append((tid, why)))
    s = await r.swarms.create("alpha")
    goal = await r.tasks.create_goal(s.id, "custom", {"tasks": specs(("a", []), ("b", []))})
    await r.tasks.commit(goal.id)
    a, b = sorted(r.tasks.graph(goal.graph_id).tasks.values(), key=lambda t: t.seq)
    await r.tasks.assign(a.id, 1)
    await r.tasks.mark_running(a.id, 1)
    await r.tasks.pause_goal(goal.id)
    assert aborted == [(a.id, "paused")] and r.tasks.schedulable(s.id) == []
    await r.tasks.stopped(a.id, "paused")
    await r.tasks.resume_goal(goal.id)
    assert a.status == "ready" and goal.status == "running"
    await r.tasks.pause_task(b.id)
    assert b.status == "paused"
    await r.tasks.cancel_goal(goal.id)
    assert {a.status, b.status} == {"cancelled"} and goal.status == "cancelled"


async def test_graph_edit_on_a_live_goal(vclock: VirtualClock) -> None:
    r = Rig(vclock)
    s = await r.swarms.create("alpha")
    goal = await r.tasks.create_goal(s.id, "custom", {"tasks": specs(("a", []))})
    await r.tasks.commit(goal.id)
    gr = r.tasks.graph(goal.graph_id)
    upd = await r.tasks.patch(
        gr.id,
        GraphPatch(base_version=1, ops=[AddTask(task=TaskSpec(title="c", skill="park", depends_on=["a"]))]),
    )
    assert gr.version == 2 and len(upd.added) == 1
    assert r.tasks.task(upd.added[0]).status == "pending"
    with pytest.raises(Conflict):
        await r.tasks.patch(gr.id, GraphPatch(base_version=1, ops=[]))


async def test_scheduler_matches_capabilities_distance_and_maintenance(vclock: VirtualClock) -> None:
    r = Rig(vclock)
    s = await r.swarms.create("alpha")
    r.turtle(1, s.id, (0, 64, 0), caps=())
    r.turtle(2, s.id, (100, 64, 0))
    r.turtle(3, s.id, (10, 64, 0))
    r.turtle(4, s.id, (0, 64, 0), fuel=100)  # below refuel_below: gets a refuel task first
    mine = {"x1": 0, "y1": 60, "z1": 0, "x2": 3, "y2": 63, "z2": 3}
    goal = await r.tasks.create_goal(
        s.id,
        "custom",
        {
            "tasks": [
                TaskSpec(title="mine", skill="mine_region", params=mine, key="m").model_dump(),
                TaskSpec(title="unload", skill="unload", key="u", depends_on=["m"], same_turtle_as="m").model_dump(),
            ]
        },
    )
    await r.tasks.commit(goal.id)
    out = await r.scheduler.tick(s.id)
    got = {a.turtle_id: r.tasks.task(a.task_id) for a in out}
    assert got[4].skill == "refuel" and got[4].required_turtle == 4
    assert got[3].skill == "mine_region"  # nearest turtle that can dig
    assert 1 not in got and 2 not in got
    m = got[3]
    await r.tasks.mark_running(m.id, 3)
    r.fleet.set_status(3, "busy", m.id)
    await r.tasks.finish(m.id, {})
    r.fleet.set_status(3, "idle")
    r.fleet.set_status(4, "busy")  # still refueling
    out = await r.scheduler.tick(s.id)
    assert [(r.tasks.task(a.task_id).skill, a.turtle_id) for a in out] == [("unload", 3)]  # same turtle as the slice


async def test_maintenance_requested_by_a_skill_comes_first(vclock: VirtualClock) -> None:
    r = Rig(vclock)
    s = await r.swarms.create("alpha")
    r.turtle(1, s.id)
    goal = await r.tasks.create_goal(s.id, "custom", {"tasks": specs(("a", []))})
    await r.tasks.commit(goal.id)
    r.executor.pending_maintenance[1] = "unload"
    out = await r.scheduler.tick(s.id)
    assert [r.tasks.task(a.task_id).skill for a in out] == ["unload"]
    assert r.tasks.open_maintenance(1) is not None
    # no second maintenance task while one is open
    r.executor.pending_maintenance[1] = "unload"
    r.fleet.set_status(1, "idle")
    await r.scheduler.tick(s.id)
    maint = r.tasks.graph(r.tasks.open_maintenance(1).graph_id)  # type: ignore[union-attr]
    assert len(maint.tasks) == 1
