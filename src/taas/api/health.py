"""`GET /api/health`: liveness plus a short status summary for `./taas.sh status`."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import taas
from taas.api.deps import ApiServices, get_services

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: str
    version: str
    uptime_ms: int
    turtles_online: int
    content_snapshot: str | None
    plugins_active: list[str]


@router.get("/health", response_model=Health)
async def health(services: Annotated[ApiServices, Depends(get_services)]) -> Health:
    snapshot = await services.repos.app_state.get("active_snapshot_id")
    return Health(
        status="ok",
        version=taas.__version__,
        uptime_ms=services.clock.now_ms() - services.started_at_ms,
        turtles_online=services.online_turtle_count(),
        content_snapshot=snapshot,
        plugins_active=[s.id for s in services.plugins.statuses if s.active],
    )
