"""PathWalker: plan, reserve ahead, move, re-plan on failure, release behind (ARCHITECTURE 9.2, 9.5)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from taas.coord.pathfinding import IMPASSABLE_CATEGORIES, DigPolicy, Pathfinder, WorldCosts
from taas.coord.reservations import Cell, ReplanRequired, ReservationTable
from taas.core import Clock, Heading, Vec3
from taas.protocol import Pose
from taas.world import WorldService

log = logging.getLogger("taas.coord.walker")

DEFAULT_LOOKAHEAD = 6
OCCUPY_TTL_S = 3600.0
PATH_TTL_S = 60.0
OBSTACLE_RETRIES = 3
OBSTACLE_WAIT_S = 1.0


class ActionLike(Protocol):
    @property
    def ok(self) -> bool: ...

    @property
    def reason(self) -> str | None: ...


class Mover(Protocol):
    """What the walker needs from a driver (`drivers.Driver` satisfies it)."""

    turtle_id: int
    dim: str

    @property
    def pose(self) -> Pose | None: ...

    async def forward(self) -> Any: ...

    async def back(self) -> Any: ...

    async def up(self) -> Any: ...

    async def down(self) -> Any: ...

    async def face(self, heading: Heading | int) -> Any: ...

    async def dig(self) -> Any: ...

    async def dig_up(self) -> Any: ...

    async def dig_down(self) -> Any: ...

    async def inspect(self) -> Any: ...

    async def inspect_up(self) -> Any: ...

    async def inspect_down(self) -> Any: ...


@dataclass
class WalkResult:
    ok: bool
    reason: str | None = None
    moves: int = 0
    digs: int = 0
    replans: int = 0
    waited_s: float = 0.0
    path_lengths: list[int] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok


StepOutcome = Literal["moved", "blocked", "turtle", "replan", "timeout", "fatal"]


def _pos(p: Pose) -> Vec3:
    return Vec3(p.x, p.y, p.z)


REPLAN_BACKOFF_S = 0.25
REPLAN_BACKOFF_MAX_S = 2.0


class PathWalker:
    def __init__(
        self,
        mover: Mover,
        world: WorldService,
        reservations: ReservationTable,
        clock: Clock,
        *,
        swarm_id: str | None = None,
        lookahead: int = DEFAULT_LOOKAHEAD,
        wait_timeout_s: float = 10.0,
        max_replans: int = 30,
        min_y: int = -64,
        max_y: int = 319,
    ) -> None:
        self.mover = mover
        self.world = world
        self.reservations = reservations
        self.clock = clock
        self.swarm_id = swarm_id
        self.lookahead = lookahead
        self.wait_timeout_s = wait_timeout_s
        self.max_replans = max_replans
        self.min_y = min_y
        self.max_y = max_y
        self.pathfinder = Pathfinder(world, clock)
        self._fatal: str | None = None

    @property
    def tid(self) -> int:
        return self.mover.turtle_id

    def _cell(self, v: Vec3) -> Cell:
        return (self.mover.dim, v.x, v.y, v.z)

    def occupy_here(self) -> None:
        """Reserves the turtle's own cell (others treat it as an obstacle)."""
        p = self.mover.pose
        if p is not None:
            self.reservations.release(self.tid, kinds={"occupy"})
            self.reservations.try_reserve(self.tid, self.swarm_id, [self._cell(_pos(p))], "occupy", OCCUPY_TTL_S)

    async def walk_to(
        self,
        goals: Vec3 | Iterable[Vec3] = (),
        *,
        goal_test: Callable[[Vec3], bool] | None = None,
        dig_policy: DigPolicy = "if_needed",
        bounds: tuple[Vec3, Vec3] | None = None,
        node_budget: int = 50_000,
    ) -> WalkResult:
        goal_list = [goals] if isinstance(goals, Vec3) else list(goals)
        goal_set = set(goal_list)
        result = WalkResult(ok=False)
        avoid = False
        blocked: set[Vec3] = set()
        self._fatal = None
        self.occupy_here()
        while True:
            pose = self.mover.pose
            if pose is None:
                result.reason = "pose unknown"
                return result
            here = _pos(pose)
            if here in goal_set or (goal_test is not None and goal_test(here)):
                self.reservations.release(self.tid, kinds={"path"})
                result.ok = True
                return result
            costs = WorldCosts(
                self.world,
                dim=self.mover.dim,
                turtle_id=self.tid,
                reservations=self.reservations,
                dig_policy=dig_policy,
                avoid_reserved=avoid,
                blocked=blocked,
                min_y=self.min_y,
                max_y=self.max_y,
                bounds=bounds,
            )
            path = await self.pathfinder.find(costs, here, goal_list, goal_test=goal_test, node_budget=node_budget)
            if path is None:
                # others may be in the way only for now: plan through them and wait for them at the conflict
                costs.avoid_reserved = False
                costs.soft_occupied = True
                path = await self.pathfinder.find(costs, here, goal_list, goal_test=goal_test, node_budget=node_budget)
            if path is None:
                self.reservations.release(self.tid, kinds={"path"})
                result.reason = "no path"
                return result
            result.path_lengths.append(len(path))
            self.reservations.clear_replan(self.tid)
            outcome = await self._follow(path.cells, dig_policy, blocked, result)
            if outcome == "moved":
                avoid = False
                continue
            if outcome == "fatal":
                self.reservations.release(self.tid, kinds={"path"})
                result.reason = self._fatal
                return result
            result.replans += 1
            if result.replans > self.max_replans:
                self.reservations.release(self.tid, kinds={"path"})
                result.reason = f"gave up after {result.replans} re-plans"
                return result
            self.reservations.release(self.tid, kinds={"path"})
            avoid = outcome in {"replan", "timeout", "turtle"}
            if avoid:
                # back off a little longer each time, so the turtle we yielded to gets through (no livelock)
                await self.clock.sleep(min(REPLAN_BACKOFF_MAX_S, REPLAN_BACKOFF_S * result.replans))

    async def _follow(
        self, cells: list[Vec3], dig_policy: DigPolicy, blocked: set[Vec3], result: WalkResult
    ) -> StepOutcome:
        for i, nxt in enumerate(cells):
            if self.reservations.replan_requested(self.tid):
                self.reservations.clear_replan(self.tid)
                return "replan"
            ahead = [self._cell(c) for c in cells[i : i + self.lookahead]]
            start = self.clock.now_ms()
            try:
                got = await self.reservations.acquire(
                    self.tid, self.swarm_id, ahead[:1], "path", ttl_s=PATH_TTL_S, wait_timeout_s=self.wait_timeout_s
                )
            except ReplanRequired:
                return "replan"
            finally:
                result.waited_s += (self.clock.now_ms() - start) / 1000
            if not got:
                return "timeout"
            # the rest of the look-ahead is best effort: cells others hold are reserved when we reach them
            for c in ahead[1:]:
                if self.reservations.try_reserve(self.tid, self.swarm_id, [c], "path", PATH_TTL_S):
                    break
            outcome = await self._step(nxt, dig_policy, blocked, result)
            if outcome != "moved":
                return outcome
        return "moved"

    async def _step(self, nxt: Vec3, dig_policy: DigPolicy, blocked: set[Vec3], result: WalkResult) -> StepOutcome:
        pose = self.mover.pose
        assert pose is not None
        here = _pos(pose)
        d = nxt - here
        m = self.mover
        if d.y != 0:
            move, dig = (m.up, m.dig_up) if d.y > 0 else (m.down, m.dig_down)
        else:
            heading = Heading.from_delta(d)
            cell = self.world.cell_at(nxt, m.dim)
            if heading == Heading(pose.heading).opposite() and cell.known and cell.block.is_air:
                move, dig = m.back, None
            else:
                await m.face(heading)
                move, dig = m.forward, m.dig
        known = self.world.cell_at(nxt, m.dim)
        solid = known.known and not known.block.is_air and known.block.name != "minecraft:water"
        if dig is not None and dig_policy != "never" and solid:
            if self._impassable(nxt):
                blocked.add(nxt)
                return "blocked"
            r = await dig()
            if r.ok:
                result.digs += 1
            elif r.reason not in (None, "Nothing to dig here"):
                blocked.add(nxt)
                return "blocked"
        for attempt in range(OBSTACLE_RETRIES + 1):
            r = await move()
            if r.ok:
                result.moves += 1
                self.reservations.release(self.tid, [self._cell(here)])
                self.reservations.try_reserve(self.tid, self.swarm_id, [self._cell(nxt)], "occupy", OCCUPY_TTL_S)
                return "moved"
            if r.reason == "Out of fuel":
                self._fatal = "Out of fuel"
                return "fatal"
            if r.reason in {"Too high to move", "Too low to move"}:
                blocked.add(nxt)
                return "blocked"
            holder = self.reservations.holder(self._cell(nxt))
            if holder is not None and holder.turtle_id != self.tid:
                return "turtle"
            if dig is not None and dig_policy != "never":
                await self._inspect(d)  # never dig what we must not (a chest, another mod's machine)
                if self._impassable(nxt):
                    blocked.add(nxt)
                    return "blocked"
                dr = await dig()
                if dr.ok:
                    result.digs += 1
                    continue
                if dr.reason not in (None, "Nothing to dig here"):
                    blocked.add(nxt)
                    return "blocked"
            else:
                await self._inspect(d)
                cell = self.world.cell_at(nxt, m.dim)
                if cell.known and not cell.block.is_air:
                    return "blocked"
            if attempt < OBSTACLE_RETRIES:
                await self.clock.sleep(OBSTACLE_WAIT_S)  # a mob or a player: give it a moment
        blocked.add(nxt)
        return "blocked"

    def _impassable(self, v: Vec3) -> bool:
        cell = self.world.cell_at(v, self.mover.dim)
        return cell.known and self.world.category(cell) in IMPASSABLE_CATEGORIES

    async def step(self, nxt: Vec3, dig_policy: DigPolicy = "if_needed") -> WalkResult:
        """One move to an adjacent cell: reserve it, dig if allowed and needed, move. No path planning."""
        result = WalkResult(ok=False)
        self.occupy_here()
        if self._impassable(nxt):
            result.reason = "blocked"
            return result
        start = self.clock.now_ms()
        try:
            got = await self.reservations.acquire(
                self.tid, self.swarm_id, [self._cell(nxt)], "path", ttl_s=PATH_TTL_S, wait_timeout_s=self.wait_timeout_s
            )
        except ReplanRequired:
            got = False
        result.waited_s = (self.clock.now_ms() - start) / 1000
        if not got:
            result.reason = "reserved"
            return result
        outcome = await self._step(nxt, dig_policy, set(), result)
        if outcome != "moved":
            self.reservations.release(self.tid, [self._cell(nxt)], kinds={"path"})
            result.reason = self._fatal if outcome == "fatal" else outcome
            return result
        result.ok = True
        return result

    async def _inspect(self, d: Vec3) -> None:
        if d.y > 0:
            await self.mover.inspect_up()
        elif d.y < 0:
            await self.mover.inspect_down()
        else:
            await self.mover.inspect()
