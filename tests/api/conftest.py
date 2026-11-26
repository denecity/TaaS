"""An API client against `create_app` on test services (virtual clock, temporary database, simulated world)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest

from taas.app import Services, build_services, create_app
from taas.core import Config, VirtualClock
from taas.sim import Flat, Scenario, SimWorld


@dataclass
class Api:
    services: Services
    client: httpx.AsyncClient
    sim: SimWorld
    sc: Scenario


@pytest.fixture
async def api(config: Config, vclock: VirtualClock) -> AsyncIterator[Api]:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        app = create_app(services, manage_lifecycle=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            yield Api(services, client, sim, sc)
