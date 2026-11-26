"""The reservation table and deadlock breaking (ARCHITECTURE 9.2, 9.3).

Cells are `(dim, x, y, z)` tuples. A turtle may re-reserve its own cells freely. Waiting requests form a wait-for
graph; a cycle is broken by asking its lowest-priority turtle (ties: highest id) to give up its path reservations
and re-plan.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from taas.core import Clock, TaasError

ReservationKind = Literal["occupy", "path", "dig", "work_area"]
Cell = tuple[str, int, int, int]

DEFAULT_TTL_S = 30.0
DEFAULT_WAIT_TIMEOUT_S = 10.0
BLOCKING_KINDS: frozenset[str] = frozenset({"occupy", "dig", "work_area"})


class ReplanRequired(TaasError):
    """The turtle must drop its path reservations and plan again (it lost a conflict or broke a deadlock)."""

    default_code = "replan_required"


@dataclass
class Reservation:
    cell: Cell
    turtle_id: int
    swarm_id: str | None
    kind: ReservationKind
    until_ms: int


@dataclass
class Conflict:
    cell: Cell
    holder: Reservation


class DeadlockDetector:
    """Finds cycles in a wait-for graph (`waiter → holder`)."""

    @staticmethod
    def cycles(waits: dict[int, int]) -> list[list[int]]:
        found: list[list[int]] = []
        seen: set[int] = set()
        for start in sorted(waits):
            if start in seen:
                continue
            path: list[int] = []
            index: dict[int, int] = {}
            node: int | None = start
            while node is not None and node not in seen and node not in index:
                index[node] = len(path)
                path.append(node)
                node = waits.get(node)
            if node is not None and node in index:
                found.append(path[index[node] :])
            seen.update(path)
        return found

    @staticmethod
    def victim(cycle: Iterable[int], priority: Callable[[int], int]) -> int:
        """The lowest priority; ties go to the highest id."""
        return min(cycle, key=lambda t: (priority(t), -t))


class ReservationTable:
    def __init__(
        self,
        clock: Clock,
        *,
        swarm_priority: Callable[[str | None], int] = lambda _swarm: 0,
    ) -> None:
        self.clock = clock
        self.swarm_priority = swarm_priority
        self._cells: dict[Cell, Reservation] = {}
        self._by_turtle: dict[int, set[Cell]] = {}
        self._swarm_of: dict[int, str | None] = {}
        self.waits: dict[int, int] = {}
        self._replan: set[int] = set()
        self._changed = asyncio.Event()
        self.deadlocks_broken = 0
        self.on_replan: list[Callable[[int], None]] = []

    # -- queries

    def priority(self, turtle_id: int) -> int:
        return self.swarm_priority(self._swarm_of.get(turtle_id))

    def holder(self, cell: Cell) -> Reservation | None:
        r = self._cells.get(cell)
        if r is not None and r.until_ms <= self.clock.now_ms():
            self._drop(cell)
            return None
        return r

    def status_for(self, turtle_id: int, cell: Cell) -> Literal["free", "wait", "blocked"]:
        """How another turtle's reservation affects `turtle_id` at `cell` (pathing)."""
        r = self.holder(cell)
        if r is None or r.turtle_id == turtle_id:
            return "free"
        return "blocked" if r.kind in BLOCKING_KINDS else "wait"

    def cells_of(self, turtle_id: int, kind: ReservationKind | None = None) -> list[Cell]:
        return sorted(c for c in self._by_turtle.get(turtle_id, set()) if kind is None or self._cells[c].kind == kind)

    def all(self) -> list[Reservation]:
        now = self.clock.now_ms()
        return [r for r in self._cells.values() if r.until_ms > now]

    def replan_requested(self, turtle_id: int) -> bool:
        return turtle_id in self._replan

    # -- changes

    def _drop(self, cell: Cell) -> None:
        r = self._cells.pop(cell, None)
        if r is not None:
            cells = self._by_turtle.get(r.turtle_id)
            if cells is not None:
                cells.discard(cell)

    def _notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    def try_reserve(
        self,
        turtle_id: int,
        swarm_id: str | None,
        cells: Iterable[Cell],
        kind: ReservationKind,
        ttl_s: float = DEFAULT_TTL_S,
    ) -> list[Conflict]:
        """All or nothing: reserves every cell, or none and returns the conflicts."""
        self._swarm_of[turtle_id] = swarm_id
        wanted = list(dict.fromkeys(cells))
        conflicts = [Conflict(c, h) for c in wanted if (h := self.holder(c)) is not None and h.turtle_id != turtle_id]
        if conflicts:
            return conflicts
        until = self.clock.now_ms() + int(ttl_s * 1000)
        mine = self._by_turtle.setdefault(turtle_id, set())
        for c in wanted:
            self._cells[c] = Reservation(c, turtle_id, swarm_id, kind, until)
            mine.add(c)
        return []

    def release(
        self, turtle_id: int, cells: Iterable[Cell] | None = None, *, kinds: Iterable[str] | None = None
    ) -> None:
        mine = self._by_turtle.get(turtle_id, set())
        targets = set(mine) if cells is None else set(cells) & mine
        kinds_set = set(kinds) if kinds is not None else None
        for c in targets:
            r = self._cells.get(c)
            if r is not None and (kinds_set is None or r.kind in kinds_set):
                self._drop(c)
        self._notify()

    def release_all(self, turtle_id: int) -> None:
        self.release(turtle_id)
        self.waits.pop(turtle_id, None)
        self._replan.discard(turtle_id)

    def request_replan(self, turtle_id: int) -> None:
        """Takes away the turtle's path reservations and tells it to plan again."""
        self.release(turtle_id, kinds={"path"})
        self._replan.add(turtle_id)
        for cb in list(self.on_replan):
            cb(turtle_id)
        self._notify()

    def clear_replan(self, turtle_id: int) -> None:
        self._replan.discard(turtle_id)

    # -- waiting

    async def acquire(
        self,
        turtle_id: int,
        swarm_id: str | None,
        cells: Iterable[Cell],
        kind: ReservationKind,
        *,
        ttl_s: float = DEFAULT_TTL_S,
        wait_timeout_s: float = DEFAULT_WAIT_TIMEOUT_S,
    ) -> bool:
        """Reserves the cells, waiting while others hold them.

        A lower-priority holder that only has a `path` reservation is asked to re-plan at once. Returns False after
        `wait_timeout_s`; raises `ReplanRequired` if this turtle is asked to re-plan while it waits.
        """
        wanted = list(cells)
        deadline = self.clock.now_ms() + int(wait_timeout_s * 1000)
        try:
            while True:
                if turtle_id in self._replan:
                    self._replan.discard(turtle_id)
                    raise ReplanRequired(f"turtle {turtle_id} must re-plan")
                conflicts = self.try_reserve(turtle_id, swarm_id, wanted, kind, ttl_s)
                if not conflicts:
                    return True
                mine = self.swarm_priority(swarm_id)
                pushed = False
                for c in conflicts:
                    h = c.holder
                    if h.kind == "path" and self.swarm_priority(h.swarm_id) < mine:
                        self.request_replan(h.turtle_id)
                        pushed = True
                if pushed:
                    continue
                self.waits[turtle_id] = conflicts[0].holder.turtle_id
                self._break_deadlocks()
                if turtle_id in self._replan:
                    continue
                remaining = deadline - self.clock.now_ms()
                if remaining <= 0:
                    return False
                changed = self._changed
                nearest = min(c.holder.until_ms for c in conflicts) - self.clock.now_ms()
                with contextlib.suppress(TimeoutError):
                    await self.clock.wait_for(changed.wait(), max(0.001, min(remaining, nearest)) / 1000)
        finally:
            self.waits.pop(turtle_id, None)

    def _break_deadlocks(self) -> None:
        for cycle in DeadlockDetector.cycles(self.waits):
            victim = DeadlockDetector.victim(cycle, self.priority)
            self.deadlocks_broken += 1
            self.waits.pop(victim, None)
            self.request_replan(victim)
