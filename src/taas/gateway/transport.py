"""The transport a turtle connection runs over: a websocket in production, an in-memory pipe in tests."""

from __future__ import annotations

import asyncio
from typing import Protocol


class TransportClosed(Exception):
    """The connection is gone. `reason` says why, if known."""

    def __init__(self, reason: str = "closed") -> None:
        super().__init__(reason)
        self.reason = reason


class Transport(Protocol):
    """A bidirectional text-message channel to one turtle."""

    async def send_text(self, text: str) -> None:
        """Sends one message. Raises `TransportClosed` if the connection is gone."""
        ...

    async def receive_text(self) -> str:
        """Waits for the next message. Raises `TransportClosed` when the connection ends."""
        ...

    async def close(self, code: int = 1000, reason: str = "") -> None:
        """Closes the connection. Idempotent."""
        ...


_CLOSED = object()


class MemoryTransport:
    """One end of an in-memory message pipe (see `memory_pipe`)."""

    def __init__(self, inbox: asyncio.Queue[object], outbox: asyncio.Queue[object]) -> None:
        self._inbox = inbox
        self._outbox = outbox
        self.closed = False
        self.close_reason = ""
        self.peer: MemoryTransport | None = None

    async def send_text(self, text: str) -> None:
        self.send_nowait(text)

    def send_nowait(self, text: str) -> None:
        if self.closed:
            raise TransportClosed(self.close_reason or "closed")
        self._outbox.put_nowait(text)

    async def receive_text(self) -> str:
        if self.closed and self._inbox.empty():
            raise TransportClosed(self.close_reason or "closed")
        item = await self._inbox.get()
        if item is _CLOSED:
            self.closed = True
            raise TransportClosed(self.close_reason or "closed by peer")
        assert isinstance(item, str)
        return item

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.close_nowait(code, reason)

    def close_nowait(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        self.close_reason = reason or f"closed ({code})"
        self._inbox.put_nowait(_CLOSED)
        if self.peer is not None and not self.peer.closed:
            self.peer.close_reason = self.close_reason
            self._outbox.put_nowait(_CLOSED)


def memory_pipe() -> tuple[MemoryTransport, MemoryTransport]:
    """Two connected transports: what one sends, the other receives."""
    a_to_b: asyncio.Queue[object] = asyncio.Queue()
    b_to_a: asyncio.Queue[object] = asyncio.Queue()
    a = MemoryTransport(inbox=b_to_a, outbox=a_to_b)
    b = MemoryTransport(inbox=a_to_b, outbox=b_to_a)
    a.peer, b.peer = b, a
    return a, b
