"""`WS /ws`: the UI websocket hub (ARCHITECTURE 12.3, 13.1; IMPLEMENTATION_PLAN 3.10).

Client → server (JSON text frames):
- `{"op": "subscribe", "topics": ["turtle.*", "task.updated"]}` / `{"op": "unsubscribe", "topics": [...]}`
- `{"op": "region", "dim": "minecraft:overworld", "x1": .., "y1": .., "z1": .., "x2": .., "y2": .., "z2": ..}`:
  replaces the world region; the server answers with `sections` and then sends `delta` messages for changed cells
  inside it. `{"op": "region"}` without a box drops the region.
- `{"op": "ping"}`

Server → client:
- `{"type": "hello", "topics": [...]}` on connect (every topic there is)
- `{"type": "event", "topic": .., "t": .., "payload": {..}}` for bus events matching the subscription
- `{"type": "sections", "dim": .., "sections": [SectionData...]}`, `{"type": "delta", "dim": .., "cells": [..]}`
- `{"type": "pong", "t": ..}`, `{"type": "error", "message": ..}`

A client that falls `QUEUE_SIZE` messages behind is disconnected (close code 1013) instead of slowing publishers.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from taas.api.deps import ApiServices, ws_services
from taas.api.world import encode_section, region_box
from taas.core import SubscriberDropped, TaasError, Vec3
from taas.world import DeltaCell

log = logging.getLogger("taas.api.ws")
UI_WS_PATH = "/ws"
QUEUE_SIZE = 1000
CLOSE_TOO_SLOW = 1013


class _TooSlow(Exception):
    pass


class HubClient:
    def __init__(self, ws: WebSocket, svc: ApiServices) -> None:
        self.ws = ws
        self.svc = svc
        self.out: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=QUEUE_SIZE + 1)
        self.sub = svc.bus.subscribe(maxsize=QUEUE_SIZE)
        self._region_off: Callable[[], None] | None = None
        self.too_slow = False

    def send(self, msg: dict[str, Any]) -> None:
        if self.too_slow:
            return
        if self.out.qsize() >= QUEUE_SIZE:
            self._drop()
            return
        self.out.put_nowait(msg)

    def _drop(self) -> None:
        """Too far behind: empties the queue and leaves only the close marker for the writer."""
        self.too_slow = True
        while not self.out.empty():
            self.out.get_nowait()
        self.out.put_nowait(None)
        log.warning("ui websocket client dropped after %d unsent messages", QUEUE_SIZE)

    async def pump(self) -> None:
        """Bus events → outgoing queue."""
        try:
            async for env in self.sub:
                self.send({"type": "event", **env.to_json_dict()})
        except SubscriberDropped:
            if not self.too_slow:
                self._drop()

    async def writer(self) -> None:
        while True:
            msg = await self.out.get()
            if msg is None:
                raise _TooSlow
            await self.ws.send_text(json.dumps(msg, separators=(",", ":"), default=str))

    async def reader(self) -> None:
        while True:
            text = await self.ws.receive_text()
            try:
                msg = json.loads(text)
                if not isinstance(msg, dict):
                    raise ValueError("expected an object")
                await self.handle(msg)  # pyright: ignore[reportUnknownArgumentType]
            except (ValueError, KeyError, TypeError, ValidationError, TaasError) as e:
                self.send({"type": "error", "message": str(e)})

    async def handle(self, msg: dict[str, Any]) -> None:
        op = msg.get("op")
        if op == "subscribe":
            self.sub.add_patterns(_patterns(msg))
        elif op == "unsubscribe":
            self.sub.remove_patterns(_patterns(msg))
        elif op == "region":
            await self.set_region(msg)
        elif op == "ping":
            self.send({"type": "pong", "t": self.svc.clock.now_ms()})
        else:
            raise ValueError(f"unknown op {op!r}")

    async def set_region(self, msg: dict[str, Any]) -> None:
        if self._region_off is not None:
            self._region_off()
            self._region_off = None
        if "x1" not in msg:
            return
        dim = str(msg.get("dim") or "minecraft:overworld")
        box = region_box(
            Vec3(int(msg["x1"]), int(msg["y1"]), int(msg["z1"])), Vec3(int(msg["x2"]), int(msg["y2"]), int(msg["z2"]))
        )

        def on_delta(cells: list[DeltaCell]) -> None:
            self.send({"type": "delta", "dim": dim, "cells": [c.model_dump(mode="json") for c in cells]})

        self._region_off = self.svc.world.subscribe_region(dim, box, on_delta)
        sections = [s for s in await self.svc.world.load_region(dim, box) if s.known_count() > 0]
        self.send(
            {
                "type": "sections",
                "dim": dim,
                "sections": [encode_section(s).model_dump(mode="json") for s in sorted(sections, key=lambda s: s.key)],
            }
        )

    def close(self) -> None:
        self.sub.close()
        if self._region_off is not None:
            self._region_off()
            self._region_off = None


def _patterns(msg: dict[str, Any]) -> list[str]:
    topics = msg.get("topics", [])
    if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):  # pyright: ignore[reportUnknownVariableType]
        raise ValueError("topics must be a list of strings")
    return list(topics)  # pyright: ignore[reportUnknownArgumentType]


def build_router() -> APIRouter:
    router = APIRouter()

    @router.websocket(UI_WS_PATH)
    async def ui_socket(websocket: WebSocket) -> None:  # pyright: ignore[reportUnusedFunction]
        svc = ws_services(websocket)
        await websocket.accept()
        client = HubClient(websocket, svc)
        client.send({"type": "hello", "topics": sorted(svc.bus.topics)})
        tasks = [
            asyncio.create_task(client.reader(), name="ui-ws-reader"),
            asyncio.create_task(client.writer(), name="ui-ws-writer"),
            asyncio.create_task(client.pump(), name="ui-ws-pump"),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                exc = t.exception()
                if isinstance(exc, _TooSlow):
                    with contextlib.suppress(Exception):
                        await websocket.close(CLOSE_TOO_SLOW, "too slow")
                elif exc is not None and not isinstance(exc, (WebSocketDisconnect, RuntimeError)):
                    log.warning("ui websocket ended: %s", exc)
        finally:
            client.close()
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t

    return router
