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
from taas.blueprints import BlueprintService
from taas.content import ContentService
from taas.coord import ReservationTable
from taas.core import Bus, Clock, Config, Envelope, RealClock, load_config, setup_logging, teardown_logging
from taas.db import Database, Repositories, SettingsService, migrate
from taas.drivers import Driver, RealDriver
from taas.fleet import CapabilityProbe, FleetService, HealthThresholds, TurtleUpdate
from taas.gateway import GatewayService
from taas.llm import LlmService, build_llm_router, build_mcp, install_mcp, llm_drive
from taas.plugins import PluginLoader
from taas.processes import MachineService, PlanningService, ProcessRegistry, StockService
from taas.progression import ProgressionService
from taas.simulation import SimulationService
from taas.skills import CORE_SKILLS, SkillRegistry
from taas.swarms import SwarmService
from taas.tasks import CORE_EXPANDERS, Executor, ExpanderRegistry, SchedulerService, TaskService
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
    content: ContentService
    progression: ProgressionService
    gateway: GatewayService
    fleet: FleetService
    profiles: ProfileService
    classifier: Classifier
    registry: ObservedRegistry
    world: WorldService
    hooks: ServiceHooks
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
    settings: SettingsService
    simulations: SimulationService
    llm: LlmService
    started_at_ms: int
    log_handlers: list[logging.Handler] = field(default_factory=list)
    sim_drivers: dict[int, Driver] = field(default_factory=dict)
    """Drivers of simulated turtles (registered by the simulator); every other turtle gets a `RealDriver`."""

    def online_turtle_count(self) -> int:
        return self.fleet.online_count()

    def driver(self, turtle_id: int) -> Driver:
        """The driver for a turtle: a registered simulator driver, or a `RealDriver` through the gateway."""
        return self.executor.drivers(turtle_id)

    async def start(self) -> None:
        await self.settings.start()
        await self.content.start()
        self.plugins.activate(self.content.mod_ids())
        await self.registry.start()
        await self.world.start()
        await self.gateway.start()
        await self.fleet.start()
        await self.swarms.start()
        await self.machines.start()
        await self.stock.start()
        await self.blueprints.start()
        await self.tasks.start()
        await self.scheduler.start()
        await self.simulations.start()
        await self.llm.start()
        log.info("TaaS %s started", taas.__version__)

    async def stop(self) -> None:
        await self.llm.stop()
        await self.simulations.stop()
        await self.scheduler.stop()
        await self.executor.stop()
        await self.tasks.stop()
        await self.blueprints.stop()
        await self.stock.stop()
        await self.machines.stop()
        await self.swarms.stop()
        await self.fleet.stop()
        await self.gateway.stop()
        await self.world.stop()
        await self.registry.stop()
        await self.content.stop()
        await self.settings.stop()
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
    settings = SettingsService(config, repos, bus)
    facades.extra["settings"] = settings
    plugins = PluginLoader(
        builtin_package="taas.builtin_plugins",
        paths=[config.resolve(p) for p in config.plugins.paths],
        disabled=config.plugins.disabled,
        services=facades,
    )
    plugins.activate(None)
    content = ContentService(clock, bus, repos, config)
    progression = ProgressionService(clock, bus, repos, content)
    facades.extra["content"] = content

    def on_snapshot_changed(_env: Envelope) -> None:
        plugins.activate(content.mod_ids())

    bus.subscribe_callback("content.snapshot_changed", on_snapshot_changed)

    def probes() -> list[CapabilityProbe]:
        return [cast(CapabilityProbe, p) for p in plugins.registries.capability_probes.values() if callable(p)]

    gateway = GatewayService(clock, bus, repos.command_log)
    swarm_ref: list[SwarmService] = []

    def thresholds(swarm_id: str | None) -> HealthThresholds:
        return swarm_ref[0].thresholds(swarm_id) if swarm_ref else HealthThresholds()

    fleet = FleetService(clock, bus, repos, gateway, probes=probes, thresholds=thresholds)
    swarms = SwarmService(clock, bus, repos, fleet)
    swarm_ref.append(swarms)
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
    facades.extra["swarms"] = swarms

    # lambdas: plugin registries are rebuilt on every (re-)activation
    process_registry = ProcessRegistry(
        lambda: plugins.registries.machine_types.values(),  # noqa: PLW0108
        lambda: plugins.registries.process_types.values(),  # noqa: PLW0108
    )
    machines = MachineService(clock, bus, repos, process_registry)
    stock = StockService(clock, bus, repos, swarms, fleet)
    planning = PlanningService(content, process_registry, machines, stock, fleet)
    progression.stock_provider = stock.for_swarm
    facades.extra.update(process_registry=process_registry, machines=machines, stock=stock, planning=planning)
    blueprints = BlueprintService(
        clock,
        bus,
        repos,
        content,
        world,
        rules=lambda: plugins.registries.placement_rules.values(),  # noqa: PLW0108
    )
    facades.extra["blueprints"] = blueprints
    skills = SkillRegistry((*CORE_SKILLS, llm_drive), lambda: plugins.registries.skills.values())  # noqa: PLW0108
    expanders = ExpanderRegistry(CORE_EXPANDERS, lambda: plugins.registries.goal_expanders.values())  # noqa: PLW0108
    reservations = ReservationTable(clock, swarm_priority=swarms.priority)
    tasks = TaskService(clock, bus, repos, skills, expanders, swarms, fleet, world, services=facades)
    sim_drivers: dict[int, Driver] = {}
    hooks = ServiceHooks(fleet, world, registry)

    def driver_for(turtle_id: int) -> Driver:
        sim = sim_drivers.get(turtle_id)
        if sim is not None:
            return sim
        rec = fleet.find(turtle_id)
        return RealDriver(
            turtle_id,
            gateway,
            clock=clock,
            hooks=hooks,
            dim=rec.dim if rec is not None else "minecraft:overworld",
            peripheral_types=lambda: dict(plugins.registries.peripheral_types.items()),
        )

    executor = Executor(
        clock, tasks, fleet, swarms, skills, world, registry, reservations, profiles, driver_for, services=facades
    )
    scheduler = SchedulerService(clock, bus, tasks, fleet, swarms, skills, executor)

    async def sim_factory(cfg: Config, clk: Clock) -> Any:
        return await build_services(cfg, clk, configure_logging=False)

    simulations = SimulationService(
        config,
        clock,
        bus,
        repos,
        sim_factory,
        tasks,
        swarms,
        fleet,
        world,
        content,
        machines,
        stock,
        hooks=hooks,
        sim_drivers=sim_drivers,
        peripheral_types=lambda: dict(plugins.registries.peripheral_types.items()),
        default_world=lambda: settings.sim_default_world,
    )
    llm = LlmService(clock, bus, settings)
    facades.extra.update(simulations=simulations, llm=llm)

    svc = Services(
        config=config,
        clock=clock,
        bus=bus,
        db=db,
        repos=repos,
        plugins=plugins,
        content=content,
        progression=progression,
        gateway=gateway,
        fleet=fleet,
        profiles=profiles,
        classifier=classifier,
        registry=registry,
        world=world,
        hooks=hooks,
        swarms=swarms,
        process_registry=process_registry,
        machines=machines,
        stock=stock,
        planning=planning,
        blueprints=blueprints,
        skills=skills,
        expanders=expanders,
        reservations=reservations,
        tasks=tasks,
        executor=executor,
        scheduler=scheduler,
        settings=settings,
        simulations=simulations,
        llm=llm,
        started_at_ms=clock.now_ms(),
        log_handlers=handlers,
        sim_drivers=sim_drivers,
    )
    llm.bind(svc)
    return svc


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
            async with mcp.session_manager.run():
                yield
        finally:
            if manage_lifecycle:
                await svc.stop()

    app = FastAPI(title="TaaS", version=taas.__version__, lifespan=lifespan)
    if services is not None:
        app.state.services = services
    mcp = build_mcp(lambda: app.state.services)
    api.install(app, extra=[build_llm_router()], frontend=False)
    install_mcp(app, mcp)
    api.install_frontend(app)
    api.install_openapi(app)
    return app


def create_default_app() -> FastAPI:
    """Factory for `uvicorn --factory` (used by `./taas.sh dev`)."""
    return create_app()
