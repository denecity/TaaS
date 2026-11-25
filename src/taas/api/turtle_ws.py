"""The `/ws/turtle` websocket endpoint (FastAPI) and the Starlette transport adapter."""

from __future__ import annotations

import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from taas.api.deps import ws_services
from taas.gateway import GatewayService, TransportClosed

TURTLE_WS_PATH = "/ws/turtle"


class WebSocketTransport:
    """`Transport` over a Starlette websocket."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.closed = False

    async def send_text(self, text: str) -> None:
        if self.closed:
            raise TransportClosed("closed")
        try:
            await self.ws.send_text(text)
        except (WebSocketDisconnect, RuntimeError) as e:
            self.closed = True
            raise TransportClosed(str(e) or "disconnected") from None

    async def receive_text(self) -> str:
        if self.closed:
            raise TransportClosed("closed")
        try:
            msg = await self.ws.receive()
        except (WebSocketDisconnect, RuntimeError) as e:
            self.closed = True
            raise TransportClosed(str(e) or "disconnected") from None
        if msg["type"] == "websocket.disconnect":
            self.closed = True
            raise TransportClosed(f"disconnected ({msg.get('code', 1000)})")
        text = msg.get("text")
        if text is None:
            data = msg.get("bytes") or b""
            # Firmware text frames carry raw bytes since CC: Tweaked 1.109 (SPEC P7); output is ASCII anyway.
            text = data.decode("latin-1")
        return text

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(RuntimeError):
            await self.ws.close(code, reason)


def build_router() -> APIRouter:
    """The turtle websocket route, served by the app's `GatewayService`."""
    router = APIRouter()

    @router.websocket(TURTLE_WS_PATH)
    async def turtle_socket(websocket: WebSocket) -> None:  # pyright: ignore[reportUnusedFunction]
        gateway: GatewayService = ws_services(websocket).gateway
        await websocket.accept()
        await gateway.serve(WebSocketTransport(websocket))

    return router
