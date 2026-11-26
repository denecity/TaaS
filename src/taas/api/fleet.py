"""Turtles, swarms and containers (ARCHITECTURE 13.3)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import Field

from taas.api.deps import Svc
from taas.core import Conflict, NotFound, TaasModel
from taas.fleet import TurtleRecord
from taas.swarms import ContainerRef, ContainerRole, ContainerSide, Swarm, SwarmPolicies

router = APIRouter(tags=["fleet"])


# -- turtles


class PoseIn(TaasModel):
    x: int
    y: int
    z: int
    heading: int = Field(ge=0, le=3)


class SwarmAssignment(TaasModel):
    swarm_id: str | None


class ExecIn(TaasModel):
    src: str = Field(min_length=1, max_length=64_000)
    timeout_s: float = Field(default=30, gt=0, le=600)


class ExecOut(TaasModel):
    ok: bool
    values: list[Any] = Field(default_factory=list)
    error: str | None = None


class AbortOut(TaasModel):
    aborted: list[str]


@router.get("/turtles", response_model=list[TurtleRecord])
async def list_turtles(svc: Svc, swarm_id: str | None = None) -> list[TurtleRecord]:
    out = svc.fleet.in_swarm(swarm_id) if swarm_id else svc.fleet.all()
    return sorted(out, key=lambda r: r.id)


@router.get("/turtles/{turtle_id}", response_model=TurtleRecord)
async def get_turtle(svc: Svc, turtle_id: int) -> TurtleRecord:
    return svc.fleet.get(turtle_id)


@router.delete("/turtles/{turtle_id}", status_code=204)
async def forget_turtle(svc: Svc, turtle_id: int) -> Response:
    """Forgets an offline turtle (it comes back as new if it ever connects again)."""
    await svc.fleet.forget(turtle_id)
    return Response(status_code=204)


@router.post("/turtles/{turtle_id}/pose", response_model=TurtleRecord)
async def set_pose(svc: Svc, turtle_id: int, body: PoseIn) -> TurtleRecord:
    rec = svc.fleet.get(turtle_id)
    if turtle_id not in svc.gateway.online_ids():
        raise Conflict(f"turtle {turtle_id} isn't connected (simulated turtles keep their own pose)")
    await svc.gateway.set_pose(turtle_id, body.x, body.y, body.z, body.heading)
    return svc.fleet.find(turtle_id) or rec


@router.post("/turtles/{turtle_id}/swarm", response_model=TurtleRecord)
async def set_swarm(svc: Svc, turtle_id: int, body: SwarmAssignment) -> TurtleRecord:
    svc.fleet.get(turtle_id)
    if body.swarm_id is not None:
        svc.swarms.get(body.swarm_id)
    svc.swarms.assign_turtle(turtle_id, body.swarm_id)
    return svc.fleet.get(turtle_id)


@router.post("/turtles/{turtle_id}/exec", response_model=ExecOut)
async def exec_lua(svc: Svc, turtle_id: int, body: ExecIn) -> ExecOut:
    """Runs raw Lua on a turtle (operator console). Dangerous: anything the turtle can do."""
    rec = svc.fleet.get(turtle_id)
    if not rec.online:
        raise Conflict(f"turtle {turtle_id} is offline")
    try:
        values = await svc.driver(turtle_id).exec(body.src, timeout=body.timeout_s)
    except Exception as e:  # the turtle's error is the answer, not a server failure
        return ExecOut(ok=False, error=str(e) or type(e).__name__)
    return ExecOut(ok=True, values=list(values))


@router.post("/turtles/{turtle_id}/abort", response_model=AbortOut)
async def abort(svc: Svc, turtle_id: int) -> AbortOut:
    rec = svc.fleet.get(turtle_id)
    if rec.current_task_id:
        svc.executor.abort(rec.current_task_id, "aborted by the operator")
    aborted: list[str] = []
    if turtle_id in svc.gateway.online_ids():
        aborted = await svc.gateway.abort(turtle_id, all_requests=True)
    return AbortOut(aborted=aborted)


@router.post("/turtles/{turtle_id}/refresh", response_model=TurtleRecord)
async def refresh(svc: Svc, turtle_id: int) -> TurtleRecord:
    svc.fleet.get(turtle_id)
    rec = await svc.fleet.refresh(turtle_id)
    return rec or svc.fleet.get(turtle_id)


# -- swarms


class SwarmIn(TaasModel):
    name: str = Field(min_length=1, max_length=64)
    priority: int = 0
    color: str = "#4f8cff"
    policies: SwarmPolicies | None = None


class SwarmPatch(TaasModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    priority: int | None = None
    color: str | None = None
    storage: list[str] | None = None
    fuel_sources: list[str] | None = None
    policies: SwarmPolicies | None = None


@router.get("/swarms", response_model=list[Swarm])
async def list_swarms(svc: Svc) -> list[Swarm]:
    return svc.swarms.all()


@router.post("/swarms", response_model=Swarm, status_code=201)
async def create_swarm(svc: Svc, body: SwarmIn) -> Swarm:
    fields = body.model_dump(exclude_none=True, exclude={"name"})
    return await svc.swarms.create(body.name, **fields)


@router.get("/swarms/{swarm_id}", response_model=Swarm)
async def get_swarm(svc: Svc, swarm_id: str) -> Swarm:
    return svc.swarms.get(swarm_id)


@router.patch("/swarms/{swarm_id}", response_model=Swarm)
async def update_swarm(svc: Svc, swarm_id: str, body: SwarmPatch) -> Swarm:
    fields = body.model_dump(exclude_none=True)
    for cid in [*(body.storage or []), *(body.fuel_sources or [])]:
        svc.swarms.container(cid)
    return await svc.swarms.update(swarm_id, **fields)


@router.delete("/swarms/{swarm_id}", status_code=204)
async def delete_swarm(svc: Svc, swarm_id: str) -> Response:
    await svc.swarms.delete(swarm_id)
    return Response(status_code=204)


@router.get("/swarms/{swarm_id}/stock", response_model=dict[str, int])
async def swarm_stock(svc: Svc, swarm_id: str, include_turtles: bool = True) -> dict[str, int]:
    svc.swarms.get(swarm_id)
    return dict(sorted((await svc.stock.for_swarm(swarm_id, include_turtles=include_turtles)).items()))


# -- containers


class ContainerIn(TaasModel):
    dim: str = "minecraft:overworld"
    x: int
    y: int
    z: int
    side: ContainerSide = "any"
    role: ContainerRole = "storage"
    owner_swarm_id: str | None = None
    label: str = ""


class ContainerPatch(TaasModel):
    side: ContainerSide | None = None
    role: ContainerRole | None = None
    owner_swarm_id: str | None = None
    label: str | None = None


class ContainerView(ContainerRef):
    items: dict[str, int] = Field(default_factory=dict)
    """Known contents (from the last time a turtle listed it)."""


def _view(svc: Svc, c: ContainerRef) -> ContainerView:
    return ContainerView(**c.model_dump(), items=svc.stock.container(c.id))


@router.get("/containers", response_model=list[ContainerView])
async def list_containers(svc: Svc, swarm_id: str | None = None, role: str | None = None) -> list[ContainerView]:
    cs = svc.swarms.containers_for(swarm_id, role) if swarm_id else list(svc.swarms.containers.values())
    if role and not swarm_id:
        cs = [c for c in cs if c.role == role]
    return [_view(svc, c) for c in sorted(cs, key=lambda c: c.id)]


@router.post("/containers", response_model=ContainerView, status_code=201)
async def add_container(svc: Svc, body: ContainerIn) -> ContainerView:
    if body.owner_swarm_id is not None:
        svc.swarms.get(body.owner_swarm_id)
    return _view(svc, await svc.swarms.add_container(**body.model_dump()))


@router.get("/containers/{container_id}", response_model=ContainerView)
async def get_container(svc: Svc, container_id: str) -> ContainerView:
    return _view(svc, svc.swarms.container(container_id))


@router.patch("/containers/{container_id}", response_model=ContainerView)
async def update_container(svc: Svc, container_id: str, body: ContainerPatch) -> ContainerView:
    fields = body.model_dump(exclude_unset=True)
    return _view(svc, await svc.swarms.update_container(container_id, **fields))


@router.delete("/containers/{container_id}", status_code=204)
async def remove_container(svc: Svc, container_id: str) -> Response:
    try:
        await svc.swarms.remove_container(container_id)
    except KeyError:
        raise NotFound(f"container {container_id} not found") from None
    return Response(status_code=204)
