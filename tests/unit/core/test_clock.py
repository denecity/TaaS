from __future__ import annotations

import asyncio

import pytest

from taas.core import RealClock, VirtualClock


async def test_virtual_sleeps_wake_in_time_order(vclock: VirtualClock) -> None:
    start = vclock.now_ms()
    order: list[tuple[str, int]] = []

    async def sleeper(name: str, s: float) -> None:
        await vclock.sleep(s)
        order.append((name, vclock.now_ms() - start))

    await asyncio.gather(sleeper("c", 30), sleeper("a", 10), sleeper("b", 20), sleeper("a2", 10))
    assert order == [("a", 10_000), ("a2", 10_000), ("b", 20_000), ("c", 30_000)]


async def test_virtual_time_does_not_pass_while_computing(vclock: VirtualClock) -> None:
    t0 = vclock.now_ms()
    for _ in range(1000):
        await asyncio.sleep(0)
    assert vclock.now_ms() == t0


async def test_long_virtual_sleep_is_fast(vclock: VirtualClock) -> None:
    loop = asyncio.get_running_loop()
    real0 = loop.time()
    await vclock.sleep(3600)
    assert loop.time() - real0 < 2.0
    assert vclock.timers_fired >= 1


async def test_call_later_and_cancel(vclock: VirtualClock) -> None:
    fired: list[str] = []
    vclock.call_later(1, lambda: fired.append("a"))
    h = vclock.call_later(2, lambda: fired.append("b"))
    h.cancel()
    await vclock.sleep(5)
    assert fired == ["a"]


async def test_wait_for_times_out_in_virtual_time(vclock: VirtualClock) -> None:
    t0 = vclock.now_ms()
    with pytest.raises(TimeoutError):
        await vclock.wait_for(vclock.sleep(100), timeout=5)
    assert vclock.now_ms() - t0 == 5000
    assert await vclock.wait_for(asyncio.sleep(0, result=7), timeout=1) == 7


async def test_busy_blocks_advancing(vclock: VirtualClock) -> None:
    t0 = vclock.now_ms()

    def blocking() -> int:
        import time

        time.sleep(0.05)
        return 3

    task = asyncio.ensure_future(vclock.sleep(1))
    assert await vclock.run_sync(blocking) == 3
    # The sleeper could only fire after the thread work finished, so time moved by exactly 1 s at most.
    await task
    assert vclock.now_ms() - t0 == 1000


async def test_real_clock_wait_for() -> None:
    clock = RealClock()
    with pytest.raises(TimeoutError):
        await clock.wait_for(asyncio.sleep(1), timeout=0.01)
    assert clock.now_ms() > 1_600_000_000_000
