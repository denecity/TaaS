"""A small state machine helper for skills, with checkpointing (ARCHITECTURE 8.2)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from taas.skills.context import SkillContext

Handler = Callable[[dict[str, Any]], Awaitable[str | None]]


class StateMachine:
    """`states` maps a state name to a handler that gets the shared `data` dict and returns the next state (None
    ends the machine). The state and data are checkpointed after every transition, so a resumed task continues in
    the state it was in."""

    def __init__(self, states: dict[str, Handler], initial: str, *, terminal: Iterable[str] = ()) -> None:
        if initial not in states:
            raise ValueError(f"unknown initial state {initial!r}")
        self.states = states
        self.initial = initial
        self.terminal = frozenset(terminal)
        self.history: list[str] = []

    async def run(
        self, ctx: SkillContext, data: dict[str, Any] | None = None, *, max_steps: int = 10_000
    ) -> dict[str, Any]:
        restored = ctx.restored or {}
        state: str | None = restored.get("sm_state", self.initial)
        shared: dict[str, Any] = dict(restored.get("sm_data", data or {}))
        for _ in range(max_steps):
            if state is None or state in self.terminal:
                break
            handler = self.states.get(state)
            if handler is None:
                raise ValueError(f"unknown state {state!r}")
            self.history.append(state)
            state = await handler(shared)
            await ctx.checkpoint({"sm_state": state, "sm_data": shared})
        else:
            raise RuntimeError(f"state machine did not finish in {max_steps} steps")
        return shared
