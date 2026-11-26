"""Scenario runner: a simulated world with turtles on a `VirtualClock`, run until a condition holds
(ARCHITECTURE 15.2). Drivers are created by the caller (`drivers.SimDriver`), which keeps `sim` below `drivers`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from taas.core import Clock, Heading, Vec3
from taas.protocol import Fuel
from taas.sim.turtle import SimTurtle
from taas.sim.world import SimWorld


@dataclass
class TurtleStats:
    turtle_id: int
    moves: int
    fuel_used: int | None


class Scenario:
    def __init__(self, world: SimWorld, clock: Clock) -> None:
        self.world = world
        self.clock = clock
        self.turtles: dict[int, SimTurtle] = {}
        self._fuel_start: dict[int, Fuel] = {}
        self.started_ms = clock.now_ms()

    def spawn(
        self,
        turtle_id: int,
        pos: Vec3,
        heading: Heading = Heading.NORTH,
        *,
        fuel: Fuel = 5000,
        equipment: Mapping[str, str | None] | None = None,
        items: Mapping[str, int] | None = None,
    ) -> SimTurtle:
        """A turtle with a diamond pickaxe (unless `equipment` says otherwise) and optional starting items."""
        t = SimTurtle(
            self.world,
            turtle_id,
            pos,
            heading,
            fuel=fuel,
            equipment=equipment if equipment is not None else {"left": "minecraft:diamond_pickaxe"},
            clock_ms=self.clock.now_ms,
        )
        for name, count in (items or {}).items():
            t.give(name, count)
        self.turtles[turtle_id] = t
        self._fuel_start[turtle_id] = fuel
        return t

    async def run(self, work: Awaitable[Any], *, timeout_s: float) -> Any:
        """Runs `work` with a budget in virtual seconds (raises `TimeoutError` when it is exceeded)."""
        return await self.clock.wait_for(work, timeout_s)

    async def run_until(self, done: Callable[[], bool], *, timeout_s: float, poll_s: float = 1.0) -> float:
        """Waits until `done()` holds. Returns the virtual seconds it took."""
        start = self.clock.now_ms()

        async def poll() -> None:
            while not done():
                await self.clock.sleep(poll_s)

        await self.clock.wait_for(poll(), timeout_s)
        return (self.clock.now_ms() - start) / 1000

    def stats(self) -> list[TurtleStats]:
        out: list[TurtleStats] = []
        for tid, t in sorted(self.turtles.items()):
            start = self._fuel_start[tid]
            used = start - t.fuel if isinstance(start, int) and isinstance(t.fuel, int) else None
            out.append(TurtleStats(tid, t.moves, used))
        return out

    def elapsed_s(self) -> float:
        return (self.clock.now_ms() - self.started_ms) / 1000
