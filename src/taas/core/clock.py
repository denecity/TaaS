"""Clocks: the only place that touches wall time or asyncio timers (IMPLEMENTATION_PLAN 3.4).

`RealClock` wraps asyncio. `VirtualClock` is a discrete-event clock for simulations: whenever every task is
waiting (the event loop has nothing ready and no tracked external work is in flight), it jumps to the next
scheduled wake-up, so simulations run as fast as the CPU allows.
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from typing import Any, Protocol, TypeVar

import anyio.to_thread

T = TypeVar("T")


class Handle(Protocol):
    """A scheduled callback that can be cancelled."""

    def cancel(self) -> None: ...


class Clock(Protocol):
    """Time source used by every service. Tests pass a `VirtualClock`."""

    def now_ms(self) -> int:
        """Milliseconds since the Unix epoch (virtual for `VirtualClock`)."""
        ...

    def monotonic(self) -> float:
        """Seconds on a monotonic scale, for measuring durations."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Sleep on this clock's time scale."""
        ...

    def call_later(self, seconds: float, cb: Callable[[], None]) -> Handle:
        """Run `cb` after `seconds` on this clock's time scale."""
        ...

    async def wait_for(self, aw: Awaitable[T], timeout: float | None) -> T:
        """Await `aw`, raising `TimeoutError` after `timeout` seconds of clock time."""
        ...

    def busy(self) -> contextlib.AbstractContextManager[None]:
        """Marks external work in flight (threads, processes). A virtual clock doesn't advance meanwhile."""
        ...

    async def run_sync(self, fn: Callable[..., T], *args: Any) -> T:
        """Run blocking `fn(*args)` in a worker thread while the clock is marked busy."""
        ...


async def _wait_for(clock: Clock, aw: Awaitable[T], timeout: float | None) -> T:
    if timeout is None:
        return await aw
    task: asyncio.Future[T] = asyncio.ensure_future(aw)
    timed_out = False

    def on_timeout() -> None:
        nonlocal timed_out
        if not task.done():
            timed_out = True
            task.cancel()

    handle = clock.call_later(max(0.0, timeout), on_timeout)
    try:
        return await task
    except asyncio.CancelledError:
        if timed_out:
            raise TimeoutError(f"timed out after {timeout} s") from None
        raise
    finally:
        handle.cancel()


class RealClock:
    """Wall-clock time on the running asyncio loop."""

    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    def call_later(self, seconds: float, cb: Callable[[], None]) -> Handle:
        return asyncio.get_running_loop().call_later(max(0.0, seconds), cb)

    async def wait_for(self, aw: Awaitable[T], timeout: float | None) -> T:
        return await _wait_for(self, aw, timeout)

    @contextlib.contextmanager
    def busy(self) -> Generator[None]:
        yield

    async def run_sync(self, fn: Callable[..., T], *args: Any) -> T:
        return await anyio.to_thread.run_sync(fn, *args)


class _Timer:
    __slots__ = ("cancelled", "cb", "when")

    def __init__(self, when: float, cb: Callable[[], None]) -> None:
        self.when = when
        self.cb = cb
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class VirtualClock:
    """Discrete-event clock. Start the advancer with `async with clock.running():`.

    Time only moves when the loop is idle: no ready callbacks and no `busy()` work in flight. Then it jumps to the
    earliest scheduled timer and fires it. Real time spent computing does not count.
    """

    def __init__(self, start_ms: int = 1_700_000_000_000) -> None:
        self._now = float(start_ms)
        self._heap: list[tuple[float, int, _Timer]] = []
        self._seq = itertools.count()
        self._busy = 0
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self.timers_fired = 0

    # -- Clock protocol
    def now_ms(self) -> int:
        return int(self._now)

    def monotonic(self) -> float:
        return self._now / 1000.0

    def call_later(self, seconds: float, cb: Callable[[], None]) -> Handle:
        timer = _Timer(self._now + max(0.0, seconds) * 1000.0, cb)
        heapq.heappush(self._heap, (timer.when, next(self._seq), timer))
        if self._wake is not None:
            self._wake.set()
        return timer

    async def sleep(self, seconds: float) -> None:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()

        def wake() -> None:
            if not fut.done():
                fut.set_result(None)

        handle = self.call_later(seconds, wake)
        try:
            await fut
        finally:
            handle.cancel()

    async def wait_for(self, aw: Awaitable[T], timeout: float | None) -> T:
        return await _wait_for(self, aw, timeout)

    @contextlib.contextmanager
    def busy(self) -> Generator[None]:
        self._busy += 1
        try:
            yield
        finally:
            self._busy -= 1
            if self._wake is not None:
                self._wake.set()

    async def run_sync(self, fn: Callable[..., T], *args: Any) -> T:
        with self.busy():
            return await anyio.to_thread.run_sync(fn, *args)

    # -- advancing
    def advance_to(self, t_ms: int) -> None:
        """Move time forward without firing timers (only for setting up tests)."""
        self._now = max(self._now, float(t_ms))

    async def _settle(self) -> None:
        """Returns once the loop has nothing ready and no tracked external work is in flight."""
        loop = asyncio.get_running_loop()
        idle_rounds = 0
        while idle_rounds < 3:
            if self._busy > 0:
                idle_rounds = 0
                await asyncio.sleep(0.0005)  # real time: waiting for a thread or process
                continue
            await asyncio.sleep(0)
            ready = len(getattr(loop, "_ready", ()))
            idle_rounds = idle_rounds + 1 if ready == 0 else 0

    async def _run(self) -> None:
        self._wake = asyncio.Event()
        while True:
            await self._settle()
            while self._heap and self._heap[0][2].cancelled:
                heapq.heappop(self._heap)
            if not self._heap:
                self._wake.clear()
                await self._wake.wait()
                continue
            when, _, timer = heapq.heappop(self._heap)
            self._now = max(self._now, when)
            self.timers_fired += 1
            timer.cb()

    def start(self) -> None:
        """Start advancing time on the running loop."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="virtual-clock")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncGenerator[VirtualClock]:
        self.start()
        try:
            yield self
        finally:
            await self.stop()


def elapsed_ms(clock: Clock, since_monotonic: float) -> int:
    """Milliseconds elapsed on `clock` since a `clock.monotonic()` reading."""
    return round((clock.monotonic() - since_monotonic) * 1000)
