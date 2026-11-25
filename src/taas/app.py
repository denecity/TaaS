"""Service wiring and FastAPI app creation: the only wiring place (IMPLEMENTATION_PLAN 3.2).

`build_services(config, clock)` constructs every service explicitly, in dependency order. `create_app(services)`
creates the FastAPI app. There is no module-level state: tests build their own `Services` with a `VirtualClock`,
a temporary database and the simulator driver.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from fastapi import FastAPI

import taas
from taas import api
from taas.core import Bus, Clock, Config, RealClock, load_config, setup_logging, teardown_logging
from taas.db import Database, Repositories, migrate
from taas.drivers import Driver, RealDriver
from taas.fleet import CapabilityProbe, FleetService, TurtleUpdate
from taas.gateway import GatewayService
from taas.plugins import PluginLoader
from taas.world import (
    BlockObservation,
    Classifier,
    GeoScan,
    ItemObservation,
    ObservedRegistry,
    ProfileRule,
    ProfileService,
    WorldService,
)

log = logging.getLogger("taas.app")


@dataclass
class ReadOnlyFacades:
    """What plugins may read through `ctx.services` (filled as services are constructed)."""

    config: Config
    extra: dict[str, Any] = field(default_factory=dict)

    def __getattr__(self, name: str) -> Any:
        try:
            return self.extra[name]
        except KeyError:
            raise AttributeError(name) from None


class ServiceHooks:
    """Where drivers report what they learn: the world model, the observed registry and the fleet."""

    def __init__(self, fleet: FleetService, world: WorldService, registry: ObservedRegistry) -> None:
        self.fleet = fleet
        self.world = world
        self.registry = registry

    def observe(self, observations: Sequence[BlockObservation]) -> None:
        self.registry.observe_blocks(observations)
        self.world.observe(observations)

    def observe_scan(self, scan: GeoScan) -> None:
        self.registry.observe_blocks(scan.blocks)
        self.world.observe_scan(scan)

    def observe_items(self, items: Sequence[ItemObservation]) -> None:
        self.registry.observe_items(items)

    def turtle_update(self, turtle_id: int, update: TurtleUpdate) -> None:
        self.fleet.apply(turtle_id, update)


@dataclass(frozen=True)
class Services:
    """Every service, constructed by `build_services`. Started and stopped in dependency order."""

    config: Config
    clock: Clock
    bus: Bus
    db: Database
    repos: Repositories
    plugins: PluginLoader
    gateway: GatewayService
    fleet: FleetService
    profiles: ProfileService
    classifier: Classifier
    registry: ObservedRegistry
    world: WorldService
    hooks: ServiceHooks
    started_at_ms: int
    log_handlers: list[logging.Handler] = field(default_factory=list)

    def online_turtle_count(self) -> int:
        return self.fleet.online_count()

    def driver(self, turtle_id: int) -> Driver:
        """The driver for a turtle (the real one; simulated swarms get theirs from the simulator)."""
        rec = self.fleet.find(turtle_id)
        return RealDriver(
            turtle_id,
            self.gateway,
            clock=self.clock,
            hooks=self.hooks,
            dim=rec.dim if rec is not None else "minecraft:overworld",
            peripheral_types=lambda: dict(self.plugins.registries.peripheral_types.items()),
        )

    async def start(self) -> None:
        await self.registry.start()
        await self.world.start()
        await self.gateway.start()
        await self.fleet.start()
        log.info("TaaS %s started", taas.__version__)

    async def stop(self) -> None:
        await self.fleet.stop()
        await self.gateway.stop()
        await self.world.stop()
        await self.registry.stop()
        await self.db.close()
        teardown_logging(self.log_handlers)

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncGenerator[Services]:
        await self.start()
        try:
            yield self
        finally:
            await self.stop()


async def build_services(config: Config, clock: Clock, *, configure_logging: bool = True) -> Services:
    """Constructs every service in dependency order. The database is opened and migrated here."""
    bus = Bus(clock)
    handlers: list[logging.Handler] = []
    if configure_logging:
        handlers = setup_logging(
            level=config.logging.level,
            clock=clock,
            log_dir=config.data_dir / "logs",
            json_file=config.logging.json_file,
            bus=bus,
        )
    db = Database(config.data_dir / "taas.sqlite", clock)
    await db.open()
    await migrate(db)
    repos = Repositories(db)

    facades = ReadOnlyFacades(config=config)
    plugins = PluginLoader(
        builtin_package="taas.builtin_plugins",
        paths=[config.resolve(p) for p in config.plugins.paths],
        disabled=config.plugins.disabled,
        services=facades,
    )
    plugins.activate(None)

    def probes() -> list[CapabilityProbe]:
        return [cast(CapabilityProbe, p) for p in plugins.registries.capability_probes.values() if callable(p)]

    gateway = GatewayService(clock, bus, repos.command_log)
    fleet = FleetService(clock, bus, repos, gateway, probes=probes)
    facades.extra["fleet"] = fleet

    def plugin_rules() -> list[ProfileRule]:
        out: list[ProfileRule] = []
        for rules in plugins.registries.profile_rules.values():
            out.extend(r for r in rules if isinstance(r, ProfileRule))
        return out

    profiles = ProfileService(
        [config.resolve(p) for p in config.profiles.paths], config.profiles.active, plugin_rules=plugin_rules
    )
    classifier = Classifier(profiles)
    registry = ObservedRegistry(clock, bus, classifier, repos.registry)
    world = WorldService(clock, bus, repos.world_sections, registry=registry)
    facades.extra["world"] = world
    facades.extra["registry"] = registry

    return Services(
        config=config,
        clock=clock,
        bus=bus,
        db=db,
        repos=repos,
        plugins=plugins,
        gateway=gateway,
        fleet=fleet,
        profiles=profiles,
        classifier=classifier,
        registry=registry,
        world=world,
        hooks=ServiceHooks(fleet, world, registry),
        started_at_ms=clock.now_ms(),
        log_handlers=handlers,
    )


def create_app(
    services: Services | None = None, *, config: Config | None = None, manage_lifecycle: bool = True
) -> FastAPI:
    """Creates the FastAPI app.

    With `services`, the app uses them (tests). Without, the lifespan builds them from `config` (or `taas.toml`).
    `manage_lifecycle=False` leaves starting and stopping to the caller.
    """

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        svc = services or await build_services(config or load_config(), RealClock())
        app.state.services = svc
        if manage_lifecycle:
            await svc.start()
        try:
            yield
        finally:
            if manage_lifecycle:
                await svc.stop()

    app = FastAPI(title="TaaS", version=taas.__version__, lifespan=lifespan)
    if services is not None:
        app.state.services = services
    api.install(app)
    return app


def create_default_app() -> FastAPI:
    """Factory for `uvicorn --factory` (used by `./taas.sh dev`)."""
    return create_app()
