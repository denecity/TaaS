"""Goals, task graphs and tasks (ARCHITECTURE 6.3, 7.2)."""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import Field

from taas.core import TaasModel, Versioned
from taas.skills import Requirements

GoalStatus = Literal["draft", "planned", "running", "paused", "done", "failed", "cancelled"]
TaskStatus = Literal["pending", "ready", "assigned", "running", "paused", "done", "failed", "cancelled", "blocked"]
CreatedBy = Literal["expander", "operator", "llm", "skill", "scheduler"]

TERMINAL: frozenset[str] = frozenset({"done", "cancelled"})
"""Statuses a task never leaves on its own (an operator can still retry a failed or blocked task)."""
ACTIVE: frozenset[str] = frozenset({"assigned", "running"})
"""Statuses in which the executor owns the task."""
OPEN_GOAL: frozenset[str] = frozenset({"planned", "running"})
"""Goal statuses whose ready tasks the scheduler hands out."""

MAINTENANCE_KIND = "maintenance"
"""The goal kind of each swarm's standing goal for refuel/unload tasks."""

TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"ready", "cancelled", "paused"}),
    "ready": frozenset({"pending", "assigned", "cancelled", "paused"}),
    "assigned": frozenset({"running", "ready", "paused", "cancelled", "failed"}),
    "running": frozenset({"done", "failed", "blocked", "paused", "cancelled", "ready"}),
    "paused": frozenset({"ready", "pending", "cancelled"}),
    "failed": frozenset({"ready", "pending", "cancelled"}),
    "blocked": frozenset({"ready", "pending", "cancelled"}),
    "done": frozenset({"ready", "pending"}),
    "cancelled": frozenset({"ready", "pending"}),
}
"""Allowed task status changes (ARCHITECTURE 7.2). `done`/`cancelled` → `ready` only through an operator retry."""


class TaskError(TaasModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    t: int = 0


class Task(Versioned):
    id: str
    graph_id: str
    swarm_id: str
    title: str
    skill: str
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    requirements: Requirements = Field(default_factory=Requirements)
    preferred_turtle: int | None = None
    required_turtle: int | None = None
    """Only this turtle may run the task (maintenance tasks)."""
    same_turtle_as: str | None = None
    """Run on the turtle that ran this other task (e.g. unload after a mining slice)."""
    priority: int = 0
    """Higher first; maintenance tasks use `MAINTENANCE_PRIORITY`."""
    status: TaskStatus = "pending"
    assigned_turtle: int | None = None
    last_turtle: int | None = None
    attempts: int = 0
    max_attempts: int = 3
    progress: float | None = None
    progress_note: str | None = None
    checkpoint: dict[str, Any] | None = None
    result: Any = None
    error: TaskError | None = None
    created_by: CreatedBy = "expander"
    position_hint: tuple[int, int, int] | None = None
    key: str | None = None
    seq: int = 0
    """Creation order within the graph."""
    created_at: int = 0
    started_at: int | None = None
    finished_at: int | None = None

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL


MAINTENANCE_PRIORITY = 1000


class TaskGraph(Versioned):
    """A goal's tasks. `version` goes up with every structural edit (ARCHITECTURE 7.1). Tasks are stored in their
    own table; `tasks` is not part of the graph document."""

    id: str
    goal_id: str
    swarm_id: str
    version: int = 1
    next_seq: int = 0
    tasks: dict[str, Task] = Field(default_factory=dict, exclude=True)

    def dump(self) -> dict[str, Any]:
        d = super().dump()
        d.pop("tasks", None)
        return d


class Goal(Versioned):
    SCHEMA_VERSION: ClassVar[int] = 1

    id: str
    swarm_id: str
    kind: str
    title: str
    params: dict[str, Any] = Field(default_factory=dict)
    status: GoalStatus = "draft"
    graph_id: str
    created_by: CreatedBy = "operator"
    created_at: int = 0
    updated_at: int = 0
    note: str | None = None


class TaskUpdated(TaasModel):
    """Published on `task.updated` whenever a task changes (status, progress, params...)."""

    task: Task
    goal_id: str
    previous_status: TaskStatus | None = None


class TaskProgressed(TaasModel):
    task_id: str
    graph_id: str
    turtle_id: int | None
    progress: float
    note: str | None = None


class GraphUpdated(TaasModel):
    graph_id: str
    goal_id: str
    swarm_id: str
    version: int
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    author: str = "operator"


class GoalUpdated(TaasModel):
    goal: Goal
    deleted: bool = False


TASK_TOPICS = {
    "task.updated": TaskUpdated,
    "task.progress": TaskProgressed,
    "graph.updated": GraphUpdated,
    "goal.updated": GoalUpdated,
}
