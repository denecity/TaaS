from __future__ import annotations

import httpx

from taas.app import build_services, create_app
from taas.core import Config, VirtualClock


async def test_health(config: Config, vclock: VirtualClock) -> None:
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        app = create_app(services, manage_lifecycle=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            r = await client.get("/api/health")
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "ok"
            assert body["turtles_online"] == 0
            assert body["content_snapshot"] is None
            r = await client.get("/api/nope")
            assert r.status_code == 404
