"""Graph patches, validation and graph helpers (ARCHITECTURE 7.1).

A patch is a list of operations applied atomically to a graph at a known `base_version`. Applying it checks the
version, the skills and their parameters, and that the graph stays acyclic; on any error nothing changes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import Field

from taas.core import Conflict, NotFound, TaasModel, ValidationFailed, new_id
from taas.skills import Requirements, SkillRegistry, TaskSpec
from taas.tasks.models import ACTIVE, CreatedBy, Task, TaskGraph


class AddTask(TaasModel):
    op: Literal["add_task"] = "add_task"
    task: TaskSpec


class RemoveTask(TaasModel):
    op: Literal["remove_task"] = "remove_task"
    task_id: str
    bridge: bool = True
    """Tasks that depended on the removed one inherit its dependencies, so the order is kept."""


class UpdateTask(TaasModel):
    op: Literal["update_task"] = "update_task"
    task_id: str
    title: str | None = None
    params: dict[str, Any] | None = None
    requirements: Requirements | None = None
    preferred_turtle: int | None = None
    clear_preferred_turtle: bool = False
    max_attempts: int | None = None
    position_hint: tuple[int, int, int] | None = None


class AddEdge(TaasModel):
    op: Literal["add_edge"] = "add_edge"
    task_id: str
    depends_on: str


class RemoveEdge(TaasModel):
    op: Literal["remove_edge"] = "remove_edge"
    task_id: str
    depends_on: str


PatchOp = Annotated[AddTask | RemoveTask | UpdateTask | AddEdge | RemoveEdge, Field(discriminator="op")]


class GraphPatch(TaasModel):
    base_version: int | None = None
    """The graph version the patch was made against; None skips the check (server-side edits)."""
    ops: list[PatchOp] = Field(default_factory=list)


@dataclass
class PatchResult:
    tasks: dict[str, Task]
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    aborted: list[str] = field(default_factory=list)
    """Removed tasks that were assigned or running: the executor must stop them."""
    keys: dict[str, str] = field(default_factory=dict)
    """Spec key → new task id."""


def make_task(
    graph: TaskGraph,
    spec: TaskSpec,
    skills: SkillRegistry,
    *,
    created_by: CreatedBy,
    now: int,
    keys: Mapping[str, str],
    seq: int,
    default_max_attempts: int = 3,
) -> Task:
    """A new task from a spec: the skill must exist and the parameters must validate."""
    sd = skills.get(spec.skill)
    params = sd.validate(spec.params)
    base = sd.requirements()
    req = spec.requirements or Requirements()
    merged = Requirements(
        capabilities=sorted(set(base.capabilities) | set(req.capabilities)),
        min_fuel=max(base.min_fuel, req.min_fuel),
        free_slots=max(base.free_slots, req.free_slots),
        items=dict(req.items),
    )
    deps = [keys.get(d, d) for d in spec.depends_on]
    return Task(
        id=new_id("task"),
        graph_id=graph.id,
        swarm_id=graph.swarm_id,
        title=spec.title,
        skill=spec.skill,
        params=params.model_dump(mode="json"),
        depends_on=list(dict.fromkeys(deps)),
        requirements=merged,
        preferred_turtle=spec.preferred_turtle,
        same_turtle_as=keys.get(spec.same_turtle_as, spec.same_turtle_as) if spec.same_turtle_as else None,
        max_attempts=spec.max_attempts or default_max_attempts,
        position_hint=spec.position_hint or sd.hint_for(params),
        created_by=created_by,
        key=spec.key,
        seq=seq,
        created_at=now,
        status="pending",
    )


def apply_patch(
    graph: TaskGraph,
    patch: GraphPatch,
    skills: SkillRegistry,
    *,
    created_by: CreatedBy = "operator",
    now: int,
    default_max_attempts: int = 3,
) -> PatchResult:
    """Applies `patch` to a copy of the graph's tasks. Raises `Conflict` on a version mismatch or an edit a running
    task can't take, `NotFound` for unknown task ids, `ValidationFailed` for bad skills, parameters or cycles."""
    if patch.base_version is not None and patch.base_version != graph.version:
        raise Conflict(
            f"graph {graph.id} is at version {graph.version}, the patch was made against {patch.base_version}",
            details={"graph_id": graph.id, "version": graph.version, "base_version": patch.base_version},
        )
    tasks = {k: v.model_copy(deep=True) for k, v in graph.tasks.items()}
    res = PatchResult(tasks=tasks)
    keys = {t.key: t.id for t in tasks.values() if t.key}
    seq = graph.next_seq

    def get(task_id: str) -> Task:
        t = tasks.get(keys.get(task_id, task_id))
        if t is None:
            raise NotFound(f"task {task_id} not in graph {graph.id}", details={"task_id": task_id})
        return t

    for op in patch.ops:
        if isinstance(op, AddTask):
            t = make_task(
                graph,
                op.task,
                skills,
                created_by=created_by,
                now=now,
                keys=keys,
                seq=seq,
                default_max_attempts=default_max_attempts,
            )
            seq += 1
            tasks[t.id] = t
            if t.key:
                if t.key in keys:
                    raise ValidationFailed(f"duplicate task key {t.key!r}", details={"key": t.key})
                keys[t.key] = t.id
                res.keys[t.key] = t.id
            res.added.append(t.id)
        elif isinstance(op, RemoveTask):
            t = get(op.task_id)
            del tasks[t.id]
            if t.key:
                keys.pop(t.key, None)
            for other in tasks.values():
                if t.id in other.depends_on:
                    deps = [d for d in other.depends_on if d != t.id]
                    if op.bridge:
                        deps.extend(d for d in t.depends_on if d not in deps)
                    other.depends_on = deps
                    _mark(res.updated, other.id)
                if other.same_turtle_as == t.id:
                    other.same_turtle_as = None
            if t.id in res.added:
                res.added.remove(t.id)
            else:
                res.removed.append(t.id)
                if t.status in ACTIVE:
                    res.aborted.append(t.id)
        elif isinstance(op, UpdateTask):
            t = get(op.task_id)
            changes_work = op.params is not None or op.requirements is not None
            if changes_work and t.status in ACTIVE:
                raise Conflict(
                    f"task {t.id} is {t.status}: pause it before changing its parameters", details={"task_id": t.id}
                )
            if op.title is not None:
                t.title = op.title
            if op.params is not None:
                sd = skills.get(t.skill)
                p = sd.validate(op.params)
                t.params = p.model_dump(mode="json")
                t.position_hint = op.position_hint or sd.hint_for(p)
                t.checkpoint = None
            elif op.position_hint is not None:
                t.position_hint = op.position_hint
            if op.requirements is not None:
                t.requirements = op.requirements
            if op.preferred_turtle is not None:
                t.preferred_turtle = op.preferred_turtle
            if op.clear_preferred_turtle:
                t.preferred_turtle = None
            if op.max_attempts is not None:
                t.max_attempts = op.max_attempts
            _mark(res.updated, t.id)
        elif isinstance(op, AddEdge):
            t, dep = get(op.task_id), get(op.depends_on)
            if dep.id == t.id:
                raise ValidationFailed("a task can't depend on itself", details={"task_id": t.id})
            if dep.id not in t.depends_on:
                t.depends_on.append(dep.id)
                _mark(res.updated, t.id)
        else:
            t, dep = get(op.task_id), get(op.depends_on)
            if dep.id in t.depends_on:
                t.depends_on.remove(dep.id)
                _mark(res.updated, t.id)
    validate_tasks(tasks)
    res.updated = [i for i in res.updated if i in tasks and i not in res.added]
    graph_seq = seq
    res.tasks = tasks
    graph.next_seq = graph_seq
    return res


def _mark(lst: list[str], task_id: str) -> None:
    if task_id not in lst:
        lst.append(task_id)


def validate_tasks(tasks: Mapping[str, Task]) -> None:
    """Every dependency exists and the graph is acyclic."""
    for t in tasks.values():
        for d in t.depends_on:
            if d not in tasks:
                raise ValidationFailed(
                    f"task {t.id} depends on unknown task {d}", details={"task_id": t.id, "depends_on": d}
                )
        if t.same_turtle_as is not None and t.same_turtle_as not in tasks:
            raise ValidationFailed(f"task {t.id}: same_turtle_as refers to unknown task {t.same_turtle_as}")
    cycle = find_cycle(tasks)
    if cycle:
        raise ValidationFailed(f"the graph has a cycle: {' -> '.join(cycle)}", details={"cycle": cycle})


def find_cycle(tasks: Mapping[str, Task]) -> list[str] | None:
    white, grey, black = 0, 1, 2
    color = dict.fromkeys(tasks, white)
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        color[n] = grey
        stack.append(n)
        for d in tasks[n].depends_on:
            if color.get(d) == grey:
                return [*stack[stack.index(d) :], d]
            if color.get(d) == white:
                found = visit(d)
                if found:
                    return found
        stack.pop()
        color[n] = black
        return None

    for n in sorted(tasks):
        if color[n] == white:
            found = visit(n)
            if found:
                return found
    return None


def depths(tasks: Mapping[str, Task]) -> dict[str, int]:
    """Critical-path depth: the longest chain of tasks that wait (transitively) on each task, counting itself."""
    dependents: dict[str, list[str]] = {k: [] for k in tasks}
    for t in tasks.values():
        for d in t.depends_on:
            if d in dependents:
                dependents[d].append(t.id)
    memo: dict[str, int] = {}

    def depth(n: str) -> int:
        if n not in memo:
            memo[n] = 0  # guards against cycles in unvalidated input
            memo[n] = 1 + max((depth(c) for c in dependents[n]), default=0)
        return memo[n]

    return {k: depth(k) for k in tasks}


def specs_to_patch(specs: Iterable[TaskSpec]) -> GraphPatch:
    return GraphPatch(ops=[AddTask(task=s) for s in specs])
