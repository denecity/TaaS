"""Simulated machine block entities: inventories whose slots depend on the face a turtle uses (P9).

Faces are absolute (`up`, `down`, `north`, ...), like vanilla's `WorldlyContainer`: a furnace takes input from the
top, fuel from the sides and below, and gives its output from below. Time-based machines advance lazily from the
simulation clock whenever they are touched.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from taas.sim import blocks
from taas.sim.world import Slots, Stack

TICK_MS = 50
SIDES = frozenset({"north", "east", "south", "west"})

Smelt = Callable[[str], "tuple[str, int, int] | None"]
"""Input item → (output item, count, cook ticks), or None if it doesn't smelt."""


def furnace_fuel_ticks(item: str) -> int:
    """Vanilla burn times: the turtle fuel value is a tenth of the items a fuel smelts (coal 80 → 8 items)."""
    return blocks.fuel_value(item) * 20


@dataclass
class SimFurnace:
    """A furnace-like machine: slot 1 input, slot 2 fuel, slot 3 output."""

    smelt: Smelt
    fuel_ticks: Callable[[str], int] = furnace_fuel_ticks
    inv: Slots = field(default_factory=lambda: [None, None, None])
    burn_left: int = 0
    progress: int = 0
    last_ms: int | None = None

    def _can_cook(self) -> tuple[str, int, int] | None:
        src = self.inv[0]
        if src is None:
            return None
        r = self.smelt(src.name)
        if r is None:
            return None
        out = self.inv[2]
        if out is not None and (out.name != r[0] or out.count + r[1] > blocks.stack_limit(r[0])):
            return None
        return r

    def advance(self, now_ms: int) -> None:
        if self.last_ms is None:
            self.last_ms = now_ms
            return
        ticks = max(0, (now_ms - self.last_ms) // TICK_MS)
        self.last_ms += ticks * TICK_MS
        while ticks > 0:
            r = self._can_cook()
            if r is None:
                self.burn_left = max(0, self.burn_left - ticks)
                self.progress = 0
                return
            if self.burn_left == 0:
                fuel = self.inv[1]
                burn = self.fuel_ticks(fuel.name) if fuel is not None else 0
                if fuel is None or burn <= 0:
                    self.progress = 0
                    return
                fuel.count -= 1
                if fuel.count == 0:
                    self.inv[1] = None
                self.burn_left = burn
            step = min(ticks, self.burn_left, r[2] - self.progress)
            ticks -= step
            self.burn_left -= step
            self.progress += step
            if self.progress >= r[2]:
                self.progress = 0
                src = self.inv[0]
                assert src is not None
                src.count -= 1
                if src.count == 0:
                    self.inv[0] = None
                out = self.inv[2]
                self.inv[2] = Stack(r[0], r[1] + (out.count if out is not None else 0))

    def slots(self, now_ms: int) -> Slots:
        self.advance(now_ms)
        return self.inv

    def _slot_in(self, face: str, item: str) -> int | None:
        if face == "up":
            return 0 if self.smelt(item) is not None else None
        if face in SIDES or face == "down":
            return 1 if self.fuel_ticks(item) > 0 else None
        return None

    def insert(self, face: str, stack: Stack, now_ms: int) -> int:
        self.advance(now_ms)
        i = self._slot_in(face, stack.name)
        if i is None:
            return 0
        cur = self.inv[i]
        limit = blocks.stack_limit(stack.name)
        if cur is None:
            n = min(stack.count, limit)
            self.inv[i] = Stack(stack.name, n)
            return n
        if cur.name != stack.name:
            return 0
        n = min(stack.count, limit - cur.count)
        cur.count += n
        return n

    def extract(self, face: str, limit: int, now_ms: int) -> Stack | None:
        self.advance(now_ms)
        i = 2 if face == "down" else 0 if face == "up" else 1
        cur = self.inv[i]
        if cur is None:
            return None
        n = min(limit, cur.count)
        cur.count -= n
        if cur.count == 0:
            self.inv[i] = None
        return Stack(cur.name, n)
