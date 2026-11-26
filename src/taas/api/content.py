"""Content snapshots and lookups, progression, machines, processes and production plans (P8, P9)."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Response
from fastapi import Path as FastApiPath
from fastapi.responses import FileResponse
from pydantic import Field

from taas.api.deps import Svc
from taas.content import BlockInfo, ItemInfo, LootDrop, ModInfo, ProgressionNode, Recipe, ReportEntry, SnapshotInfo
from taas.core import Conflict, NotFound, Rotation, TaasModel
from taas.processes import Machine, MachineStatus, MachineType, ProcessType, ProductionPlan
from taas.progression import ManualStatus, NodeStatus

router = APIRouter(tags=["content"])
log = logging.getLogger("taas.api")
_import_jobs: set[asyncio.Task[Any]] = set()


# -- snapshots


class ContentStatus(TaasModel):
    active: SnapshotInfo | None
    importing: bool
    client_path: str


class ImportIn(TaasModel):
    force: bool = False
    activate: bool = True


@router.get("/content", response_model=ContentStatus)
async def content_status(svc: Svc) -> ContentStatus:
    return ContentStatus(
        active=svc.content.active, importing=svc.content.importing, client_path=str(svc.config.client_path)
    )


@router.get("/content/snapshots", response_model=list[SnapshotInfo])
async def snapshots(svc: Svc) -> list[SnapshotInfo]:
    return await svc.content.snapshots()


@router.post("/content/snapshots/{snap_id}/activate", response_model=ContentStatus)
async def activate(svc: Svc, snap_id: str) -> ContentStatus:
    await svc.content.set_active(snap_id)
    return await content_status(svc)


@router.delete("/content/snapshots/{snap_id}", status_code=204)
async def delete_snapshot(svc: Svc, snap_id: str) -> Response:
    await svc.content.delete_snapshot(snap_id)
    return Response(status_code=204)


@router.post("/content/import", response_model=ContentStatus, status_code=202)
async def start_import(svc: Svc, body: ImportIn | None = None) -> ContentStatus:
    """Starts an import of the configured client folder; progress arrives on `content.import`."""
    if svc.content.importing:
        raise Conflict("a content import is already running")
    opts = body or ImportIn()

    async def run() -> None:
        try:
            await svc.content.import_content(force=opts.force, activate=opts.activate)
        except Exception:
            log.exception("content import failed")

    job = asyncio.get_running_loop().create_task(run(), name="content-import")
    _import_jobs.add(job)
    job.add_done_callback(_import_jobs.discard)
    return ContentStatus(active=svc.content.active, importing=True, client_path=str(svc.config.client_path))


@router.get("/content/report", response_model=list[ReportEntry])
async def report(svc: Svc) -> list[ReportEntry]:
    return await svc.content.report()


@router.get("/content/mods", response_model=list[ModInfo])
async def mods(svc: Svc) -> list[ModInfo]:
    return await svc.content.mods()


# -- items, blocks, recipes, tags, drops


@router.get("/content/items", response_model=list[ItemInfo])
async def search_items(svc: Svc, q: str = "", mod: str | None = None, limit: int = 50) -> list[ItemInfo]:
    return await svc.content.search(q, limit=max(1, min(limit, 500)), mod=mod)


@router.get("/content/items/{item_id:path}/icon")
async def item_icon(svc: Svc, item_id: str) -> FileResponse:
    path = await svc.content.icon_path(item_id)
    if not path.is_file():
        raise NotFound(f"no icon for {item_id}")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


# -- render data for the World screen (textures and block models of the active snapshot)

MAX_RENDER_BLOCKS = 4096
ATLAS_PAGE_RE = r"^page_[0-9]+\.png$"


class RenderIn(TaasModel):
    blocks: list[str] = Field(min_length=1, max_length=MAX_RENDER_BLOCKS)


@router.get("/content/atlas")
async def atlas(svc: Svc) -> FileResponse:
    """`atlas.json`: page count, page size, and texture to `{page, x, y, w, h, frames}`."""
    path = svc.content.asset_path("atlas/atlas.json")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})


@router.get("/content/atlas/{page}")
async def atlas_page(svc: Svc, page: Annotated[str, FastApiPath(pattern=ATLAS_PAGE_RE)]) -> FileResponse:
    path = svc.content.asset_path(f"atlas/{page}")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-cache"})


@router.post("/content/render", response_model=dict[str, dict[str, dict[str, Any]]])
async def render(svc: Svc, body: RenderIn) -> dict[str, dict[str, dict[str, Any]]]:
    """Render descriptors by block and block state key (`""` for blocks without states, `multipart` for
    multipart blocks). Blocks the snapshot doesn't know are left out."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for b in dict.fromkeys(body.blocks):
        d = await svc.content.descriptors(b)
        if d:
            out[b] = d
    return out


class ItemDetail(TaasModel):
    item: ItemInfo
    recipes: list[Recipe] = Field(default_factory=list)
    uses: int = 0
    dropped_by: list[LootDrop] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


@router.get("/content/items/{item_id:path}", response_model=ItemDetail)
async def item(svc: Svc, item_id: str) -> ItemDetail:
    info = await svc.content.item(item_id)
    return ItemDetail(
        item=info,
        recipes=await svc.content.recipes_for(item_id),
        uses=len(await svc.content.uses_of(item_id)),
        dropped_by=await svc.content.dropped_by(item_id),
        tags=await svc.content.tags_of(item_id),
    )


@router.get("/content/uses/{item_id:path}", response_model=list[Recipe])
async def uses(svc: Svc, item_id: str) -> list[Recipe]:
    return await svc.content.uses_of(item_id)


@router.get("/content/blocks/{block_id:path}", response_model=BlockInfo)
async def get_block(svc: Svc, block_id: str) -> BlockInfo:
    return await svc.content.block(block_id)


@router.get("/content/recipe-types", response_model=dict[str, int])
async def recipe_types(svc: Svc) -> dict[str, int]:
    return await svc.content.recipe_types()


@router.get("/content/recipes", response_model=list[Recipe])
async def recipes(svc: Svc, type: str | None = None, limit: int = 100) -> list[Recipe]:
    return await svc.content.recipes(type, limit=max(1, min(limit, 1000)))


@router.get("/content/recipes/{recipe_id:path}", response_model=Recipe)
async def recipe(svc: Svc, recipe_id: str) -> Recipe:
    return await svc.content.recipe(recipe_id)


@router.get("/content/tags/{tag:path}", response_model=list[str])
async def tag_members(svc: Svc, tag: str, registry: str = "item") -> list[str]:
    return await svc.content.tag_members(tag, registry)


# -- progression


class ManualStatusIn(TaasModel):
    status: ManualStatus | None
    """None clears the operator's mark (the status is inferred again)."""


@router.get("/progression/nodes", response_model=list[ProgressionNode])
async def nodes(svc: Svc, source: str | None = None) -> list[ProgressionNode]:
    return await svc.progression.nodes(source)


@router.get("/progression/nodes/{node_id}", response_model=ProgressionNode)
async def node(svc: Svc, node_id: str) -> ProgressionNode:
    return await svc.content.node(node_id)


@router.get("/swarms/{swarm_id}/progression", response_model=list[NodeStatus])
async def progression_status(svc: Svc, swarm_id: str, source: str | None = None) -> list[NodeStatus]:
    svc.swarms.get(swarm_id)
    return await svc.progression.status(swarm_id, source)


@router.put("/swarms/{swarm_id}/progression/{node_id}", response_model=NodeStatus)
async def set_progression(svc: Svc, swarm_id: str, node_id: str, body: ManualStatusIn) -> NodeStatus:
    svc.swarms.get(swarm_id)
    await svc.progression.set_status(swarm_id, node_id, body.status)
    return await svc.progression.node_status(swarm_id, node_id)


# -- machines and processes


class MachineIn(TaasModel):
    type: str
    dim: str = "minecraft:overworld"
    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    swarm_id: str | None = None
    label: str = ""
    notes: str | None = None


class MachinePatch(TaasModel):
    rotation: Rotation | None = None
    swarm_id: str | None = None
    status: MachineStatus | None = None
    label: str | None = None
    notes: str | None = None


class PlanIn(TaasModel):
    items: dict[str, int] = Field(min_length=1)
    swarm_id: str | None = None
    use_stock: bool = True


@router.get("/machine-types", response_model=list[MachineType])
async def machine_types(svc: Svc) -> list[MachineType]:
    return sorted(svc.process_registry.machine_types().values(), key=lambda m: m.id)


@router.get("/process-types", response_model=list[ProcessType])
async def process_types(svc: Svc) -> list[ProcessType]:
    return sorted(svc.process_registry.process_types().values(), key=lambda p: p.id)


@router.get("/machines", response_model=list[Machine])
async def list_machines(svc: Svc, swarm_id: str | None = None, type: str | None = None) -> list[Machine]:
    return svc.machines.list(swarm_id=swarm_id, type_id=type)


@router.post("/machines", response_model=Machine, status_code=201)
async def add_machine(svc: Svc, body: MachineIn) -> Machine:
    fields = body.model_dump(exclude={"type", "x", "y", "z"})
    return await svc.machines.add(type=body.type, x=body.x, y=body.y, z=body.z, **fields)


@router.get("/machines/{machine_id}", response_model=Machine)
async def get_machine(svc: Svc, machine_id: str) -> Machine:
    return svc.machines.get(machine_id)


@router.patch("/machines/{machine_id}", response_model=Machine)
async def update_machine(svc: Svc, machine_id: str, body: MachinePatch) -> Machine:
    return await svc.machines.update(machine_id, **body.model_dump(exclude_unset=True))


@router.delete("/machines/{machine_id}", status_code=204)
async def remove_machine(svc: Svc, machine_id: str) -> Response:
    await svc.machines.remove(machine_id)
    return Response(status_code=204)


@router.post("/plan", response_model=ProductionPlan)
async def plan(svc: Svc, body: PlanIn) -> ProductionPlan:
    """A production plan (without creating tasks): what would be mined, crafted, smelted, and what's missing."""
    if body.swarm_id is not None:
        svc.swarms.get(body.swarm_id)
    return await svc.planning.plan(body.items, body.swarm_id, use_stock=body.use_stock)
