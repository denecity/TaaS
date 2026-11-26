"""Goals, task graphs, tasks, skills and goal kinds (ARCHITECTURE 13.3)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import Field

from taas.api.deps import Svc
from taas.core import TaasModel
from taas.tasks import Goal, GraphPatch, GraphUpdated, Task, TaskGraph

router = APIRouter(tags=["goals"])


class GoalIn(TaasModel):
    swarm_id: str
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    title: str | None = None


class GraphView(TaasModel):
    """A task graph with its tasks (the stored graph document leaves them out)."""

    id: str
    goal_id: str
    swarm_id: str
    version: int
    tasks: dict[str, Task]

    @classmethod
    def of(cls, gr: TaskGraph) -> GraphView:
        return cls(id=gr.id, goal_id=gr.goal_id, swarm_id=gr.swarm_id, version=gr.version, tasks=dict(gr.tasks))


class GoalView(TaasModel):
    goal: Goal
    graph: GraphView

    @classmethod
    def of(cls, goal: Goal, gr: TaskGraph) -> GoalView:
        return cls(goal=goal, graph=GraphView.of(gr))


class RetryIn(TaasModel):
    reset_checkpoint: bool = False


class AssignIn(TaasModel):
    turtle_id: int | None
    """Preferred turtle (None clears the preference)."""


class TaskLogEntry(TaasModel):
    t: int
    event: str
    data: dict[str, Any] = Field(default_factory=dict)


class SkillInfo(TaasModel):
    name: str
    description: str
    params_schema: dict[str, Any]
    requires: list[str] = Field(default_factory=list)
    sim_supported: bool = True


class GoalKindInfo(TaasModel):
    kind: str
    description: str
    params_schema: dict[str, Any]


@router.get("/goals", response_model=list[Goal])
async def list_goals(svc: Svc, swarm_id: str | None = None, include_maintenance: bool = False) -> list[Goal]:
    return svc.tasks.list_goals(swarm_id, include_maintenance=include_maintenance)


@router.post("/goals", response_model=GoalView, status_code=201)
async def create_goal(svc: Svc, body: GoalIn) -> GoalView:
    """Expands a goal into a draft graph (nothing runs until it is committed)."""
    goal = await svc.tasks.create_goal(body.swarm_id, body.kind, body.params, title=body.title)
    return GoalView.of(goal, svc.tasks.graph(goal.graph_id))


@router.get("/goals/{goal_id}", response_model=GoalView)
async def get_goal(svc: Svc, goal_id: str) -> GoalView:
    goal = svc.tasks.goal(goal_id)
    return GoalView.of(goal, svc.tasks.graph(goal.graph_id))


@router.post("/goals/{goal_id}/commit", response_model=Goal)
async def commit_goal(svc: Svc, goal_id: str) -> Goal:
    return await svc.tasks.commit(goal_id)


@router.post("/goals/{goal_id}/pause", response_model=Goal)
async def pause_goal(svc: Svc, goal_id: str) -> Goal:
    return await svc.tasks.pause_goal(goal_id)


@router.post("/goals/{goal_id}/resume", response_model=Goal)
async def resume_goal(svc: Svc, goal_id: str) -> Goal:
    return await svc.tasks.resume_goal(goal_id)


@router.post("/goals/{goal_id}/cancel", response_model=Goal)
async def cancel_goal(svc: Svc, goal_id: str) -> Goal:
    return await svc.tasks.cancel_goal(goal_id)


@router.delete("/goals/{goal_id}", status_code=204)
async def delete_goal(svc: Svc, goal_id: str) -> Response:
    await svc.tasks.delete_goal(goal_id)
    return Response(status_code=204)


@router.get("/graphs/{graph_id}", response_model=GraphView)
async def get_graph(svc: Svc, graph_id: str) -> GraphView:
    return GraphView.of(svc.tasks.graph(graph_id))


class GraphVersion(TaasModel):
    version: int
    t: int
    author: str
    patch: dict[str, Any]


@router.get("/graphs/{graph_id}/versions", response_model=list[GraphVersion])
async def graph_versions(svc: Svc, graph_id: str) -> list[GraphVersion]:
    """The graph's history: one entry per version with the patch that made it."""
    return [GraphVersion.model_validate(v) for v in await svc.tasks.versions(graph_id)]


@router.patch("/graphs/{graph_id}", response_model=GraphUpdated)
async def patch_graph(svc: Svc, graph_id: str, body: GraphPatch) -> GraphUpdated:
    """Structural edits (add, remove, update tasks and edges); bumps the version. `base_version` guards races."""
    return await svc.tasks.patch(graph_id, body)


@router.get("/tasks/{task_id}", response_model=Task)
async def get_task(svc: Svc, task_id: str) -> Task:
    return svc.tasks.task(task_id)


@router.get("/tasks/{task_id}/log", response_model=list[TaskLogEntry])
async def task_log(svc: Svc, task_id: str, limit: int = 500) -> list[TaskLogEntry]:
    svc.tasks.task(task_id)
    return [TaskLogEntry.model_validate(e) for e in await svc.tasks.task_log(task_id, limit=min(limit, 5000))]


@router.post("/tasks/{task_id}/retry", response_model=Task)
async def retry_task(svc: Svc, task_id: str, body: RetryIn | None = None) -> Task:
    return await svc.tasks.retry_task(task_id, reset_checkpoint=bool(body and body.reset_checkpoint))


@router.post("/tasks/{task_id}/cancel", response_model=Task)
async def cancel_task(svc: Svc, task_id: str) -> Task:
    return await svc.tasks.cancel_task(task_id)


@router.post("/tasks/{task_id}/pause", response_model=Task)
async def pause_task(svc: Svc, task_id: str) -> Task:
    return await svc.tasks.pause_task(task_id)


@router.post("/tasks/{task_id}/resume", response_model=Task)
async def resume_task(svc: Svc, task_id: str) -> Task:
    return await svc.tasks.resume_task(task_id)


@router.post("/tasks/{task_id}/assign", response_model=Task)
async def assign_task(svc: Svc, task_id: str, body: AssignIn) -> Task:
    if body.turtle_id is not None:
        svc.fleet.get(body.turtle_id)
    return await svc.tasks.set_preferred_turtle(task_id, body.turtle_id)


@router.get("/skills", response_model=list[SkillInfo])
async def list_skills(svc: Svc) -> list[SkillInfo]:
    return [SkillInfo.model_validate(d) for d in svc.skills.describe()]


@router.get("/goal-kinds", response_model=list[GoalKindInfo])
async def list_goal_kinds(svc: Svc) -> list[GoalKindInfo]:
    return [GoalKindInfo.model_validate(d) for d in svc.expanders.describe()]
