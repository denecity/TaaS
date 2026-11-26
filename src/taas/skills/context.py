"""SkillContext: everything a running skill may use (ARCHITECTURE 8.2)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, NoReturn

from taas.coord import DigPolicy, PathWalker, ReservationKind, ReservationTable, WalkResult
from taas.core import Clock, NeedsHelp, Vec3
from taas.drivers import Driver
from taas.fleet import FleetService, TurtleRecord
from taas.protocol import Pose
from taas.skills.framework import MaintenanceNeeded, SkillRegistry, TaskSpec
from taas.swarms import Swarm, SwarmPolicies, SwarmService
from taas.world import ObservedRegistry, ProfileService, WorldService

ProgressFn = Callable[[float, str | None], Awaitable[None]]
CheckpointFn = Callable[[dict[str, Any]], Awaitable[None]]
SpawnFn = Callable[[TaskSpec], Awaitable[str]]


async def _no_progress(_f: float, _n: str | None) -> None:
    return None


async def _no_checkpoint(_s: dict[str, Any]) -> None:
    return None


async def _no_spawn(spec: TaskSpec) -> str:
    raise NeedsHelp(f"this skill run can't spawn tasks ({spec.title})")


class PathHelper:
    """`ctx.path`: reserve, plan, walk and re-plan."""

    def __init__(self, walker: PathWalker, default_policy: DigPolicy) -> None:
        self.walker = walker
        self.default_policy: DigPolicy = default_policy

    def policy(self, dig: DigPolicy | None) -> DigPolicy:
        return dig if dig is not None else self.default_policy

    async def go_to(
        self,
        target: Vec3 | Iterable[Vec3],
        *,
        dig: DigPolicy | None = None,
        bounds: tuple[Vec3, Vec3] | None = None,
        goal_test: Callable[[Vec3], bool] | None = None,
        check: bool = True,
    ) -> WalkResult:
        """Walks to `target` (or any of several targets). With `check`, raises `NeedsHelp` when it can't."""
        r = await self.walker.walk_to(target, goal_test=goal_test, dig_policy=self.policy(dig), bounds=bounds)
        if not r.ok and check:
            if r.reason == "Out of fuel":
                raise MaintenanceNeeded("out of fuel on the way")
            raise NeedsHelp(f"can't reach {target}: {r.reason}", details={"reason": r.reason})
        return r

    async def step_to(self, nxt: Vec3, *, dig: DigPolicy | None = None) -> bool:
        """Moves to an adjacent cell (no planning). False if it couldn't."""
        r = await self.walker.step(nxt, self.policy(dig))
        if r.reason == "Out of fuel":
            raise MaintenanceNeeded("out of fuel")
        return r.ok


class SkillContext:
    def __init__(
        self,
        *,
        turtle: Driver,
        clock: Clock,
        world: WorldService,
        registry: ObservedRegistry,
        reservations: ReservationTable,
        fleet: FleetService,
        swarms: SwarmService,
        skills: SkillRegistry,
        profile: ProfileService,
        swarm: Swarm | None = None,
        task_id: str | None = None,
        graph_id: str | None = None,
        restored: dict[str, Any] | None = None,
        progress: ProgressFn = _no_progress,
        checkpoint: CheckpointFn = _no_checkpoint,
        spawn: SpawnFn = _no_spawn,
        services: Any = None,
    ) -> None:
        self.turtle = turtle
        self.clock = clock
        self.world = world
        self.registry = registry
        self.reservations = reservations
        self.fleet = fleet
        self.swarms = swarms
        self.skills = skills
        self.profile = profile
        self.swarm = swarm
        self.task_id = task_id
        self.graph_id = graph_id
        self.restored = restored
        self.services = services
        """Higher-level services (processes, content) for skills from later phases and plugins; may be None."""
        self._progress = progress
        self._checkpoint = checkpoint
        self._spawn = spawn
        self.policies = swarm.policies if swarm is not None else SwarmPolicies()
        self.walker = PathWalker(turtle, world, reservations, clock, swarm_id=swarm.id if swarm else None)
        self.path = PathHelper(self.walker, self.policies.dig_policy)
        self.log = logging.LoggerAdapter(
            logging.getLogger("taas.skills"), {"task_id": task_id, "turtle_id": turtle.turtle_id}
        )

    # -- state

    @property
    def turtle_id(self) -> int:
        return self.turtle.turtle_id

    @property
    def record(self) -> TurtleRecord:
        return self.fleet.get(self.turtle_id)

    @property
    def pose(self) -> Pose:
        p = self.turtle.pose
        if p is None:
            self.need_help("pose unknown: set the pose or calibrate first")
        return p

    @property
    def pos(self) -> Vec3:
        p = self.pose
        return Vec3(p.x, p.y, p.z)

    def free_slots(self) -> int:
        return self.record.free_slots

    def fuel(self) -> int | None:
        f = self.record.fuel
        return f if isinstance(f, int) else None

    def category(self, name: str | None, kind: str = "block") -> str | None:
        return self.registry.category(name, "item" if kind == "item" else "block")

    # -- reporting

    async def progress(self, fraction: float, note: str | None = None) -> None:
        self.fleet.note_progress(self.turtle_id)
        await self._progress(max(0.0, min(1.0, fraction)), note)

    async def checkpoint(self, state: dict[str, Any]) -> None:
        self.restored = state
        await self._checkpoint(state)

    async def spawn(self, spec: TaskSpec) -> str:
        return await self._spawn(spec)

    def need_help(self, reason: str, **details: Any) -> NoReturn:
        raise NeedsHelp(reason, details=details)

    def yield_for_maintenance(self, reason: str) -> NoReturn:
        raise MaintenanceNeeded(reason)

    # -- reservations

    async def reserve(
        self, cells: Iterable[Vec3], *, kind: ReservationKind = "work_area", ttl_s: float = 300, wait_s: float = 10
    ) -> bool:
        dim = self.turtle.dim
        return await self.reservations.acquire(
            self.turtle_id,
            self.swarm.id if self.swarm else None,
            [(dim, v.x, v.y, v.z) for v in cells],
            kind,
            ttl_s=ttl_s,
            wait_timeout_s=wait_s,
        )

    def release(self, cells: Iterable[Vec3] | None = None) -> None:
        dim = self.turtle.dim
        self.reservations.release(
            self.turtle_id, None if cells is None else [(dim, v.x, v.y, v.z) for v in cells], kinds={"work_area", "dig"}
        )

    # -- composition

    async def run(self, skill_name: str, params: dict[str, Any] | None = None) -> Any:
        """Runs another skill inside this one (same turtle, same task; its checkpoints are not kept)."""
        s = self.skills.get(skill_name)
        sub = SkillContext(
            turtle=self.turtle,
            clock=self.clock,
            world=self.world,
            registry=self.registry,
            reservations=self.reservations,
            fleet=self.fleet,
            swarms=self.swarms,
            skills=self.skills,
            profile=self.profile,
            swarm=self.swarm,
            task_id=self.task_id,
            graph_id=self.graph_id,
            progress=_no_progress,
            spawn=self._spawn,
            services=self.services,
        )
        return await s.fn(sub, s.validate(params or {}))
