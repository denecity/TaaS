"""`WS /ws`: topic subscriptions, world regions with deltas, errors, and dropping clients that fall behind."""

from __future__ import annotations

from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from taas.api.ws_hub import QUEUE_SIZE, HubClient
from taas.app import create_app
from taas.core import OVERWORLD, BlockPos, Bus, Config, VirtualClock
from taas.world import Source


def services(client: TestClient) -> Any:
    return client.app.state.services  # type: ignore[attr-defined]


def until(ws: Any, kind: str) -> dict[str, Any]:
    """The next message of `kind` (events of other kinds the server sends meanwhile are skipped)."""
    for _ in range(200):
        msg = ws.receive_json()
        if msg["type"] == kind:
            return msg
    raise AssertionError(f"no {kind} message")


def test_topics_ping_and_errors(config: Config) -> None:
    with TestClient(create_app(config=config)) as client, client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and "task.updated" in hello["topics"]
        ws.send_json({"op": "ping"})
        assert ws.receive_json()["type"] == "pong"

        ws.send_json({"op": "subscribe", "topics": ["swarm.*"]})
        ws.send_json({"op": "ping"})
        until(ws, "pong")  # the subscription is in place once the ping is answered
        sw = client.post("/api/swarms", json={"name": "ws"}).json()
        ev = until(ws, "event")
        assert ev["topic"] == "swarm.updated" and ev["payload"]["swarm"]["id"] == sw["id"]

        ws.send_json({"op": "unsubscribe", "topics": ["swarm.*"]})
        ws.send_json({"op": "ping"})
        until(ws, "pong")
        client.patch(f"/api/swarms/{sw['id']}", json={"color": "#000000"})
        ws.send_json({"op": "ping"})
        assert ws.receive_json()["type"] == "pong"  # no event in between

        ws.send_json({"op": "nope"})
        assert ws.receive_json() == {"type": "error", "message": "unknown op 'nope'"}
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"op": "subscribe", "topics": "swarm.*"})
        assert "list of strings" in ws.receive_json()["message"]


def test_region_sections_and_deltas(config: Config) -> None:
    with TestClient(create_app(config=config)) as client:
        world = services(client).world

        def put(x: int, y: int, z: int, name: str) -> None:
            world.set_block(BlockPos(OVERWORLD, x, y, z), name, Source.INSPECT, 0)

        client.portal.call(put, 1, 64, 1, "minecraft:stone")  # type: ignore[union-attr]
        with client.websocket_connect("/ws") as ws:
            until(ws, "hello")
            ws.send_json({"op": "region", "dim": OVERWORLD, "x1": 0, "y1": 60, "z1": 0, "x2": 15, "y2": 70, "z2": 15})
            sections = until(ws, "sections")
            assert [s["key"] for s in sections["sections"]] == [[0, 4, 0]]
            assert sections["sections"][0]["known"] == 1

            client.portal.call(put, 2, 64, 2, "minecraft:dirt")  # type: ignore[union-attr]
            delta = until(ws, "delta")
            cells = {(c["x"], c["y"], c["z"]): c["block"] for c in delta["cells"]}
            assert cells[(2, 64, 2)] == "minecraft:dirt"  # (with any change still batched from before)

            client.portal.call(put, 100, 64, 100, "minecraft:dirt")  # type: ignore[union-attr]  # outside
            ws.send_json({"op": "region"})  # drop the region
            ws.send_json({"op": "ping"})
            assert ws.receive_json()["type"] == "pong"
            client.portal.call(put, 3, 64, 3, "minecraft:dirt")  # type: ignore[union-attr]
            ws.send_json({"op": "ping"})
            assert ws.receive_json()["type"] == "pong"


class _NoSocket:
    async def send_text(self, text: str) -> None:
        raise AssertionError("not sent in this test")


class _Svc:
    def __init__(self) -> None:
        self.clock = VirtualClock()
        self.bus = Bus(self.clock)


def test_a_slow_client_is_dropped() -> None:
    hub = HubClient(_NoSocket(), _Svc())  # type: ignore[arg-type]
    for i in range(QUEUE_SIZE):
        hub.send({"type": "event", "i": i})
    assert not hub.too_slow and hub.out.qsize() == QUEUE_SIZE
    hub.send({"type": "event", "i": "one too many"})
    assert hub.too_slow
    assert hub.out.qsize() == 1 and hub.out.get_nowait() is None  # only the close marker is left
    hub.send({"type": "event"})
    assert hub.out.empty()
    hub.close()


def test_the_socket_closes_with_1013_when_too_slow(config: Config, monkeypatch: Any) -> None:
    import taas.api.ws_hub as hub_module

    monkeypatch.setattr(hub_module, "QUEUE_SIZE", 3)
    with TestClient(create_app(config=config)) as client, client.websocket_connect("/ws") as ws:
        bus = services(client).bus

        def flood() -> None:
            for i in range(50):
                bus.publish("settings.updated", _settings_event(i))

        ws.send_json({"op": "subscribe", "topics": ["settings.*"]})
        ws.send_json({"op": "ping"})
        until(ws, "pong")
        client.portal.call(flood)  # type: ignore[union-attr]
        with pytest.raises(WebSocketDisconnect) as dropped:
            for _ in range(100):
                ws.receive_json()
        assert dropped.value.code == 1013


def _settings_event(i: int) -> Any:
    from taas.db import SettingsUpdated, SettingsView
    from taas.db.settings import LlmSettingsView

    view = SettingsView(
        llm=LlmSettingsView(api_key_set=False, model=str(i), max_steps=1, auto_repair=False, base_url=""),
        sim_default_world="flat",
        public_url="",
    )
    return SettingsUpdated(settings=view)
