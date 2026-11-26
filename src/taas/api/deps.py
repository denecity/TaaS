"""Access to the service container from route handlers.

The API layer sits below `app` (the wiring), so it only knows the services through this protocol. `app.Services`
satisfies it structurally.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol, cast

from fastapi import Depends, Request, WebSocket

from taas.blueprints import BlueprintService
from taas.content import ContentService
from taas.coord import ReservationTable
from taas.core import Bus, Clock, Config
from taas.db import Database, Repositories, SettingsService
from taas.drivers import Driver
from taas.fleet import FleetService
from taas.gateway import GatewayService
from taas.plugins import PluginLoader
from taas.processes import MachineService, PlanningService, ProcessRegistry, StockService
from taas.progression import ProgressionService
from taas.simulation import SimulationService
from taas.skills import SkillRegistry
from taas.swarms import SwarmService
from taas.tasks import Executor, ExpanderRegistry, SchedulerService, TaskService
from taas.world import ObservedRegistry, ProfileService, WorldService


class ApiServices(Protocol):
    config: Config
    clock: Clock
    bus: Bus
    db: Database
    repos: Repositories
    plugins: PluginLoader
    content: ContentService
    progression: ProgressionService
    gateway: GatewayService
    fleet: FleetService
    profiles: ProfileService
    registry: ObservedRegistry
    world: WorldService
    swarms: SwarmService
    process_registry: ProcessRegistry
    machines: MachineService
    stock: StockService
    planning: PlanningService
    blueprints: BlueprintService
    skills: SkillRegistry
    expanders: ExpanderRegistry
    reservations: ReservationTable
    tasks: TaskService
    executor: Executor
    scheduler: SchedulerService
    simulations: SimulationService
    settings: SettingsService
    started_at_ms: int

    def online_turtle_count(self) -> int: ...

    def driver(self, turtle_id: int) -> Driver: ...


def get_services(request: Request) -> ApiServices:
    return cast(ApiServices, request.app.state.services)


def ws_services(ws: WebSocket) -> ApiServices:
    return cast(ApiServices, ws.app.state.services)


def services_any(request: Request) -> Any:
    return request.app.state.services


Svc = Annotated[ApiServices, Depends(get_services)]
"""Route parameter type: `async def handler(svc: Svc)`."""
