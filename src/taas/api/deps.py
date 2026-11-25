"""Access to the service container from route handlers.

The API layer sits below `app` (the wiring), so it only knows the services through this protocol. `app.Services`
satisfies it structurally.
"""

from __future__ import annotations

from typing import Any, Protocol, cast

from fastapi import Request, WebSocket

from taas.core import Bus, Clock, Config
from taas.db import Database, Repositories
from taas.fleet import FleetService
from taas.gateway import GatewayService
from taas.plugins import PluginLoader


class ApiServices(Protocol):
    config: Config
    clock: Clock
    bus: Bus
    db: Database
    repos: Repositories
    plugins: PluginLoader
    gateway: GatewayService
    fleet: FleetService
    started_at_ms: int

    def online_turtle_count(self) -> int: ...


def get_services(request: Request) -> ApiServices:
    return cast(ApiServices, request.app.state.services)


def ws_services(ws: WebSocket) -> ApiServices:
    return cast(ApiServices, ws.app.state.services)


def services_any(request: Request) -> Any:
    return request.app.state.services
