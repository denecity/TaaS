"""Executor: runs one skill per assigned task and maps its outcome to a task status (ARCHITECTURE 7.4).

- return → `done` with the result
- `NeedsHelp` → `blocked`
- `MaintenanceNeeded` → back to `ready` (no attempt used); the scheduler gives the turtle a refuel/unload task first
- `TurtleOffline` → back to `ready` (no attempt used)
- any other exception → `failed`, retried while attempts remain
- cancellation → the in-flight firmware request is aborted (the gateway does that when its waiter is cancelled)
  and the task becomes `paused` or `cancelled`; on server shutdown it is left `running` and resumes after restart
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from taas.coord import ReservationTable
from taas.core import Clock, Conflict, NeedsHelp, NotFound, TurtleOffline
from taas.drivers import Driver
from taas.fleet import FleetService
from taas.skills import MaintenanceNeeded, SkillContext, SkillRegistry, TaskSpec
from taas.swarms import SwarmService
from taas.tasks.service import TaskService
from taas.world import ObservedRegistry, ProfileService, WorldService

log = logging.getLogger("taas.tasks.executor")

DriverProvider = Callable[[int], Driver]


def jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value


class Executor:
    def __init__(  # noqa: PLR0917
        self,
        clock: Clock,
        tasks: TaskService,
        fleet: FleetService,
        swarms: SwarmService,
        skills: SkillRegistry,
        world: WorldService,
        registry: ObservedRegistry,
        reservations: ReservationTable,
        profiles: ProfileService,
        drivers: DriverProvider,
        *,
        services: Any = None,
        on_finished: Callable[[str | None], None] = lambda _swarm: None,
    ) -> None:
        self.clock = clock
        self.tasks = tasks
        self.fleet = fleet
        self.swarms = swarms
        self.skills = skills
        self.world = world
        self.registry = registry
        self.reservations = reservations
        self.profiles = profiles
        self.drivers = drivers
        self.services = services
        self.on_finished = on_finished
        self.running: dict[str, asyncio.Task[None]] = {}
        self.turtle_of: dict[str, int] = {}
        self.pending_maintenance: dict[int, str] = {}
        """Turtle → `refuel`/`unload`, set when a skill stopped for maintenance."""
        self._abort_reason: dict[str, str] = {}
        self._stopping = False
        tasks.abort_handlers.append(self.abort)

    @property
    def busy_turtles(self) -> set[int]:
        return set(self.turtle_of.values())

    def start(self, task_id: str, turtle_id: int) -> None:
        if task_id in self.running:
            raise RuntimeError(f"task {task_id} is already running")
        self.turtle_of[task_id] = turtle_id
        self.running[task_id] = asyncio.get_running_loop().create_task(
            self._run(task_id, turtle_id), name=f"task-{task_id}"
        )

    def abort(self, task_id: str, reason: str) -> None:
        """Stops a running task; `reason` is `paused`, `cancelled` or `removed`."""
        job = self.running.get(task_id)
        if job is None:
            return
        self._abort_reason[task_id] = reason
        job.cancel()

    async def stop(self) -> None:
        """Server shutdown: stops every skill and leaves its task `running`, to resume after a restart."""
        self._stopping = True
        jobs = list(self.running.values())
        for job in jobs:
            job.cancel()
        for job in jobs:
            with contextlib.suppress(asyncio.CancelledError):
                await job

    async def wait_idle(self) -> None:
        while self.running:
            await asyncio.gather(*self.running.values(), return_exceptions=True)

    def _context(self, task_id: str, turtle_id: int, driver: Driver) -> SkillContext:
        t = self.tasks.task(task_id)

        async def progress(fraction: float, note: str | None) -> None:
            await self.tasks.report_progress(task_id, fraction, note, turtle_id)

        async def checkpoint(state: dict[str, Any]) -> None:
            await self.tasks.save_checkpoint(task_id, jsonable(state))

        async def spawn(spec: TaskSpec) -> str:
            return await self.tasks.spawn(task_id, spec)

        return SkillContext(
            turtle=driver,
            clock=self.clock,
            world=self.world,
            registry=self.registry,
            reservations=self.reservations,
            fleet=self.fleet,
            swarms=self.swarms,
            skills=self.skills,
            profile=self.profiles,
            swarm=self.swarms.find(t.swarm_id),
            task_id=task_id,
            graph_id=t.graph_id,
            restored=t.checkpoint,
            progress=progress,
            checkpoint=checkpoint,
            spawn=spawn,
            services=self.services,
        )

    async def _run(self, task_id: str, turtle_id: int) -> None:
        swarm_id: str | None = None
        try:
            await self._execute(task_id, turtle_id)
        except (NotFound, Conflict) as e:
            log.info("task %s changed while it ran: %s", task_id, e.message)
        finally:
            self.reservations.release(turtle_id, kinds={"path", "dig", "work_area"})
            self.running.pop(task_id, None)
            self.turtle_of.pop(task_id, None)
            self._abort_reason.pop(task_id, None)
            t = self.tasks.find_task(task_id)
            swarm_id = t.swarm_id if t is not None else None
            rec = self.fleet.find(turtle_id)
            if not self._stopping and rec is not None and rec.current_task_id == task_id and rec.online:
                self.fleet.set_status(turtle_id, "idle")
            self.on_finished(swarm_id)

    async def _execute(self, task_id: str, turtle_id: int) -> None:
        try:
            t = await self.tasks.mark_running(task_id, turtle_id)
            self.fleet.set_status(turtle_id, "busy", task_id)
            sd = self.skills.get(t.skill)
            params = sd.validate(t.params)
            driver = self.drivers(turtle_id)
            ctx = self._context(task_id, turtle_id, driver)
            ctx.walker.occupy_here()
            result = await sd.fn(ctx, params)
            await self.tasks.finish(task_id, jsonable(result))
        except asyncio.CancelledError:
            reason = self._abort_reason.pop(task_id, None)
            if self._stopping or reason is None:
                log.info("task %s stopped by shutdown; it resumes after a restart", task_id)
            elif reason in ("paused", "cancelled"):
                await self.tasks.stopped(task_id, "paused" if reason == "paused" else "cancelled")
        except MaintenanceNeeded as e:
            kind = str(e.details.get("kind") or "refuel")
            self.pending_maintenance[turtle_id] = kind
            log.info("task %s: turtle %s needs %s: %s", task_id, turtle_id, kind, e.message)
            await self.tasks.requeue(task_id, f"maintenance: {e.message}")
        except NeedsHelp as e:
            log.info("task %s blocked: %s", task_id, e.message)
            await self.tasks.block(task_id, e)
        except TurtleOffline as e:
            log.info("task %s: turtle %s went offline", task_id, turtle_id)
            await self.tasks.requeue(task_id, e.message)
        except Exception as e:
            log.exception("task %s failed", task_id)
            await self.tasks.fail(task_id, e)
