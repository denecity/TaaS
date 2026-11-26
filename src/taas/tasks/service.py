"""TaskService: goals, task graphs and task state (ARCHITECTURE 6.3, 7.1, 7.2).

Every change is written to the database when it happens and published on the bus. On start, tasks that were
assigned or running when the server stopped go back to `ready` with their checkpoint, so they resume.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import Any

from taas.core import Bus, Clock, Conflict, NotFound, TaasError, ValidationFailed, new_id
from taas.db import Repositories
from taas.fleet import FleetService
from taas.skills import SkillRegistry, TaskSpec
from taas.swarms import SwarmService
from taas.tasks.expanders import ExpandContext, ExpanderRegistry
from taas.tasks.graph import AddTask, GraphPatch, apply_patch, depths, specs_to_patch
from taas.tasks.models import (
    ACTIVE,
    MAINTENANCE_KIND,
    MAINTENANCE_PRIORITY,
    OPEN_GOAL,
    TASK_TOPICS,
    TRANSITIONS,
    CreatedBy,
    Goal,
    GoalUpdated,
    GraphUpdated,
    Task,
    TaskError,
    TaskGraph,
    TaskProgressed,
    TaskStatus,
    TaskUpdated,
)
from taas.world import WorldService

log = logging.getLogger("taas.tasks")

AbortHandler = Callable[[str, str], None]
"""`(task_id, reason)` with reason `paused`, `cancelled` or `removed`."""
KEEP_MAINTENANCE = 20
"""Finished maintenance tasks kept per swarm."""


class TaskService:
    def __init__(  # noqa: PLR0917
        self,
        clock: Clock,
        bus: Bus,
        repos: Repositories | None,
        skills: SkillRegistry,
        expanders: ExpanderRegistry,
        swarms: SwarmService,
        fleet: FleetService,
        world: WorldService | None = None,
        services: Any = None,
    ) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(TASK_TOPICS)
        self.repos = repos
        self.skills = skills
        self.expanders = expanders
        self.swarms = swarms
        self.fleet = fleet
        self.world = world
        self.services = services
        self.goals: dict[str, Goal] = {}
        self.graphs: dict[str, TaskGraph] = {}
        self._graph_of: dict[str, str] = {}
        self.abort_handlers: list[AbortHandler] = []
        self.resumed_after_restart: list[str] = []

    # -- lifecycle

    async def start(self) -> None:
        if self.repos is None:
            return
        for doc in await self.repos.goals.all():
            g = Goal.load(doc)
            self.goals[g.id] = g
        for doc in await self.repos.graphs.all():
            gr = TaskGraph.load(doc)
            self.graphs[gr.id] = gr
        for doc in await self.repos.tasks.all():
            t = Task.load(doc)
            gr = self.graphs.get(t.graph_id)
            if gr is None:
                log.warning("task %s belongs to missing graph %s; dropped", t.id, t.graph_id)
                continue
            gr.tasks[t.id] = t
            self._graph_of[t.id] = gr.id
        for gr in self.graphs.values():
            for t in list(gr.tasks.values()):
                if t.status in ACTIVE:
                    prev = t.status
                    t.status = "ready"
                    t.assigned_turtle = None
                    self.resumed_after_restart.append(t.id)
                    await self._save(t, prev, event="resumed_after_restart", data={"checkpoint": t.checkpoint})

    async def stop(self) -> None:
        """Nothing to flush: every change is written when it happens."""

    # -- queries

    def goal(self, goal_id: str) -> Goal:
        g = self.goals.get(goal_id)
        if g is None:
            raise NotFound(f"goal {goal_id} not found", details={"goal_id": goal_id})
        return g

    def graph(self, graph_id: str) -> TaskGraph:
        g = self.graphs.get(graph_id)
        if g is None:
            raise NotFound(f"graph {graph_id} not found", details={"graph_id": graph_id})
        return g

    async def versions(self, graph_id: str) -> list[dict[str, Any]]:
        """Every version of a graph, oldest first: `{version, t, author, patch}` (the first holds the created specs)."""
        self.graph(graph_id)
        return await self.repos.graph_versions.list(graph_id) if self.repos is not None else []

    def task(self, task_id: str) -> Task:
        gid = self._graph_of.get(task_id)
        t = self.graphs[gid].tasks.get(task_id) if gid in self.graphs else None
        if t is None:
            raise NotFound(f"task {task_id} not found", details={"task_id": task_id})
        return t

    def find_task(self, task_id: str) -> Task | None:
        try:
            return self.task(task_id)
        except NotFound:
            return None

    def goal_of(self, task: Task) -> Goal:
        return self.goal(self.graph(task.graph_id).goal_id)

    def list_goals(self, swarm_id: str | None = None, *, include_maintenance: bool = False) -> list[Goal]:
        return sorted(
            (
                g
                for g in self.goals.values()
                if (swarm_id is None or g.swarm_id == swarm_id) and (include_maintenance or g.kind != MAINTENANCE_KIND)
            ),
            key=lambda g: g.created_at,
        )

    def tasks_of_swarm(self, swarm_id: str) -> Iterator[Task]:
        for gr in self.graphs.values():
            if gr.swarm_id == swarm_id:
                yield from gr.tasks.values()

    def schedulable(self, swarm_id: str) -> list[tuple[Task, int]]:
        """Ready tasks of the swarm's open goals with their critical-path depth, best first."""
        out: list[tuple[Task, int]] = []
        for gr in self.graphs.values():
            if gr.swarm_id != swarm_id:
                continue
            goal = self.goals.get(gr.goal_id)
            if goal is None or goal.status not in OPEN_GOAL:
                continue
            d = depths(gr.tasks)
            out.extend((t, d[t.id]) for t in gr.tasks.values() if t.status == "ready")
        out.sort(key=lambda td: (-td[0].priority, -td[1], td[0].created_at, td[0].seq))
        return out

    def active_count(self, swarm_id: str) -> int:
        return sum(1 for t in self.tasks_of_swarm(swarm_id) if t.status in ACTIVE)

    def open_maintenance(self, turtle_id: int) -> Task | None:
        """The turtle's maintenance task that isn't finished yet, if any."""
        for gr in self.graphs.values():
            goal = self.goals.get(gr.goal_id)
            if goal is None or goal.kind != MAINTENANCE_KIND:
                continue
            for t in gr.tasks.values():
                if t.required_turtle == turtle_id and t.status not in ("done", "cancelled", "failed"):
                    return t
        return None

    # -- persistence

    async def _save(
        self,
        t: Task,
        previous: TaskStatus | None = None,
        *,
        event: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        now = self.clock.now_ms()
        if self.repos is not None:
            await self.repos.tasks.put(
                t.id,
                t.dump(),
                t=now,
                graph_id=t.graph_id,
                swarm_id=t.swarm_id,
                status=t.status,
                assigned_turtle=t.assigned_turtle,
            )
            if event is not None:
                await self.repos.task_log.add(t.id, t.graph_id, t=now, event=event, data=data or {})
        gr = self.graphs.get(t.graph_id)
        self.bus.publish(
            "task.updated",
            TaskUpdated(task=t.model_copy(deep=True), goal_id=gr.goal_id if gr else "", previous_status=previous),
        )

    async def _save_graph(self, gr: TaskGraph) -> None:
        if self.repos is not None:
            await self.repos.graphs.put(
                gr.id, gr.dump(), t=self.clock.now_ms(), goal_id=gr.goal_id, swarm_id=gr.swarm_id, version=gr.version
            )

    async def _save_goal(self, g: Goal) -> None:
        g.updated_at = self.clock.now_ms()
        if self.repos is not None:
            await self.repos.goals.put(
                g.id,
                g.dump(),
                t=g.updated_at,
                swarm_id=g.swarm_id,
                kind=g.kind,
                status=g.status,
                created_at=g.created_at,
            )
        self.bus.publish("goal.updated", GoalUpdated(goal=g.model_copy(deep=True)))

    async def task_log(self, task_id: str, limit: int = 500) -> list[dict[str, Any]]:
        return await self.repos.task_log.for_task(task_id, limit) if self.repos is not None else []

    # -- goals

    async def create_goal(
        self,
        swarm_id: str,
        kind: str,
        params: dict[str, Any],
        *,
        title: str | None = None,
        created_by: CreatedBy = "operator",
    ) -> Goal:
        """Expands a goal into a draft graph. Nothing runs until `commit`."""
        swarm = self.swarms.get(swarm_id)
        if kind == MAINTENANCE_KIND:
            raise ValidationFailed("maintenance goals are created by the scheduler")
        ex = self.expanders.get(kind)
        p = ex.validate(params)
        ctx = ExpandContext(
            swarm=swarm,
            turtles=self.fleet.in_swarm(swarm_id),
            skills=self.skills,
            world=self.world,
            has_storage=bool(self.swarms.containers_for(swarm_id, "storage")),
            services=self.services,
        )
        specs = await ex.expand(p, ctx)
        return await self._new_goal(
            swarm_id,
            kind,
            p.model_dump(mode="json"),
            specs,
            title=title or kind.replace("_", " "),
            created_by=created_by,
        )

    async def _new_goal(
        self,
        swarm_id: str,
        kind: str,
        params: dict[str, Any],
        specs: list[TaskSpec],
        *,
        title: str,
        created_by: CreatedBy,
        status: str = "draft",
    ) -> Goal:
        now = self.clock.now_ms()
        goal = Goal.model_validate(
            {
                "id": new_id("goal"),
                "swarm_id": swarm_id,
                "kind": kind,
                "title": title,
                "params": params,
                "status": status,
                "graph_id": new_id("graph"),
                "created_by": created_by,
                "created_at": now,
            }
        )
        graph = TaskGraph(id=goal.graph_id, goal_id=goal.id, swarm_id=swarm_id)
        max_attempts = self.swarms.get(swarm_id).policies.max_attempts
        res = apply_patch(
            graph,
            specs_to_patch(specs),
            self.skills,
            created_by="expander" if created_by != "scheduler" else "scheduler",
            now=now,
            default_max_attempts=max_attempts,
        )
        graph.tasks = res.tasks
        self.goals[goal.id] = goal
        self.graphs[graph.id] = graph
        await self._save_graph(graph)
        await self._save_goal(goal)
        for t in graph.tasks.values():
            self._graph_of[t.id] = graph.id
            await self._save(t, None, event="created", data={"by": t.created_by})
        if self.repos is not None:
            await self.repos.graph_versions.add(
                graph.id,
                graph.version,
                t=now,
                author=created_by,
                patch={"ops": [s.model_dump(mode="json") for s in specs]},
            )
        self.bus.publish(
            "graph.updated",
            GraphUpdated(
                graph_id=graph.id,
                goal_id=goal.id,
                swarm_id=swarm_id,
                version=graph.version,
                added=list(graph.tasks),
                author=created_by,
            ),
        )
        return goal

    async def commit(self, goal_id: str) -> Goal:
        """Draft → planned: the scheduler starts handing out its tasks."""
        g = self.goal(goal_id)
        if g.status != "draft":
            raise Conflict(f"goal {goal_id} is {g.status}, not draft", details={"goal_id": goal_id})
        g.status = "planned"
        await self._save_goal(g)
        await self.promote(g.swarm_id)
        return g

    async def pause_goal(self, goal_id: str) -> Goal:
        g = self.goal(goal_id)
        if g.status not in OPEN_GOAL:
            raise Conflict(f"goal {goal_id} is {g.status}", details={"goal_id": goal_id})
        g.status = "paused"
        await self._save_goal(g)
        for t in list(self.graph(g.graph_id).tasks.values()):
            if t.status in ACTIVE:
                self._abort(t.id, "paused")
        return g

    async def resume_goal(self, goal_id: str) -> Goal:
        g = self.goal(goal_id)
        if g.status != "paused":
            raise Conflict(f"goal {goal_id} is {g.status}, not paused", details={"goal_id": goal_id})
        gr = self.graph(g.graph_id)
        g.status = "running" if any(t.started_at for t in gr.tasks.values()) else "planned"
        await self._save_goal(g)
        for t in list(gr.tasks.values()):
            if t.status == "paused":
                await self._set(t, "pending", event="resumed")
        await self.promote(g.swarm_id)
        return g

    async def cancel_goal(self, goal_id: str) -> Goal:
        g = self.goal(goal_id)
        if g.status in ("done", "cancelled"):
            return g
        g.status = "cancelled"
        await self._save_goal(g)
        for t in list(self.graph(g.graph_id).tasks.values()):
            if t.status in ACTIVE:
                self._abort(t.id, "cancelled")
            elif not t.terminal:
                await self._set(t, "cancelled", event="cancelled")
        return g

    async def delete_goal(self, goal_id: str) -> None:
        g = self.goal(goal_id)
        gr = self.graph(g.graph_id)
        if any(t.status in ACTIVE for t in gr.tasks.values()):
            raise Conflict(f"goal {goal_id} has running tasks; cancel it first", details={"goal_id": goal_id})
        for tid in gr.tasks:
            self._graph_of.pop(tid, None)
        del self.graphs[gr.id]
        del self.goals[g.id]
        if self.repos is not None:
            async with self.repos.db.transaction() as tx:
                await self.repos.tasks.delete_graph(gr.id, tx=tx)
                await self.repos.graphs.delete(gr.id, tx=tx)
                await self.repos.goals.delete(g.id, tx=tx)
        self.bus.publish("goal.updated", GoalUpdated(goal=g, deleted=True))

    async def _refresh_goal(self, graph_id: str) -> None:
        gr = self.graphs.get(graph_id)
        g = self.goals.get(gr.goal_id) if gr else None
        if gr is None or g is None or g.kind == MAINTENANCE_KIND or g.status in ("draft", "paused", "cancelled"):
            return
        tasks = list(gr.tasks.values())
        status = g.status
        if tasks and all(t.terminal for t in tasks):
            status = "done" if any(t.status == "done" for t in tasks) else "cancelled"
        elif any(t.status == "failed" for t in tasks) and not any(t.status in ("ready", *ACTIVE) for t in tasks):
            status = "failed"
        elif any(t.started_at for t in tasks):
            status = "running"
        else:
            status = "planned"
        if status != g.status:
            g.status = status
            await self._save_goal(g)

    # -- graph edits

    async def patch(
        self, graph_id: str, patch: GraphPatch, *, author: str = "operator", created_by: CreatedBy = "operator"
    ) -> GraphUpdated:
        """Applies a structural edit atomically and bumps the graph version. Removed running tasks are aborted."""
        gr = self.graph(graph_id)
        now = self.clock.now_ms()
        res = apply_patch(
            gr,
            patch,
            self.skills,
            created_by=created_by,
            now=now,
            default_max_attempts=self.swarms.get(gr.swarm_id).policies.max_attempts,
        )
        gr.tasks = res.tasks
        gr.version += 1
        for tid in res.removed:
            self._graph_of.pop(tid, None)
        for tid in res.added:
            self._graph_of[tid] = gr.id
        await self._save_graph(gr)
        if self.repos is not None:
            await self.repos.graph_versions.add(
                gr.id, gr.version, t=now, author=author, patch=patch.model_dump(mode="json")
            )
            for tid in res.removed:
                await self.repos.tasks.delete(tid)
                await self.repos.task_log.add(tid, gr.id, t=now, event="removed", data={"author": author})
        for tid in res.added:
            await self._save(gr.tasks[tid], None, event="created", data={"by": created_by, "author": author})
        for tid in res.updated:
            await self._save(gr.tasks[tid], gr.tasks[tid].status, event="updated", data={"author": author})
        for tid in res.aborted:
            self._abort(tid, "removed")
        upd = GraphUpdated(
            graph_id=gr.id,
            goal_id=gr.goal_id,
            swarm_id=gr.swarm_id,
            version=gr.version,
            added=res.added,
            removed=res.removed,
            updated=res.updated,
            author=author,
        )
        self.bus.publish("graph.updated", upd)
        await self.promote(gr.swarm_id)
        await self._refresh_goal(gr.id)
        return upd

    async def spawn(self, parent_task_id: str, spec: TaskSpec) -> str:
        """`ctx.spawn`: adds a task to the parent's graph (created by a skill)."""
        parent = self.task(parent_task_id)
        upd = await self.patch(
            parent.graph_id, GraphPatch(ops=[AddTask(task=spec)]), author=f"task:{parent_task_id}", created_by="skill"
        )
        return upd.added[0]

    # -- status changes

    async def _set(
        self, t: Task, status: TaskStatus, *, event: str | None = None, data: dict[str, Any] | None = None
    ) -> None:
        prev = t.status
        if status != prev and status not in TRANSITIONS[prev]:
            raise Conflict(
                f"task {t.id} can't go from {prev} to {status}", details={"task_id": t.id, "from": prev, "to": status}
            )
        t.status = status
        if status not in ACTIVE:
            t.assigned_turtle = None
        if status in ("done", "failed", "cancelled", "blocked"):
            t.finished_at = self.clock.now_ms()
        await self._save(t, prev, event=event or status, data=data)
        if status in ("done", "cancelled", "pending", "ready"):
            await self.promote(t.swarm_id)
        await self._refresh_goal(t.graph_id)

    async def promote(self, swarm_id: str | None = None) -> int:
        """`pending` tasks whose dependencies are all done become `ready`; `ready` tasks whose dependencies were
        reopened go back to `pending`. Returns how many tasks changed."""
        changed = 0
        for gr in list(self.graphs.values()):
            if swarm_id is not None and gr.swarm_id != swarm_id:
                continue
            for t in list(gr.tasks.values()):
                deps_done = all(gr.tasks[d].status == "done" for d in t.depends_on if d in gr.tasks)
                if t.status == "pending" and deps_done:
                    t.status = "ready"
                    await self._save(t, "pending", event="ready")
                    changed += 1
                elif t.status == "ready" and not deps_done:
                    t.status = "pending"
                    await self._save(t, "ready", event="pending")
                    changed += 1
        return changed

    async def assign(self, task_id: str, turtle_id: int) -> Task:
        t = self.task(task_id)
        if t.status != "ready":
            raise Conflict(f"task {task_id} is {t.status}, not ready", details={"task_id": task_id})
        t.status = "assigned"
        t.assigned_turtle = turtle_id
        await self._save(t, "ready", event="assigned", data={"turtle_id": turtle_id})
        return t

    async def mark_running(self, task_id: str, turtle_id: int) -> Task:
        t = self.task(task_id)
        prev = t.status
        if prev != "assigned":
            raise Conflict(f"task {task_id} is {prev}, not assigned", details={"task_id": task_id})
        t.status = "running"
        t.assigned_turtle = turtle_id
        t.last_turtle = turtle_id
        t.attempts += 1
        t.started_at = t.started_at or self.clock.now_ms()
        await self._save(t, prev, event="running", data={"turtle_id": turtle_id, "attempt": t.attempts})
        await self._refresh_goal(t.graph_id)
        return t

    async def finish(self, task_id: str, result: Any) -> None:
        t = self.task(task_id)
        t.result = result
        t.progress = 1.0
        t.error = None
        await self._set(t, "done", data={"result": result})

    def _error(self, e: BaseException) -> TaskError:
        if isinstance(e, TaasError):
            return TaskError(code=e.code, message=e.message, details=e.details, t=self.clock.now_ms())
        return TaskError(code=type(e).__name__, message=str(e) or type(e).__name__, t=self.clock.now_ms())

    async def block(self, task_id: str, e: BaseException) -> None:
        t = self.task(task_id)
        t.error = self._error(e)
        await self._set(t, "blocked", data=t.error.model_dump())

    async def fail(self, task_id: str, e: BaseException) -> None:
        """Failed: back to `ready` while attempts remain, otherwise `failed`."""
        t = self.task(task_id)
        t.error = self._error(e)
        if t.attempts < t.max_attempts:
            await self._set(t, "ready", event="retry", data=t.error.model_dump() | {"attempt": t.attempts})
        else:
            await self._set(t, "failed", data=t.error.model_dump())

    async def requeue(self, task_id: str, reason: str, *, refund_attempt: bool = True) -> None:
        """Back to `ready` without using up an attempt (maintenance, turtle went offline)."""
        t = self.task(task_id)
        if refund_attempt and t.attempts > 0:
            t.attempts -= 1
        await self._set(t, "ready", event="requeued", data={"reason": reason})

    async def stopped(self, task_id: str, status: TaskStatus) -> None:
        """The executor stopped a task on request (`paused` or `cancelled`)."""
        t = self.find_task(task_id)
        if t is not None and t.status in ACTIVE:
            await self._set(t, status)

    async def report_progress(self, task_id: str, fraction: float, note: str | None, turtle_id: int | None) -> None:
        t = self.task(task_id)
        t.progress = fraction
        t.progress_note = note
        await self._save(t, t.status)
        self.bus.publish(
            "task.progress",
            TaskProgressed(task_id=t.id, graph_id=t.graph_id, turtle_id=turtle_id, progress=fraction, note=note),
        )

    async def save_checkpoint(self, task_id: str, state: dict[str, Any]) -> None:
        t = self.task(task_id)
        t.checkpoint = state
        await self._save(t, t.status)

    def _abort(self, task_id: str, reason: str) -> None:
        for h in self.abort_handlers:
            h(task_id, reason)

    # -- operator actions on one task

    async def pause_task(self, task_id: str) -> Task:
        t = self.task(task_id)
        if t.status in ACTIVE:
            self._abort(t.id, "paused")
        elif t.status in ("pending", "ready"):
            await self._set(t, "paused")
        else:
            raise Conflict(f"task {task_id} is {t.status}", details={"task_id": task_id})
        return t

    async def resume_task(self, task_id: str) -> Task:
        t = self.task(task_id)
        if t.status != "paused":
            raise Conflict(f"task {task_id} is {t.status}, not paused", details={"task_id": task_id})
        await self._set(t, "pending", event="resumed")
        return t

    async def cancel_task(self, task_id: str) -> Task:
        t = self.task(task_id)
        if t.status in ACTIVE:
            self._abort(t.id, "cancelled")
        elif not t.terminal:
            await self._set(t, "cancelled")
        return t

    async def retry_task(self, task_id: str, *, reset_checkpoint: bool = False) -> Task:
        """A failed, blocked, cancelled or done task runs again (attempts start over)."""
        t = self.task(task_id)
        if t.status in ACTIVE or t.status in ("pending", "ready"):
            raise Conflict(f"task {task_id} is {t.status}", details={"task_id": task_id})
        t.attempts = 0
        t.error = None
        if reset_checkpoint:
            t.checkpoint = None
            t.progress = None
        await self._set(t, "pending", event="retry_requested")
        g = self.goal_of(t)
        if g.status in ("failed", "done", "cancelled"):
            g.status = "running"
            await self._save_goal(g)
        return t

    async def set_preferred_turtle(self, task_id: str, turtle_id: int | None) -> Task:
        t = self.task(task_id)
        t.preferred_turtle = turtle_id
        await self._save(t, t.status, event="preferred_turtle", data={"turtle_id": turtle_id})
        return t

    # -- maintenance

    async def maintenance_goal(self, swarm_id: str) -> Goal:
        for g in self.goals.values():
            if g.swarm_id == swarm_id and g.kind == MAINTENANCE_KIND:
                return g
        return await self._new_goal(
            swarm_id, MAINTENANCE_KIND, {}, [], title="Maintenance", created_by="scheduler", status="running"
        )

    async def add_maintenance(self, swarm_id: str, turtle_id: int, kind: str) -> Task:
        """A `refuel` or `unload` task that only `turtle_id` may run, ahead of everything else."""
        if kind not in ("refuel", "unload"):
            raise ValidationFailed(f"unknown maintenance kind {kind!r}")
        g = await self.maintenance_goal(swarm_id)
        gr = self.graph(g.graph_id)
        await self._prune_maintenance(gr)
        upd = await self.patch(
            gr.id,
            GraphPatch(ops=[AddTask(task=TaskSpec(title=f"{kind.capitalize()} turtle {turtle_id}", skill=kind))]),
            author="scheduler",
            created_by="scheduler",
        )
        t = gr.tasks[upd.added[0]]
        t.required_turtle = turtle_id
        t.priority = MAINTENANCE_PRIORITY
        await self._save(t, t.status)
        return t

    async def _prune_maintenance(self, gr: TaskGraph) -> None:
        finished = sorted((t for t in gr.tasks.values() if t.terminal), key=lambda t: t.finished_at or 0)
        old = finished[:-KEEP_MAINTENANCE] if len(finished) > KEEP_MAINTENANCE else []
        for t in old:
            del gr.tasks[t.id]
            self._graph_of.pop(t.id, None)
            if self.repos is not None:
                await self.repos.tasks.delete(t.id)
