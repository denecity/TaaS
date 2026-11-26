"""Blueprints: upload, list, mapping, preview, placing (creates a `build_blueprint` goal), and the raw grid for the
3D ghost (ARCHITECTURE 14)."""

from __future__ import annotations

import base64
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import Field

from taas.api.deps import Svc
from taas.api.goals import GoalView
from taas.blueprints import BlueprintMeta, Placement, Preview, state_string
from taas.core import Mirror, Rotation, TaasModel, ValidationFailed, Vec3

router = APIRouter(tags=["blueprints"])

MAX_UPLOAD = 64 * 1024 * 1024


class MappingIn(TaasModel):
    mapping: dict[str, str]
    """Source block name → pack block name; an empty value removes the entry."""


class PlaceIn(TaasModel):
    swarm_id: str
    x: int
    y: int
    z: int
    rotation: Rotation = Rotation.NONE
    mirror: Mirror = Mirror.NONE
    dim: str = "minecraft:overworld"
    clear: bool = True
    verify: bool = True
    gather: bool = False
    sections: int | None = Field(default=None, ge=1, le=8)
    title: str | None = None


class BlueprintBlocks(TaasModel):
    id: str
    size: Vec3
    palette: list[str]
    """Block state strings; index 0 is air."""
    blocks: str
    """base64 uint16 LE palette indices, `[y][z][x]`; 65535 = don't care."""


@router.get("/blueprints", response_model=list[BlueprintMeta])
async def list_blueprints(svc: Svc) -> list[BlueprintMeta]:
    return svc.blueprints.list()


@router.post("/blueprints", response_model=BlueprintMeta, status_code=201)
async def upload(
    svc: Svc, file: Annotated[UploadFile, File()], name: Annotated[str | None, Form()] = None
) -> BlueprintMeta:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise ValidationFailed(f"blueprint files are limited to {MAX_UPLOAD // (1024 * 1024)} MB")
    return await svc.blueprints.import_file(data, file.filename or "upload.schem", name or None)


@router.get("/blueprints/{bp_id}", response_model=BlueprintMeta)
async def get_blueprint(svc: Svc, bp_id: str) -> BlueprintMeta:
    return svc.blueprints.meta(bp_id)


@router.delete("/blueprints/{bp_id}", status_code=204)
async def delete_blueprint(svc: Svc, bp_id: str) -> Response:
    await svc.blueprints.delete(bp_id)
    return Response(status_code=204)


@router.put("/blueprints/{bp_id}/mapping", response_model=BlueprintMeta)
async def set_mapping(svc: Svc, bp_id: str, body: MappingIn) -> BlueprintMeta:
    return await svc.blueprints.set_mapping(bp_id, body.mapping)


@router.get("/blueprints/{bp_id}/blocks", response_model=BlueprintBlocks)
async def blocks(svc: Svc, bp_id: str) -> BlueprintBlocks:
    bp = await svc.blueprints.get(bp_id)
    return BlueprintBlocks(
        id=bp_id,
        size=bp.size,
        palette=[state_string(b) for b in bp.palette],
        blocks=base64.b64encode(bp.blocks.astype("<u2").tobytes()).decode("ascii"),
    )


@router.post("/blueprints/{bp_id}/preview", response_model=Preview)
async def preview(svc: Svc, bp_id: str, body: Placement) -> Preview:
    return await svc.blueprints.preview(bp_id, body)


@router.post("/blueprints/{bp_id}/place", response_model=GoalView, status_code=201)
async def place(svc: Svc, bp_id: str, body: PlaceIn) -> GoalView:
    """Creates a draft `build_blueprint` goal for the placement (commit it to build)."""
    meta = svc.blueprints.meta(bp_id)
    params = body.model_dump(mode="json", exclude={"swarm_id", "title"}, exclude_none=True)
    params["blueprint_id"] = bp_id
    goal = await svc.tasks.create_goal(
        body.swarm_id, "build_blueprint", params, title=body.title or f"Build {meta.name}"
    )
    return GoalView.of(goal, svc.tasks.graph(goal.graph_id))
