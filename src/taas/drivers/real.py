"""RealDriver: TurtleAPI calls become `exec` and `batch` requests through the gateway (ARCHITECTURE 5.3)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from taas.core import OVERWORLD, Clock, TurtleCommandFailed, new_id
from taas.drivers.api import Call, DriverHooks, RunOutcome
from taas.drivers.base import Driver
from taas.gateway import GatewayService
from taas.protocol import Batch, Exec, Pose, Result

MOTION_QUEUE = "motion"
DEFAULT_OP_TIMEOUT_S = 30.0


def _failed(turtle_id: int, result: Result) -> TurtleCommandFailed:
    err = result.error
    kind = err.kind if err else "unknown"
    return TurtleCommandFailed(
        f"request {result.id} on turtle {turtle_id} failed ({kind}): {err.message if err else ''}",
        code=kind,
        details={
            "turtle_id": turtle_id,
            "request_id": result.id,
            "kind": kind,
            "traceback": err.traceback if err else None,
        },
    )


class RealDriver(Driver):
    """Drives a real turtle. Every turtle call runs on the firmware's `motion` queue, so calls from one driver
    never overlap on the turtle even if a skill fires them concurrently; peripheral calls run unqueued."""

    def __init__(
        self,
        turtle_id: int,
        gateway: GatewayService,
        *,
        clock: Clock,
        hooks: DriverHooks | None = None,
        dim: str = OVERWORLD,
        peripheral_types: Callable[[], Mapping[str, Any]] = dict,
        op_timeout: float = DEFAULT_OP_TIMEOUT_S,
    ) -> None:
        super().__init__(turtle_id, clock=clock, hooks=hooks, dim=dim, peripheral_types=peripheral_types)
        self.gateway = gateway
        self.op_timeout = op_timeout

    def current_pose(self) -> Pose | None:
        return self.gateway.pose(self.turtle_id)

    @staticmethod
    def _queue_for(calls: Sequence[Call]) -> str | None:
        return MOTION_QUEUE if any(c.fn.startswith("turtle.") for c in calls) else None

    async def _run(self, calls: Sequence[Call], *, stop_on_false: bool) -> RunOutcome:
        queue = self._queue_for(calls)
        if len(calls) == 1:
            msg = Exec(id=new_id("req"), src=calls[0].lua(), queue=queue, timeout=self.op_timeout)
            result = await self.gateway.request(self.turtle_id, msg)
            if not result.ok:
                if result.error is not None and result.error.kind == "runtime":
                    return RunOutcome(values=[], pose=result.pose, error=result.error.message, ms=result.ms)
                raise _failed(self.turtle_id, result)
            return RunOutcome(values=[result.values], pose=result.pose, ms=result.ms)
        batch = Batch(
            id=new_id("req"),
            steps=[c.lua() for c in calls],
            stop_on_error=True,
            stop_on_false=stop_on_false,
            queue=queue,
            timeout=self.op_timeout * len(calls),
        )
        result = await self.gateway.request(self.turtle_id, batch)
        if not result.ok:
            raise _failed(self.turtle_id, result)
        values: list[list[Any]] = []
        for step in result.steps or []:
            if not step.ok:
                return RunOutcome(
                    values=values, pose=result.pose, error=step.error.message if step.error else "error", ms=result.ms
                )
            values.append(step.values)
        return RunOutcome(values=values, pose=result.pose, ms=result.ms)

    async def exec(self, src: str, *, timeout: float | None = None) -> list[Any]:
        result = await self.gateway.request(
            self.turtle_id, Exec(id=new_id("req"), src=src, timeout=timeout or self.op_timeout)
        )
        if not result.ok:
            raise _failed(self.turtle_id, result)
        return result.values

    async def batch(
        self,
        steps: list[str],
        *,
        stop_on_error: bool = True,
        stop_on_false: bool = False,
        timeout: float | None = None,
    ) -> Result:
        msg = Batch(
            id=new_id("req"),
            steps=steps,
            stop_on_error=stop_on_error,
            stop_on_false=stop_on_false,
            timeout=timeout or self.op_timeout * max(1, len(steps)),
        )
        return await self.gateway.request(self.turtle_id, msg)
