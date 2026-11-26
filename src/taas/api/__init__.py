"""REST routers, UI websocket hub, static frontend and firmware files."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from taas.api import blueprints, content, fleet, goals, health, system, turtle_ws, world, ws_hub
from taas.api.deps import ApiServices, Svc, get_services
from taas.api.errors import ErrorResponse, install_error_handlers
from taas.api.openapi import install_openapi, topic_schemas
from taas.api.static import build_firmware_router, install_frontend, installer, ws_url
from taas.api.world import SectionData, encode_section

ROUTERS = (health, fleet, goals, world, content, blueprints, system)


def build_api_router(extra: list[APIRouter] | None = None) -> APIRouter:
    """Every REST router under `/api` (plus `extra` ones from higher layers, such as the LLM)."""
    router = APIRouter(prefix="/api", responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
    for m in ROUTERS:
        router.include_router(m.router)
    for r in extra or []:
        router.include_router(r)
    return router


def install(app: FastAPI, *, extra: list[APIRouter] | None = None, frontend: bool = True) -> None:
    """Adds error handlers and every route to `app`. The frontend catch-all goes last (call `install_frontend`
    yourself after mounting other apps when `frontend=False`)."""
    install_error_handlers(app)
    app.include_router(build_api_router(extra))
    app.include_router(turtle_ws.build_router())
    app.include_router(ws_hub.build_router())
    app.include_router(build_firmware_router())
    if frontend:
        install_frontend(app)


__all__ = [
    "ApiServices",
    "ErrorResponse",
    "SectionData",
    "Svc",
    "build_api_router",
    "encode_section",
    "get_services",
    "install",
    "install_frontend",
    "install_openapi",
    "installer",
    "topic_schemas",
    "ws_url",
]
