"""The real firmware, running in the Lua emulator, connected to a `GatewayService` over an in-memory transport.

The emulator's clock follows the service clock (normally a `VirtualClock`), so gateway, drivers and firmware all
run in one virtual timeline. This is the "fake firmware" of IMPLEMENTATION_PLAN P3, except that it isn't fake:
the server is tested against `firmware/kinsky_turtle.lua` itself.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

from taas.core import Clock
from taas.gateway import GatewayService, MemoryTransport, TransportClosed, memory_pipe
from tests.firmware.harness import Firmware


class EmulatedTurtle:
    """One emulated turtle. `async with turtle.running():` boots it and keeps it running."""

    def __init__(
        self,
        gateway: GatewayService,
        clock: Clock,
        *,
        computer_id: int = 1,
        label: str | None = None,
        firmware: Firmware | None = None,
        pose: tuple[int, int, int, int] | None = (0, 64, 0, 0),
    ) -> None:
        self.gateway = gateway
        self.clock = clock
        self.fw = firmware or Firmware()
        self.H: Any = self.fw.H
        self.H.computer_id = computer_id
        if label is not None:
            self.H.label = label
        self.id = computer_id
        if pose is not None:
            x, y, z, h = pose
            self.world.x, self.world.y, self.world.z, self.world.heading = x, y, z, h
            self.fw.H.write_file(
                "/.taas/pose",
                f'{{pose={{x={x},y={y},z={z},heading={h},source="server",fix_source="server",'
                f"moves_since_fix=0,uncertain=false,heading_uncertain=false,t=0}}}}",
            )
        self._wake = asyncio.Event()
        self._transport: MemoryTransport | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._runner: asyncio.Task[None] | None = None
        self.connections = 0
        self.H.on_connect = self._on_connect
        self.H.on_send = self._on_send
        self.H.on_firmware_close = self._on_firmware_close

    @property
    def world(self) -> Any:
        return self.fw.world

    # -- emulator callbacks (called synchronously from Lua)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_connect(self, url: str) -> None:
        turtle_end, server_end = memory_pipe()
        self._transport = turtle_end
        self.connections += 1
        self._spawn(self.gateway.serve(server_end))
        self._spawn(self._read(turtle_end))

    def _on_send(self, msg: str) -> None:
        t = self._transport
        if t is not None and not t.closed:
            t.send_nowait(msg)

    def _on_firmware_close(self) -> None:
        t, self._transport = self._transport, None
        if t is not None:
            t.close_nowait(1000, "closed by turtle")

    async def _read(self, transport: MemoryTransport) -> None:
        try:
            while True:
                text = await transport.receive_text()
                if self.H.socket_open() and transport is self._transport:
                    self.H.server_send(text)
                    self._wake.set()
        except TransportClosed:
            if transport is self._transport:
                self._transport = None
                self.H.server_close()
                self._wake.set()

    # -- running

    async def _run(self) -> None:
        self.H.now = self.clock.now_ms()
        self.fw.boot(run_ms=0)
        while not self.fw.exited:
            self.H.run_to(self.clock.now_ms())
            self.fw.check()
            nd = self.H.next_due()
            delay = None if nd is None else max(0.0, (nd - self.clock.now_ms()) / 1000)
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await self.clock.wait_for(self._wake.wait(), delay)

    def start(self) -> None:
        self._runner = asyncio.get_running_loop().create_task(self._run(), name=f"emulated-turtle-{self.id}")

    async def stop(self) -> None:
        if self._runner is not None:
            self._runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None
        if self._transport is not None:
            self._transport.close_nowait(1001, "emulator stopped")
            self._transport = None
        for t in list(self._tasks):
            t.cancel()
        for t in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    @contextlib.asynccontextmanager
    async def running(self, *, wait_online: bool = True) -> AsyncIterator[EmulatedTurtle]:
        self.start()
        try:
            if wait_online:
                await self.wait_online()
            yield self
        finally:
            await self.stop()

    async def wait_online(self, timeout: float = 30) -> None:
        async def poll() -> None:
            while not self.gateway.is_online(self.id):
                await self.clock.sleep(0.05)

        await self.clock.wait_for(poll(), timeout)

    # -- test controls

    def drop_connection(self) -> None:
        """The server closes the socket (the turtle sees `websocket_closed` and reconnects)."""
        t, self._transport = self._transport, None
        if t is not None:
            t.close_nowait(1006, "connection lost")
        self.H.server_close()
        self._wake.set()

    def reboot(self) -> None:
        """Restarts the firmware, like a chunk reload or a reboot: new boot id, pose from the journal."""
        t, self._transport = self._transport, None
        if t is not None:
            t.close_nowait(1006, "turtle rebooted")
        self.H.now = self.clock.now_ms()
        self.fw.boot(run_ms=0)
        self._wake.set()

    def queue_event(self, *args: Any) -> None:
        self.H.queue_event(*args)
        self._wake.set()

    def block(self, x: int, y: int, z: int, name: str = "minecraft:stone") -> None:
        self.H.set_block(x, y, z, name)
