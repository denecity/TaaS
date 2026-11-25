"""REST routers, UI websocket hub, static frontend and firmware files."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from taas.api import health, turtle_ws
from taas.api.deps import ApiServices, get_services
from taas.api.errors import ErrorResponse, install_error_handlers


def build_api_router() -> APIRouter:
    """Every REST router under `/api`."""
    router = APIRouter(prefix="/api")
    router.include_router(health.router)
    return router


def install(app: FastAPI) -> None:
    """Adds error handlers and every route to `app`."""
    install_error_handlers(app)
    app.include_router(build_api_router())
    app.include_router(turtle_ws.build_router())


__all__ = ["ApiServices", "ErrorResponse", "build_api_router", "get_services", "install"]
