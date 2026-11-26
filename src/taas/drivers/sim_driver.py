"""SimDriver: TurtleAPI calls run against a `SimTurtle` on the service clock (ARCHITECTURE 15.1)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from taas.core import OVERWORLD, Clock, TurtleCommandFailed
from taas.drivers.api import Call, DriverHooks, RunOutcome
from taas.drivers.base import Driver
from taas.protocol import Pose, Result, ResultError, StepResult
from taas.sim import DEFAULT_TICK_COSTS, TICK_MS, LuaUnsupported, SimLuaError, SimTurtle, run_chunk


class SimDriver(Driver):
    """Drives a simulated turtle. Each round trip costs `round_trip` ticks plus the ticks of its calls."""

    def __init__(
        self,
        turtle: SimTurtle,
        *,
        clock: Clock,
        hooks: DriverHooks | None = None,
        dim: str = OVERWORLD,
        peripheral_types: Callable[[], Mapping[str, Any]] = dict,
        tick_costs: Mapping[str, int] | None = None,
    ) -> None:
        super().__init__(turtle.id, clock=clock, hooks=hooks, dim=dim, peripheral_types=peripheral_types)
        self.turtle = turtle
        self.tick_costs = {**DEFAULT_TICK_COSTS, **(tick_costs or {})}
        self._lock = asyncio.Lock()
        turtle.clock_ms = clock.now_ms

    def current_pose(self) -> Pose | None:
        return self.turtle.pose()

    async def _spend(self, ticks: int) -> None:
        if ticks > 0:
            await self.clock.sleep(ticks * TICK_MS / 1000)

    async def _run(self, calls: Sequence[Call], *, stop_on_false: bool) -> RunOutcome:
        async with self._lock:
            start = self.clock.now_ms()
            await self._spend(self.tick_costs["round_trip"])
            values: list[list[Any]] = []
            for c in calls:
                await self._spend(self.turtle.cost_ticks(c.fn, self.tick_costs))
                try:
                    v = self.turtle.call(c.fn, c.args)
                except SimLuaError as e:
                    return RunOutcome(values, self.turtle.pose(), error=str(e), ms=self.clock.now_ms() - start)
                values.append(v)
                if stop_on_false and v and v[0] is False:
                    break
            return RunOutcome(values, self.turtle.pose(), ms=self.clock.now_ms() - start)

    def _chunk(self, src: str) -> list[Any]:
        try:
            return run_chunk(src, self.turtle.call)
        except LuaUnsupported as e:
            raise TurtleCommandFailed(f"simulator can't run this Lua: {e}", code="sim_unsupported") from None

    async def exec(self, src: str, *, timeout: float | None = None) -> list[Any]:
        async with self._lock:
            await self._spend(self.tick_costs["round_trip"])
            try:
                return self._chunk(src)
            except SimLuaError as e:
                raise TurtleCommandFailed(str(e), code="runtime") from None

    async def batch(
        self,
        steps: list[str],
        *,
        stop_on_error: bool = True,
        stop_on_false: bool = False,
        timeout: float | None = None,
    ) -> Result:
        async with self._lock:
            start = self.clock.now_ms()
            await self._spend(self.tick_costs["round_trip"])
            out: list[StepResult] = []
            ok = True
            for src in steps:
                try:
                    v = self._chunk(src)
                    out.append(StepResult(ok=True, n=len(v), values=v))
                    if stop_on_false and v and v[0] is False:
                        break
                except SimLuaError as e:
                    ok = False
                    out.append(StepResult(ok=False, error=ResultError(kind="runtime", message=str(e))))
                    if stop_on_error:
                        break
            return Result(
                id="sim",
                ok=ok,
                ms=self.clock.now_ms() - start,
                pose=self.turtle.pose(),
                completed=len(out),
                total=len(steps),
                steps=out,
            )
