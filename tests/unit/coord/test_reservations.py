from __future__ import annotations

import asyncio

import pytest

from taas.coord import DeadlockDetector, ReplanRequired, ReservationTable
from taas.core import VirtualClock

D = "minecraft:overworld"


def c(x: int, y: int = 64, z: int = 0) -> tuple[str, int, int, int]:
    return (D, x, y, z)


async def test_reserve_conflict_release_expiry(vclock: VirtualClock) -> None:
    t = ReservationTable(vclock)
    assert t.try_reserve(1, "s", [c(0), c(1)], "path", ttl_s=5) == []
    conflicts = t.try_reserve(2, "s", [c(1), c(2)], "path")
    assert [x.cell for x in conflicts] == [c(1)]
    assert t.holder(c(2)) is None  # all or nothing
    assert t.try_reserve(1, "s", [c(1)], "occupy") == []  # own cells
    assert t.status_for(2, c(1)) == "blocked" and t.status_for(2, c(0)) == "wait" and t.status_for(1, c(0)) == "free"
    t.release(1, [c(1)])
    assert t.holder(c(1)) is None
    await vclock.sleep(6)
    assert t.holder(c(0)) is None and t.all() == []


async def test_acquire_waits_then_times_out(vclock: VirtualClock) -> None:
    t = ReservationTable(vclock)
    t.try_reserve(1, "s", [c(0)], "occupy")

    async def free_later() -> None:
        await vclock.sleep(3)
        t.release(1)

    task = asyncio.create_task(free_later())
    start = vclock.now_ms()
    assert await t.acquire(2, "s", [c(0)], "path", wait_timeout_s=10)
    assert vclock.now_ms() - start == 3000
    await task
    assert not await t.acquire(3, "s", [c(0)], "path", wait_timeout_s=2)
    assert t.waits == {}


async def test_higher_priority_pushes_path_holders(vclock: VirtualClock) -> None:
    prio = {"high": 10, "low": 0}
    t = ReservationTable(vclock, swarm_priority=lambda s: prio.get(s or "", 0))
    told: list[int] = []
    t.on_replan.append(told.append)
    t.try_reserve(1, "low", [c(0)], "path")
    assert await t.acquire(2, "high", [c(0)], "path", wait_timeout_s=0.1)
    assert told == [1] and t.replan_requested(1)
    # a low-priority turtle doesn't push a high-priority one
    t.try_reserve(3, "high", [c(5)], "path")
    assert not await t.acquire(4, "low", [c(5)], "path", wait_timeout_s=1)
    # work areas are never pushed
    t.try_reserve(5, "low", [c(9)], "work_area")
    assert not await t.acquire(6, "high", [c(9)], "dig", wait_timeout_s=1)


def test_cycle_detection_and_victim() -> None:
    assert DeadlockDetector.cycles({1: 2, 2: 3, 3: 1, 4: 1}) == [[1, 2, 3]]
    assert DeadlockDetector.cycles({1: 2, 2: 3}) == []
    assert DeadlockDetector.victim([1, 2, 3], lambda t: 0) == 3
    assert DeadlockDetector.victim([1, 2, 3], lambda t: {1: 0, 2: 5, 3: 5}[t]) == 1


async def test_deadlock_is_broken(vclock: VirtualClock) -> None:
    t = ReservationTable(vclock)
    t.try_reserve(1, "s", [c(0)], "occupy")
    t.try_reserve(2, "s", [c(1)], "occupy")
    a = asyncio.create_task(t.acquire(1, "s", [c(1)], "path", wait_timeout_s=30))
    await vclock.sleep(0.1)
    with pytest.raises(ReplanRequired):  # turtle 2 (highest id) gives way
        await t.acquire(2, "s", [c(0)], "path", wait_timeout_s=30)
    assert t.deadlocks_broken == 1
    t.release(2)
    assert await a
