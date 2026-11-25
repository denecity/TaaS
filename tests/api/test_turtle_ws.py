from __future__ import annotations

import json
import time

from starlette.testclient import TestClient

from taas.app import create_app
from taas.core import Config
from taas.protocol import FIRMWARE_VERSION, PROTOCOL_VERSION


def test_turtle_websocket_end_to_end(config: Config) -> None:
    app = create_app(config=config)
    with TestClient(app) as client, client.websocket_connect("/ws/turtle") as ws:
        hello = {
            "type": "hello",
            "computer_id": 12,
            "boot": "b1",
            "firmware": FIRMWARE_VERSION,
            "protocol": PROTOCOL_VERSION,
            "label": "ws-test",
            "pose": None,
        }
        ws.send_text(json.dumps(hello))
        deadline = time.monotonic() + 5
        online = 0
        while time.monotonic() < deadline:
            online = client.get("/api/health").json()["turtles_online"]
            if online == 1:
                break
            time.sleep(0.02)
        assert online == 1
        # The fleet refreshes the new turtle: the first server message is an exec.
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "exec" and "taas.inventory" in msg["src"]
        ws.send_bytes(json.dumps({"type": "heartbeat", "t": 1, "fuel": 99}).encode("latin-1"))
