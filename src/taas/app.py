"""Service wiring and FastAPI app creation: the only wiring place (IMPLEMENTATION_PLAN 3.2).

`build_services(config, clock)` constructs every service explicitly, in dependency order. `create_app(services)`
creates the FastAPI app. There is no module-level state: tests build their own `Services` with a `VirtualClock`,
a temporary database and the simulator driver.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI

import taas
from taas import api
from taas.core import Bus, Clock, Config, RealClock, load_config, setup_logging, teardown_logging
from taas.db import Database, Repositories, migrate
from taas.plugins import PluginLoader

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


@dataclass(frozen=True)
class Services:
    """Every service, constructed by `build_services`. Started and stopped in dependency order."""

    config: Config
    clock: Clock
    bus: Bus
    db: Database
    repos: Repositories
    plugins: PluginLoader
    started_at_ms: int
    log_handlers: list[logging.Handler] = field(default_factory=list)

    def online_turtle_count(self) -> int:
        return 0

    async def start(self) -> None:
        log.info("TaaS %s started", taas.__version__)

    async def stop(self) -> None:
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

    return Services(
        config=config,
        clock=clock,
        bus=bus,
        db=db,
        repos=repos,
        plugins=plugins,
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
