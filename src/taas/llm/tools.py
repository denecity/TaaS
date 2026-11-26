"""LLM tools (ARCHITECTURE 16.1): one definition per tool, used by the MCP server and the OpenRouter chat alike.

Every tool calls the same services as the matching API route; there are no private backdoors. Tools return plain
JSON-able values. `dangerous` tools (raw Lua) are left out of the planner and repair tool sets.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from taas.blueprints import Placement
from taas.core import OVERWORLD, BlockPos, Box, Rotation, TaasError, TaasModel, ValidationFailed, Vec3
from taas.simulation import SimRunRequest
from taas.tasks import GraphPatch

ToolFn = Callable[[Any, Any], Awaitable[Any]]


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    params: type[BaseModel]
    fn: ToolFn
    dangerous: bool = False
    roles: frozenset[str] = field(default_factory=lambda: frozenset({"chat", "planner", "repair", "mcp"}))

    def schema(self) -> dict[str, Any]:
        s = self.params.model_json_schema()
        s.pop("title", None)
        return s

    def openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.schema()},
        }

    async def call(self, svc: Any, args: dict[str, Any]) -> Any:
        """Validates the arguments and runs the tool. Errors come back as `{"error": ...}` for the model to read."""
        try:
            p = self.params.model_validate(args)
        except ValidationError as e:
            return {"error": {"code": "validation_failed", "message": str(e)}}
        try:
            return await self.fn(svc, p)
        except TaasError as e:
            return {"error": e.to_dict()}


TOOLS: dict[str, ToolDef] = {}


def tool(
    name: str, params: type[BaseModel], description: str, *, dangerous: bool = False, roles: Iterable[str] | None = None
) -> Callable[[ToolFn], ToolFn]:
    def wrap(fn: ToolFn) -> ToolFn:
        TOOLS[name] = ToolDef(
            name=name,
            description=description,
            params=params,
            fn=fn,
            dangerous=dangerous,
            roles=frozenset(roles) if roles is not None else frozenset({"chat", "planner", "repair", "mcp"}),
        )
        return fn

    return wrap


def tools_for(role: str) -> list[ToolDef]:
    return [t for t in TOOLS.values() if role in t.roles]


def _dump(m: Any) -> Any:
    if isinstance(m, BaseModel):
        return m.model_dump(mode="json")
    if isinstance(m, list):
        return [_dump(x) for x in m]  # pyright: ignore[reportUnknownVariableType]
    return m


class NoParams(TaasModel):
    pass


# -- fleet and world


@tool("list_turtles", NoParams, "Every known turtle: id, swarm, online, pose, fuel, status, current task, health.")
async def list_turtles(svc: Any, _p: NoParams) -> Any:
    return [
        {
            "id": r.id,
            "label": r.label,
            "swarm_id": r.swarm_id,
            "online": r.online,
            "pose": _dump(r.pose),
            "fuel": r.fuel,
            "status": r.status,
            "current_task_id": r.current_task_id,
            "capabilities": r.capabilities,
            "free_slots": r.free_slots,
            "health": [f.kind for f in r.health],
        }
        for r in svc.fleet.all()
    ]


@tool("list_swarms", NoParams, "Every swarm with its policies, storage containers and turtles.")
async def list_swarms(svc: Any, _p: NoParams) -> Any:
    return [{**_dump(s), "turtles": [r.id for r in svc.fleet.in_swarm(s.id)]} for s in svc.swarms.all()]


class RegionParams(TaasModel):
    x: int
    y: int
    z: int
    radius: int = Field(default=8, ge=1, le=32)
    dim: str = OVERWORLD


@tool(
    "world_summary",
    RegionParams,
    "What the world model knows in a cube around a point: block counts by name and category, unknown cells.",
)
async def world_summary(svc: Any, p: RegionParams) -> Any:
    c = Vec3(p.x, p.y, p.z)
    r = Vec3(p.radius, p.radius, p.radius)
    cells = await svc.world.region(p.dim, Box(c - r, c + r))
    names: dict[str, int] = {}
    cats: dict[str, int] = {}
    known = 0
    for _v, cell in cells:
        if not cell.known:
            continue
        known += 1
        n = cell.block.name or "minecraft:air"
        names[n] = names.get(n, 0) + 1
        cat = svc.world.category(cell) or "unknown"
        cats[cat] = cats.get(cat, 0) + 1
    total = (2 * p.radius + 1) ** 3
    top = dict(sorted(names.items(), key=lambda kv: -kv[1])[:40])
    return {"cells": total, "known": known, "unknown": total - known, "blocks": top, "categories": cats}


class BlockParams(TaasModel):
    x: int
    y: int
    z: int
    dim: str = OVERWORLD


@tool("get_block", BlockParams, "One cell of the world model: block, state, source and when it was seen.")
async def get_block(svc: Any, p: BlockParams) -> Any:
    cell = await svc.world.get(BlockPos(p.dim, p.x, p.y, p.z))
    return {
        "block": cell.block.name,
        "state": cell.block.state_dict,
        "known": cell.known,
        "t": cell.t,
        "category": svc.world.category(cell) if cell.known else None,
    }


# -- skills and goals


@tool("list_skills", NoParams, "Every skill with its description and parameter JSON schema (what tasks can run).")
async def list_skills(svc: Any, _p: NoParams) -> Any:
    return svc.skills.describe()


@tool("list_goal_kinds", NoParams, "Every goal kind (expander) with its description and parameter JSON schema.")
async def list_goal_kinds(svc: Any, _p: NoParams) -> Any:
    return svc.expanders.describe()


class CreateGoalParams(TaasModel):
    swarm_id: str
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    title: str | None = None


def _graph_summary(svc: Any, graph_id: str) -> Any:
    g = svc.tasks.graph(graph_id)
    return {
        "graph_id": g.id,
        "version": g.version,
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "skill": t.skill,
                "params": t.params,
                "depends_on": t.depends_on,
                "status": t.status,
                "error": t.error.message if t.error else None,
            }
            for t in sorted(g.tasks.values(), key=lambda t: t.seq)
        ],
    }


@tool(
    "create_goal",
    CreateGoalParams,
    "Create a goal; it is expanded into a DRAFT task graph that nothing runs until it is committed.",
)
async def create_goal(svc: Any, p: CreateGoalParams) -> Any:
    goal = await svc.tasks.create_goal(p.swarm_id, p.kind, p.params, title=p.title, created_by="llm")
    return {"goal": _dump(goal), "graph": _graph_summary(svc, goal.graph_id)}


class GoalIdParams(TaasModel):
    goal_id: str


@tool("get_goal", GoalIdParams, "A goal and its task graph (tasks, dependencies, status, errors).")
async def get_goal(svc: Any, p: GoalIdParams) -> Any:
    goal = svc.tasks.goal(p.goal_id)
    return {"goal": _dump(goal), "graph": _graph_summary(svc, goal.graph_id)}


class GraphIdParams(TaasModel):
    graph_id: str


@tool("get_graph", GraphIdParams, "A task graph: its version and every task.")
async def get_graph(svc: Any, p: GraphIdParams) -> Any:
    return _graph_summary(svc, p.graph_id)


class PatchParams(TaasModel):
    graph_id: str
    patch: GraphPatch


@tool(
    "patch_graph",
    PatchParams,
    "Edit a task graph: ops add_task, remove_task, update_task, add_edge, remove_edge. Set base_version to the "
    "graph version you read.",
    roles={"chat", "mcp"},
)
async def patch_graph(svc: Any, p: PatchParams) -> Any:
    return _dump(await svc.tasks.patch(p.graph_id, p.patch, author="llm", created_by="llm"))


@tool("commit_goal", GoalIdParams, "Commit a draft goal so its tasks start running.", roles={"chat", "mcp"})
async def commit_goal(svc: Any, p: GoalIdParams) -> Any:
    return _dump(await svc.tasks.commit(p.goal_id))


@tool("pause_goal", GoalIdParams, "Pause a goal (running tasks stop at their next checkpoint).", roles={"chat", "mcp"})
async def pause_goal(svc: Any, p: GoalIdParams) -> Any:
    return _dump(await svc.tasks.pause_goal(p.goal_id))


@tool("resume_goal", GoalIdParams, "Resume a paused goal.", roles={"chat", "mcp"})
async def resume_goal(svc: Any, p: GoalIdParams) -> Any:
    return _dump(await svc.tasks.resume_goal(p.goal_id))


@tool("cancel_goal", GoalIdParams, "Cancel a goal and every task in it.", roles={"chat", "mcp"})
async def cancel_goal(svc: Any, p: GoalIdParams) -> Any:
    return _dump(await svc.tasks.cancel_goal(p.goal_id))


class TaskIdParams(TaasModel):
    task_id: str


@tool("get_task", TaskIdParams, "A task with its parameters, status, error, checkpoint and recent log.")
async def get_task(svc: Any, p: TaskIdParams) -> Any:
    t = svc.tasks.task(p.task_id)
    return {**_dump(t), "log": (await svc.tasks.task_log(p.task_id, limit=30))}


class RetryParams(TaskIdParams):
    reset_checkpoint: bool = False


@tool("retry_task", RetryParams, "Retry a blocked or failed task.", roles={"chat", "mcp"})
async def retry_task(svc: Any, p: RetryParams) -> Any:
    return _dump(await svc.tasks.retry_task(p.task_id, reset_checkpoint=p.reset_checkpoint))


class SimulateParams(GoalIdParams):
    timeout_s: float = Field(default=6 * 3600, gt=0, le=7 * 24 * 3600)


@tool(
    "simulate_goal",
    SimulateParams,
    "Dry-run a goal's remaining tasks against a copy of the world model; returns time, task outcomes and fuel.",
)
async def simulate_goal(svc: Any, p: SimulateParams) -> Any:
    return _dump(await svc.simulations.run(SimRunRequest(goal_id=p.goal_id, timeout_s=p.timeout_s)))


class PoseParams(TaasModel):
    turtle_id: int
    x: int
    y: int
    z: int
    heading: int = Field(ge=0, le=3)
    """0 north, 1 east, 2 south, 3 west."""


@tool("set_pose", PoseParams, "Tell a connected turtle where it is (position and heading).", roles={"chat", "mcp"})
async def set_pose(svc: Any, p: PoseParams) -> Any:
    if p.turtle_id not in svc.gateway.online_ids():
        raise ValidationFailed(f"turtle {p.turtle_id} isn't connected")
    return _dump(await svc.gateway.set_pose(p.turtle_id, p.x, p.y, p.z, p.heading))


class ExecParams(TaasModel):
    turtle_id: int
    src: str = Field(min_length=1, max_length=64_000)


@tool(
    "exec_lua",
    ExecParams,
    "DANGEROUS: run raw Lua on a turtle and return what it returns. Anything the turtle can do.",
    dangerous=True,
    roles={"chat", "mcp"},
)
async def exec_lua(svc: Any, p: ExecParams) -> Any:
    try:
        return {"ok": True, "values": list(await svc.driver(p.turtle_id).exec(p.src, timeout=30))}
    except TaasError:
        raise
    except Exception as e:
        return {"ok": False, "error": str(e)}


# -- production and content


class PlanParams(TaasModel):
    items: dict[str, int]
    swarm_id: str | None = None


@tool(
    "production_plan",
    PlanParams,
    "How items would be obtained (stock, mining, recipes, machines) without creating tasks.",
)
async def production_plan(svc: Any, p: PlanParams) -> Any:
    plan = await svc.planning.plan(p.items, p.swarm_id)
    return {
        "feasible": plan.feasible,
        "from_stock": plan.from_stock,
        "mined": plan.raw,
        "machines": plan.machines,
        "missing_machines": plan.missing_machines,
        "manual": plan.manual,
        "unresolved": plan.unresolved,
        "est_time_s": plan.est_time_s,
        "steps": len(plan.steps),
    }


class SearchParams(TaasModel):
    query: str
    limit: int = Field(default=20, ge=1, le=100)


@tool("search_items", SearchParams, "Search the active content snapshot's items by id or name.")
async def search_items(svc: Any, p: SearchParams) -> Any:
    return [{"id": i.id, "name": i.name, "mod": i.mod} for i in await svc.content.search(p.query, limit=p.limit)]


@tool("list_blueprints", NoParams, "Stored blueprints: id, name, size, block count.")
async def list_blueprints(svc: Any, _p: NoParams) -> Any:
    return [{"id": m.id, "name": m.name, "size": _dump(m.size), "solid": m.solid} for m in svc.blueprints.list()]


class BlueprintPlaceParams(TaasModel):
    blueprint_id: str
    x: int
    y: int
    z: int
    rotation: int = Field(default=0, description="0, 90, 180 or 270 degrees clockwise")
    dim: str = OVERWORLD


@tool(
    "preview_blueprint",
    BlueprintPlaceParams,
    "Bill of materials, placeability, conflicts and estimates for placing a blueprint.",
)
async def preview_blueprint(svc: Any, p: BlueprintPlaceParams) -> Any:
    pl = Placement(x=p.x, y=p.y, z=p.z, rotation=Rotation(p.rotation), dim=p.dim)
    pv = await svc.blueprints.preview(p.blueprint_id, pl)
    d = _dump(pv)
    d["conflicts"] = d["conflicts"][:20]
    return d


__all__ = ["TOOLS", "ToolDef", "tool", "tools_for"]
