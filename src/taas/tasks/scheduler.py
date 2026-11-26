"""SchedulerService: one loop per swarm that hands ready tasks to idle turtles (ARCHITECTURE 7.3).

Each loop wakes on task, goal, graph, swarm and turtle status changes, plus a safety tick (2 s). On each wake:
promote tasks whose dependencies are done, give turtles that need it a refuel/unload task first, then match ready
tasks (priority, critical path, creation order) to the cheapest eligible turtle.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

from taas.core import Bus, Clock, Envelope, Vec3
from taas.fleet import FleetService, TurtleRecord
from taas.skills import SkillRegistry
from taas.swarms import Swarm, SwarmPolicies, SwarmService, SwarmUpdated
from taas.tasks.executor import Executor
from taas.tasks.models import Task
from taas.tasks.service import TaskService

log = logging.getLogger("taas.tasks.scheduler")

TICK_S = 2.0
BLOCKING_FLAGS = frozenset({"offline", "pose_unknown", "pose_mismatch"})
"""Health flags that keep a turtle from getting work."""
STALE_POSE_PENALTY = 1000
PREFERRED_BONUS = 1_000_000


@dataclass(frozen=True)
class Assignment:
    task_id: str
    turtle_id: int
    cost: float


def maintenance_need(rec: TurtleRecord, p: SwarmPolicies) -> str | None:
    """`refuel` or `unload` when the swarm's thresholds say so (ARCHITECTURE 7.3 step 3)."""
    if isinstance(rec.fuel, int) and rec.fuel < p.refuel_below:
        return "refuel"
    if rec.free_slots <= p.unload_free_slots:
        return "unload"
    return None


class SchedulerService:
    def __init__(  # noqa: PLR0917
        self,
        clock: Clock,
        bus: Bus,
        tasks: TaskService,
        fleet: FleetService,
        swarms: SwarmService,
        skills: SkillRegistry,
        executor: Executor,
        *,
        tick_s: float = TICK_S,
    ) -> None:
        self.clock = clock
        self.bus = bus
        self.tasks = tasks
        self.fleet = fleet
        self.swarms = swarms
        self.skills = skills
        self.executor = executor
        self.tick_s = tick_s
        self._loops: dict[str, asyncio.Task[None]] = {}
        self._wake: dict[str, asyncio.Event] = {}
        self._unsubscribe: list[Callable[[], None]] = []
        self._turtle_state: dict[int, tuple[object, ...]] = {}
        self.ticks = 0
        self.enabled = True
        executor.on_finished = self.wake

    # -- lifecycle

    async def start(self) -> None:
        for topic in ("task.updated", "goal.updated", "graph.updated"):
            self._unsubscribe.append(self.bus.subscribe_callback(topic, self._on_task_event))
        self._unsubscribe.append(self.bus.subscribe_callback("turtle.updated", self._on_turtle))
        self._unsubscribe.append(self.bus.subscribe_callback("swarm.updated", self._on_swarm))
        for s in self.swarms.all():
            self._ensure_loop(s.id)

    async def stop(self) -> None:
        for u in self._unsubscribe:
            u()
        self._unsubscribe.clear()
        loops = list(self._loops.values())
        self._loops.clear()
        for job in loops:
            job.cancel()
        for job in loops:
            with contextlib.suppress(asyncio.CancelledError):
                await job

    def _ensure_loop(self, swarm_id: str) -> None:
        if swarm_id in self._loops:
            return
        self._wake[swarm_id] = asyncio.Event()
        self._loops[swarm_id] = asyncio.get_running_loop().create_task(self._loop(swarm_id), name=f"sched-{swarm_id}")

    def wake(self, swarm_id: str | None = None) -> None:
        if swarm_id is None:
            for ev in self._wake.values():
                ev.set()
        elif swarm_id in self._wake:
            self._wake[swarm_id].set()

    async def _loop(self, swarm_id: str) -> None:
        ev = self._wake[swarm_id]
        while True:
            with contextlib.suppress(TimeoutError):
                await self.clock.wait_for(ev.wait(), self.tick_s)
            ev.clear()
            if not self.enabled:
                continue
            try:
                await self.tick(swarm_id)
            except Exception:
                log.exception("scheduler tick for swarm %s failed", swarm_id)

    # -- bus events

    def _on_task_event(self, env: Envelope) -> None:
        swarm_id = getattr(env.payload, "swarm_id", None)
        if swarm_id is None:
            task = getattr(env.payload, "task", None) or getattr(env.payload, "goal", None)
            swarm_id = getattr(task, "swarm_id", None)
        self.wake(swarm_id)

    def _on_turtle(self, env: Envelope) -> None:
        rec = env.payload
        if not isinstance(rec, TurtleRecord):
            return
        state = (rec.online, rec.status, rec.swarm_id, tuple(f.kind for f in rec.health))
        if self._turtle_state.get(rec.id) != state:
            self._turtle_state[rec.id] = state
            self.wake(rec.swarm_id)

    def _on_swarm(self, env: Envelope) -> None:
        p = env.payload
        if not isinstance(p, SwarmUpdated):
            return
        if p.deleted:
            job = self._loops.pop(p.swarm_id, None)
            self._wake.pop(p.swarm_id, None)
            if job is not None:
                job.cancel()
        else:
            self._ensure_loop(p.swarm_id)
            self.wake(p.swarm_id)

    # -- one scheduling round

    def idle_turtles(self, swarm_id: str) -> list[TurtleRecord]:
        busy = self.executor.busy_turtles
        return [
            r
            for r in self.fleet.in_swarm(swarm_id)
            if r.online
            and r.status == "idle"
            and r.id not in busy
            and r.pose is not None
            and not any(f.kind in BLOCKING_FLAGS for f in r.health)
        ]

    def eligible(self, t: Task, r: TurtleRecord) -> bool:
        if t.required_turtle is not None and r.id != t.required_turtle:
            return False
        if t.same_turtle_as is not None:
            other = self.tasks.find_task(t.same_turtle_as)
            want = other.last_turtle if other is not None else None
            if want is not None and r.id != want:
                return False
        req = t.requirements
        if not set(req.capabilities) <= set(r.capabilities):
            return False
        if t.skill != "refuel" and isinstance(r.fuel, int) and r.fuel < req.min_fuel + self._travel(t, r):
            return False
        if t.skill != "unload" and r.free_slots < req.free_slots:
            return False
        return all(r.count_of(item) >= n for item, n in req.items.items())

    @staticmethod
    def _travel(t: Task, r: TurtleRecord) -> int:
        if t.position_hint is None or r.pose is None:
            return 0
        return Vec3(r.pose.x, r.pose.y, r.pose.z).manhattan(Vec3(*t.position_hint))

    def cost(self, t: Task, r: TurtleRecord) -> float:
        c = float(self._travel(t, r))
        if r.has_flag("pose_stale"):
            c += STALE_POSE_PENALTY
        if t.preferred_turtle == r.id:
            c -= PREFERRED_BONUS
        return c

    async def tick(self, swarm_id: str) -> list[Assignment]:
        self.ticks += 1
        swarm = self.swarms.find(swarm_id)
        if swarm is None:
            return []
        await self.tasks.promote(swarm_id)
        idle = self.idle_turtles(swarm_id)
        await self._maintenance(swarm, idle)
        capacity = swarm.policies.max_concurrent_tasks - self.tasks.active_count(swarm_id)
        free = {r.id: r for r in idle}
        out: list[Assignment] = []
        for t, _depth in self.tasks.schedulable(swarm_id):
            if capacity <= 0 or not free:
                break
            cands = [r for r in free.values() if self.eligible(t, r)]
            if not cands:
                continue
            best = min(cands, key=lambda r: (self.cost(t, r), r.id))
            await self.tasks.assign(t.id, best.id)
            self.fleet.set_status(best.id, "busy", t.id)
            self.executor.start(t.id, best.id)
            out.append(Assignment(t.id, best.id, self.cost(t, best)))
            del free[best.id]
            capacity -= 1
        return out

    async def _maintenance(self, swarm: Swarm, idle: list[TurtleRecord]) -> None:
        for r in idle:
            kind = self.executor.pending_maintenance.pop(r.id, None) or maintenance_need(r, swarm.policies)
            if kind is None or self.tasks.open_maintenance(r.id) is not None:
                continue
            if kind not in self.skills:
                continue
            t = await self.tasks.add_maintenance(swarm.id, r.id, kind)
            log.info("turtle %s gets %s (%s)", r.id, kind, t.id)
