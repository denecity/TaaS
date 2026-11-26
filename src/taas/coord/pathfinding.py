"""A* over the world model (ARCHITECTURE 9.5).

Costs: known air 1, unknown 2, a diggable block 1 + dig cost, impassable: `protected`, `dangerous` and `container`
blocks, blocks when digging isn't allowed, and cells other turtles hold. Cells other turtles only pass through
(`path` reservations) cost extra, so paths avoid them when there is a reasonable alternative.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal

from taas.coord.reservations import ReservationTable
from taas.core import Box, Clock, Vec3
from taas.world import CONTAINER, DANGEROUS, PROTECTED, Cell, WorldService

DigPolicy = Literal["never", "if_needed", "always"]
XYZ = tuple[int, int, int]
CostFn = Callable[[int, int, int], float | None]

DEFAULT_NODE_BUDGET = 50_000
OFF_LOOP_BUDGET = 5_000
TURN_PENALTY = 0.5
DEFAULT_DIG_COST = 2.0
RESERVED_PATH_COST = 4.0
OCCUPIED_COST = 12.0
IMPASSABLE_CATEGORIES = frozenset({PROTECTED, DANGEROUS, CONTAINER})
_STEPS: tuple[XYZ, ...] = ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0), (0, -1, 0))


@dataclass
class Path:
    cells: list[Vec3]
    """Cells to enter in order (the start is not included)."""
    cost: float
    expanded: int

    def __len__(self) -> int:
        return len(self.cells)


@dataclass
class PathQuery:
    start: Vec3
    goals: frozenset[Vec3] = field(default_factory=frozenset)
    goal_test: Callable[[Vec3], bool] | None = None
    node_budget: int = DEFAULT_NODE_BUDGET


def find_path(
    cost: CostFn,
    start: Vec3,
    goals: Iterable[Vec3] = (),
    *,
    goal_test: Callable[[Vec3], bool] | None = None,
    node_budget: int = DEFAULT_NODE_BUDGET,
) -> Path | None:
    """A* from `start` to any of `goals` (or any cell where `goal_test` holds). None if unreachable in budget."""
    goal_set = {g.t() for g in goals}
    if not goal_set and goal_test is None:
        raise ValueError("find_path needs goals or a goal_test")
    s = start.t()

    def is_goal(p: XYZ) -> bool:
        return p in goal_set or (goal_test is not None and goal_test(Vec3(*p)))

    if goal_set:
        gl = list(goal_set)

        def h(p: XYZ) -> float:
            return min(abs(p[0] - g[0]) + abs(p[1] - g[1]) + abs(p[2] - g[2]) for g in gl)

    else:

        def h(p: XYZ) -> float:
            return 0.0

    if is_goal(s):
        return Path([], 0.0, 0)
    tie = itertools.count()
    # state: (pos, last horizontal step index or -1)
    start_state = (s, -1)
    g_cost: dict[tuple[XYZ, int], float] = {start_state: 0.0}
    parent: dict[tuple[XYZ, int], tuple[XYZ, int]] = {}
    heap: list[tuple[float, float, int, tuple[XYZ, int]]] = [(h(s), h(s), next(tie), start_state)]
    expanded = 0
    closed: set[tuple[XYZ, int]] = set()
    while heap:
        _, _, _, state = heapq.heappop(heap)
        if state in closed:
            continue
        closed.add(state)
        pos, last = state
        if is_goal(pos):
            cells: list[Vec3] = []
            cur = state
            while cur != start_state:
                cells.append(Vec3(*cur[0]))
                cur = parent[cur]
            cells.reverse()
            return Path(cells, g_cost[state], expanded)
        expanded += 1
        if expanded > node_budget:
            return None
        base = g_cost[state]
        for i, (dx, dy, dz) in enumerate(_STEPS):
            n = (pos[0] + dx, pos[1] + dy, pos[2] + dz)
            c = cost(*n)
            if c is None:
                continue
            horizontal = i < 4
            step = c + (TURN_PENALTY if horizontal and last not in (-1, i) else 0.0)
            ns = (n, i if horizontal else last)
            ng = base + step
            if ng < g_cost.get(ns, float("inf")):
                g_cost[ns] = ng
                parent[ns] = state
                hn = h(n)
                heapq.heappush(heap, (ng + hn, hn, next(tie), ns))
    return None


class WorldCosts:
    """Cell costs for one turtle from the world model, the registry categories and the reservations."""

    def __init__(
        self,
        world: WorldService,
        *,
        dim: str,
        turtle_id: int,
        reservations: ReservationTable | None = None,
        dig_policy: DigPolicy = "if_needed",
        dig_cost: float = DEFAULT_DIG_COST,
        avoid_reserved: bool = False,
        soft_occupied: bool = False,
        blocked: Iterable[Vec3] = (),
        min_y: int = -64,
        max_y: int = 319,
        bounds: tuple[Vec3, Vec3] | None = None,
    ) -> None:
        self.world = world
        self.dim = dim
        self.turtle_id = turtle_id
        self.reservations = reservations
        self.dig_policy = dig_policy
        self.dig_cost = dig_cost
        self.avoid_reserved = avoid_reserved
        self.soft_occupied = soft_occupied
        """Plan through cells other turtles stand on (at a high cost): the walker then waits for them to move."""
        self.blocked = {v.t() for v in blocked}
        self.min_y = min_y
        self.max_y = max_y
        self.bounds = bounds

    def cell_cost(self, cell: Cell) -> float | None:
        """The cost of entering a cell, ignoring reservations."""
        if not cell.known:
            return 1.0 if self.dig_policy == "always" else 2.0
        if cell.block.is_air:
            return 1.0
        category = self.world.category(cell)
        name = cell.block.name or ""
        if name in {"minecraft:water"}:
            return 1.5
        if category in IMPASSABLE_CATEGORIES:
            return None
        if self.dig_policy == "never":
            return None
        return 1.0 if self.dig_policy == "always" else 1.0 + self.dig_cost

    def __call__(self, x: int, y: int, z: int) -> float | None:
        if y < self.min_y or y > self.max_y or (x, y, z) in self.blocked:
            return None
        if self.bounds is not None:
            lo, hi = self.bounds
            if not (lo.x <= x <= hi.x and lo.y <= y <= hi.y and lo.z <= z <= hi.z):
                return None
        extra = 0.0
        if self.reservations is not None:
            status = self.reservations.status_for(self.turtle_id, (self.dim, x, y, z))
            if status == "blocked":
                if not self.soft_occupied:
                    return None
                extra = OCCUPIED_COST
            elif status == "wait":
                if self.avoid_reserved:
                    return None
                extra = RESERVED_PATH_COST
        c = self.cell_cost(self.world.cell_at(Vec3(x, y, z), self.dim))
        return None if c is None else c + extra


class Pathfinder:
    """A* with the world model loaded around the search first; big searches run off the event loop."""

    def __init__(self, world: WorldService, clock: Clock) -> None:
        self.world = world
        self.clock = clock

    async def find(
        self,
        costs: WorldCosts,
        start: Vec3,
        goals: Iterable[Vec3] = (),
        *,
        goal_test: Callable[[Vec3], bool] | None = None,
        node_budget: int = DEFAULT_NODE_BUDGET,
        margin: int = 16,
    ) -> Path | None:
        goal_list = list(goals)
        pts = [start, *goal_list]
        lo = Vec3(min(p.x for p in pts) - margin, min(p.y for p in pts) - margin, min(p.z for p in pts) - margin)
        hi = Vec3(max(p.x for p in pts) + margin, max(p.y for p in pts) + margin, max(p.z for p in pts) + margin)
        await self.world.load_region(costs.dim, Box(lo, hi))
        if node_budget <= OFF_LOOP_BUDGET:
            return find_path(costs, start, goal_list, goal_test=goal_test, node_budget=node_budget)
        with self.clock.busy():
            return await asyncio.to_thread(
                find_path, costs, start, goal_list, goal_test=goal_test, node_budget=node_budget
            )
