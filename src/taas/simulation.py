"""Simulation at the web edge (ARCHITECTURE 15.2): dry runs of a goal on a copy of the world model, and live
simulated swarms.

**Dry runs** copy everything a goal touches (the known world around its tasks and turtles, the swarm with its
containers, their known contents and its machines, the turtles with their fuel and inventories) into a separate set
of services with their own database, on a `VirtualClock`, in a worker thread with its own event loop. The goal's
graph runs there as a `custom` goal until it finishes or the virtual time budget runs out. The report (virtual time,
task outcomes, fuel and moves per turtle, changed cells) is stored in `sim_runs` and published as `sim.run`.

**Live simulated swarms** put simulated turtles into the running server: a generated world, a storage chest and
turtles driven by `SimDriver` on the real clock. The UI and the end-to-end tests use them like real turtles.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field

from taas.content import ContentService
from taas.core import (
    BlockPos,
    Box,
    Bus,
    Clock,
    Config,
    Conflict,
    Heading,
    NotFound,
    TaasModel,
    ValidationFailed,
    Vec3,
    VirtualClock,
)
from taas.core import new_id as make_id
from taas.db import Repositories
from taas.drivers import Driver, SimDriver, install_content
from taas.fleet import FleetService, TurtleRecord
from taas.processes import Machine, MachineService, StockService
from taas.sim import GENERATORS, FromSections, Scenario, SimWorld, Stack
from taas.skills import TaskSpec
from taas.swarms import ContainerRef, Swarm, SwarmService
from taas.tasks import TaskService
from taas.world import Section, SectionKey, WorldService, index_pos

log = logging.getLogger("taas.simulation")

RunStatus = Literal["running", "done", "failed", "timeout", "error"]
LIVE_DIM_PREFIX = "taas:sim_"
LIVE_ID_BASE = 10_000
"""Live simulated turtles get ids from here up (real computers use small ids)."""
MAX_MARGIN = 64
MAX_REGION_CELLS = 4_000_000


class SimRunRequest(TaasModel):
    goal_id: str
    timeout_s: float = Field(default=6 * 3600, gt=0, le=7 * 24 * 3600)
    """Budget in virtual seconds."""
    margin: int = Field(default=24, ge=0, le=MAX_MARGIN)
    """Cells copied around the goal's tasks, turtles and containers."""
    fallback: str | None = None
    """Generator for cells the world model doesn't know (default: `sim.default_world`)."""


class SimTaskResult(TaasModel):
    task_id: str
    title: str
    skill: str
    status: str
    error: str | None = None


class SimTurtleResult(TaasModel):
    turtle_id: int
    moves: int
    fuel_used: int | None


class SimRun(TaasModel):
    id: str
    goal_id: str
    swarm_id: str
    status: RunStatus = "running"
    created_at: int = 0
    finished_at: int | None = None
    timeout_s: float = 0
    virtual_s: float = 0
    tasks: list[SimTaskResult] = Field(default_factory=list)
    turtles: list[SimTurtleResult] = Field(default_factory=list)
    changed_cells: int = 0
    region: Box | None = None
    error: str | None = None


class SimRunUpdated(TaasModel):
    run: SimRun


class LiveSimRequest(TaasModel):
    name: str = "sim"
    turtles: int = Field(default=2, ge=1, le=16)
    world: str = "flat"
    seed: int = 1
    x: int = 0
    y: int = 64
    z: int = 0
    fuel: int = Field(default=20_000, ge=0)


class LiveSim(TaasModel):
    swarm_id: str
    name: str
    world: str
    turtle_ids: list[int]
    storage_id: str


class LiveSimUpdated(TaasModel):
    swarm_id: str
    live: LiveSim | None = None
    stopped: bool = False


SIM_TOPICS: dict[str, type[TaasModel]] = {"sim.run": SimRunUpdated, "sim.live": LiveSimUpdated}


class SimServices(Protocol):
    """The parts of a set of services a dry run drives (`app.Services` satisfies it)."""

    content: ContentService
    world: WorldService
    swarms: SwarmService
    fleet: FleetService
    machines: MachineService
    tasks: TaskService
    sim_drivers: dict[int, Driver]
    hooks: Any
    plugins: Any
    bus: Bus

    def running(self) -> Any: ...


ServicesFactory = Callable[[Config, Clock], Awaitable[SimServices]]


@dataclass
class _Seed:
    run_id: str
    config: Config
    dim: str
    region: Box
    sections: dict[SectionKey, Section]
    fallback: str
    seed: int
    snapshot: Path | None
    snapshot_id: str | None
    swarm: Swarm
    turtles: list[TurtleRecord]
    containers: list[tuple[ContainerRef, dict[str, int]]]
    machines: list[Machine]
    tasks: list[TaskSpec]
    timeout_s: float
    tick_costs: dict[str, int] = field(default_factory=dict[str, int])


class SimulationService:
    def __init__(  # noqa: PLR0917
        self,
        config: Config,
        clock: Clock,
        bus: Bus,
        repos: Repositories | None,
        factory: ServicesFactory,
        tasks: TaskService,
        swarms: SwarmService,
        fleet: FleetService,
        world: WorldService,
        content: ContentService,
        machines: MachineService,
        stock: StockService,
        *,
        hooks: Any = None,
        sim_drivers: dict[int, Driver] | None = None,
        peripheral_types: Callable[[], dict[str, Any]] = dict,
        default_world: Callable[[], str] | None = None,
    ) -> None:
        self.config = config
        self.default_world = default_world or (lambda: config.sim.default_world)
        """The generator for cells a dry run doesn't know (the runtime setting, else `sim.default_world`)."""
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.factory = factory
        self.tasks = tasks
        self.swarms = swarms
        self.fleet = fleet
        self.world = world
        self.content = content
        self.machines = machines
        self.stock = stock
        self.hooks = hooks
        self.sim_drivers = sim_drivers if sim_drivers is not None else {}
        self.peripheral_types = peripheral_types
        self.runs: dict[str, SimRun] = {}
        self.live: dict[str, LiveSim] = {}
        self.live_worlds: dict[str, SimWorld] = {}
        self._jobs: set[asyncio.Task[None]] = set()
        bus.register_topics(SIM_TOPICS)

    async def start(self) -> None:
        if self.repos is None:
            return
        for doc in await self.repos.sim_runs.all():
            run = SimRun.model_validate(doc)
            if run.status == "running":  # the server stopped during the run
                run = run.model_copy(update={"status": "error", "error": "server restarted during the run"})
            self.runs[run.id] = run

    async def stop(self) -> None:
        for job in list(self._jobs):
            job.cancel()
        for job in list(self._jobs):
            try:
                await job
            except (asyncio.CancelledError, Exception):
                log.debug("sim job ended on stop")
        for swarm_id in list(self.live):
            await self.stop_live(swarm_id, delete_swarm=False)

    # -- dry runs

    def list_runs(self) -> list[SimRun]:
        return sorted(self.runs.values(), key=lambda r: (r.created_at, r.id), reverse=True)

    def get_run(self, run_id: str) -> SimRun:
        r = self.runs.get(run_id)
        if r is None:
            raise NotFound(f"simulation run {run_id} not found", details={"run_id": run_id})
        return r

    async def start_run(self, req: SimRunRequest) -> SimRun:
        """Starts a dry run in the background and returns it (status `running`)."""
        seed = await self._seed(req)
        run = SimRun(
            id=seed.run_id,
            goal_id=req.goal_id,
            swarm_id=seed.swarm.id,
            created_at=self.clock.now_ms(),
            timeout_s=req.timeout_s,
            region=seed.region,
        )
        await self._save(run)
        job = asyncio.get_running_loop().create_task(self._job(seed, run), name=f"sim-run-{run.id}")
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return run

    async def run(self, req: SimRunRequest) -> SimRun:
        """Runs a dry run to the end (scripts and tests)."""
        seed = await self._seed(req)
        run = SimRun(id=seed.run_id, goal_id=req.goal_id, swarm_id=seed.swarm.id, created_at=self.clock.now_ms())
        await self._save(run)
        await self._job(seed, run)
        return self.runs[run.id]

    async def _job(self, seed: _Seed, run: SimRun) -> None:
        try:
            result = await self.clock.run_sync(_run_in_thread, self.factory, seed)
        except Exception as e:
            log.exception("simulation run %s failed", run.id)
            result = run.model_copy(update={"status": "error", "error": f"{type(e).__name__}: {e}"})
        result = result.model_copy(
            update={"finished_at": self.clock.now_ms(), "created_at": run.created_at, "goal_id": run.goal_id}
        )
        await self._save(result)

    async def _save(self, run: SimRun) -> None:
        self.runs[run.id] = run
        if self.repos is not None:
            await self.repos.sim_runs.put(
                run.id, run.model_dump(mode="json"), t=self.clock.now_ms(), created_at=run.created_at, status=run.status
            )
        self.bus.publish("sim.run", SimRunUpdated(run=run))

    async def _seed(self, req: SimRunRequest) -> _Seed:
        goal = self.tasks.goal(req.goal_id)
        graph = self.tasks.graph(goal.graph_id)
        swarm = self.swarms.get(goal.swarm_id)
        live = [t for t in graph.tasks.values() if not t.terminal]
        if not live:
            raise ValidationFailed("the goal has no tasks left to simulate", details={"goal_id": goal.id})
        turtles = [r for r in self.fleet.in_swarm(swarm.id) if r.pose is not None]
        if not turtles:
            raise ValidationFailed("the swarm has no turtles with a known pose to simulate with")
        dim = turtles[0].dim
        points = [Vec3(r.pose.x, r.pose.y, r.pose.z) for r in turtles if r.pose is not None]
        points += [Vec3(*t.position_hint) for t in live if t.position_hint is not None]
        containers = self.swarms.containers_for(swarm.id)
        points += [c.vec for c in containers]
        machines = self.machines.list(swarm_id=swarm.id)
        points += [m.vec for m in machines]
        for t in live:
            p = t.params
            for a, b in (("x1", "x2"), ("x", "x")):
                if a in p and b in p and "y" + a[1:] in p and "z" + a[1:] in p:
                    points.append(Vec3(int(p[a]), int(p["y" + a[1:]]), int(p["z" + a[1:]])))
                    points.append(Vec3(int(p[b]), int(p["y" + b[1:]]), int(p["z" + b[1:]])))
        lo = Vec3(min(v.x for v in points), min(v.y for v in points), min(v.z for v in points))
        hi = Vec3(max(v.x for v in points), max(v.y for v in points), max(v.z for v in points))
        m = Vec3(req.margin, req.margin, req.margin)
        region = Box(lo - m, hi + m)
        size = hi - lo + m.scale(2) + Vec3(1, 1, 1)
        if size.x * size.y * size.z > MAX_REGION_CELLS:
            raise ValidationFailed(
                f"the goal spans {size.x}x{size.y}x{size.z} cells; simulate a smaller goal or a smaller margin"
            )
        sections = await self.world.copy_region(dim, region)
        snapshot = self.content.active_id
        snap_path = (self.content.content_dir / f"{snapshot}.sqlite") if snapshot else None
        by_id = {t.id: t for t in live}
        specs = [
            TaskSpec(
                title=t.title,
                skill=t.skill,
                params=dict(t.params),
                depends_on=[d for d in t.depends_on if d in by_id],
                key=t.id,
                requirements=t.requirements,
                preferred_turtle=t.preferred_turtle,
                same_turtle_as=t.same_turtle_as if t.same_turtle_as in by_id else None,
                position_hint=t.position_hint,
                max_attempts=t.max_attempts,
            )
            for t in sorted(live, key=lambda t: t.seq)
        ]
        return _Seed(
            run_id=make_id("run"),
            config=self.config,
            dim=dim,
            region=region,
            sections=sections,
            fallback=req.fallback or self.default_world(),
            seed=self.config.sim.seed,
            snapshot=snap_path if snap_path is not None and snap_path.is_file() else None,
            snapshot_id=snapshot,
            swarm=swarm,
            turtles=turtles,
            containers=[(c, self.stock.container(c.id)) for c in containers],
            machines=machines,
            tasks=specs,
            timeout_s=req.timeout_s,
            tick_costs=dict(self.config.sim.tick_costs),
        )

    # -- live simulated swarms

    def live_sims(self) -> list[LiveSim]:
        return sorted(self.live.values(), key=lambda s: s.name)

    async def start_live(self, req: LiveSimRequest) -> LiveSim:
        if req.world not in GENERATORS:
            raise ValidationFailed(f"unknown world {req.world!r}", details={"worlds": sorted(GENERATORS)})
        # its own dimension: the simulated turtles report into the world model like real ones, and must not
        # overwrite what real turtles mapped at the same coordinates
        n = 1
        while any(w.dim == f"{LIVE_DIM_PREFIX}{n}" for w in self.live_worlds.values()):
            n += 1
        world = SimWorld(GENERATORS[req.world](req.seed), dim=f"{LIVE_DIM_PREFIX}{n}")
        if self.content.active_id is not None:
            recipes = await self.content.recipes()
            tags = {t: await self.content.tag_members(t) for t in _tags_in(recipes)}
            install_content(world, recipes, tags)
        swarm = await self.swarms.create(_unique_name(self.swarms, req.name), simulated=True)
        base = Vec3(req.x, req.y, req.z)
        for v in [base + Vec3(dx, -1, dz) for dx in range(-3, req.turtles + 3) for dz in range(-3, 4)]:
            if not world.blocked(v):
                world.set(v, "minecraft:stone")
        chest_at = base + Vec3(-2, 0, 0)
        world.set(chest_at, "minecraft:chest")
        chest = await self.swarms.add_container(
            dim=world.dim, x=chest_at.x, y=chest_at.y, z=chest_at.z, role="storage", owner_swarm_id=swarm.id
        )
        swarm = await self.swarms.update(swarm.id, storage=[chest.id])
        sc = Scenario(world, self.clock)
        start = LIVE_ID_BASE + sum(len(s.turtle_ids) for s in self.live.values()) + len(self.live) * 100
        ids: list[int] = []
        for i in range(req.turtles):
            tid = start + i
            t = sc.spawn(
                tid,
                base + Vec3(i, 0, 0),
                Heading.NORTH,
                fuel=req.fuel,
                equipment={"left": "minecraft:diamond_pickaxe", "right": "minecraft:crafting_table"},
            )
            d = SimDriver(
                t,
                clock=self.clock,
                hooks=self.hooks,
                dim=world.dim,
                peripheral_types=self.peripheral_types,
                tick_costs=self.config.sim.tick_costs,
            )
            self.sim_drivers[tid] = d
            self.fleet.set_online(tid, True, pose=d.pose, dim=world.dim, label=f"{swarm.name}-{i + 1}")
            self.swarms.assign_turtle(tid, swarm.id)
            await d.sync()
            ids.append(tid)
        live = LiveSim(swarm_id=swarm.id, name=swarm.name, world=req.world, turtle_ids=ids, storage_id=chest.id)
        self.live[swarm.id] = live
        self.live_worlds[swarm.id] = world
        self.bus.publish("sim.live", LiveSimUpdated(swarm_id=swarm.id, live=live))
        return live

    async def stop_live(self, swarm_id: str, *, delete_swarm: bool = True) -> None:
        """Stops a live simulation: its goals are cancelled, its turtles forgotten, its swarm and chest removed."""
        live = self.live.pop(swarm_id, None)
        if live is None:
            raise NotFound(f"no live simulation for swarm {swarm_id}")
        self.live_worlds.pop(swarm_id, None)
        for g in self.tasks.list_goals(swarm_id, include_maintenance=True):
            if g.status not in ("done", "failed", "cancelled"):
                await self.tasks.cancel_goal(g.id)
        for tid in live.turtle_ids:
            self.sim_drivers.pop(tid, None)
            self.fleet.set_online(tid, False)
            self.swarms.assign_turtle(tid, None)
            if delete_swarm:
                await self.fleet.forget(tid)
        if delete_swarm and self.swarms.find(swarm_id) is not None:
            kept = 0
            for g in self.tasks.list_goals(swarm_id, include_maintenance=True):
                try:
                    await self.tasks.delete_goal(g.id)
                except Conflict:  # a task is still stopping: keep the swarm so its goal stays valid
                    kept += 1
            if not kept:
                with contextlib.suppress(NotFound):
                    await self.swarms.remove_container(live.storage_id)
                await self.swarms.delete(swarm_id)
        self.bus.publish("sim.live", LiveSimUpdated(swarm_id=swarm_id, stopped=True))


def _unique_name(swarms: SwarmService, name: str) -> str:
    if swarms.by_name(name) is None:
        return name
    n = 2
    while swarms.by_name(f"{name}-{n}") is not None:
        n += 1
    return f"{name}-{n}"


def _tags_in(recipes: list[Any]) -> set[str]:
    out: set[str] = set()
    for r in recipes:
        for ing in r.inputs:
            for o in ing.options:
                tag = getattr(o, "tag", None)
                if tag:
                    out.add(tag)
    return out


# -- the dry run itself (worker thread, own event loop)


def _run_in_thread(factory: ServicesFactory, seed: _Seed) -> SimRun:
    return asyncio.run(_simulate(factory, seed))


async def _simulate(factory: ServicesFactory, seed: _Seed) -> SimRun:
    tmp = Path(tempfile.mkdtemp(prefix=f"taas-{seed.run_id}-"))
    try:
        clock = VirtualClock()
        async with clock.running():
            server = seed.config.server.model_copy(update={"data_dir": tmp})
            logging_cfg = seed.config.logging.model_copy(update={"json_file": False})
            cfg = seed.config.model_copy(update={"server": server, "logging": logging_cfg})
            if seed.snapshot is not None:
                (tmp / "content").mkdir(parents=True, exist_ok=True)
                shutil.copy2(seed.snapshot, tmp / "content" / seed.snapshot.name)
            services = await factory(cfg, clock)
            async with services.running():
                return await _drive(services, clock, seed)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def _drive(services: SimServices, clock: VirtualClock, seed: _Seed) -> SimRun:
    if seed.snapshot_id is not None and seed.snapshot is not None:
        try:
            await services.content.set_active(seed.snapshot_id)
        except Exception:
            log.warning("the dry run continues without the content snapshot", exc_info=True)
    fallback = GENERATORS.get(seed.fallback, GENERATORS["flat"])(seed.seed)
    sim = SimWorld(FromSections(seed.sections, fallback), dim=seed.dim)
    if services.content.active_id is not None:
        recipes = await services.content.recipes()
        install_content(sim, recipes, {t: await services.content.tag_members(t) for t in _tags_in(recipes)})
    for key, s in seed.sections.items():
        for i, cell in s.iter_known():
            v = index_pos(key, i)
            services.world.set_block(BlockPos(seed.dim, v.x, v.y, v.z), cell.block.name, cell.source, cell.t)
    sw = seed.swarm
    swarm = await services.swarms.create(sw.name, policies=sw.policies.model_dump(), priority=sw.priority)
    ids: dict[str, str] = {}
    for c, items in seed.containers:
        if sim.container(c.vec) is None:
            sim.set(c.vec, "minecraft:chest")
        slots = sim.container(c.vec)
        if slots is not None:
            i = 0
            for name, count in items.items():
                left = count
                while left > 0 and i < len(slots):
                    n = min(64, left)
                    slots[i] = Stack(name, n)
                    left -= n
                    i += 1
        nc = await services.swarms.add_container(
            dim=c.dim, x=c.x, y=c.y, z=c.z, side=c.side, role=c.role, owner_swarm_id=swarm.id, label=c.label
        )
        ids[c.id] = nc.id
    swarm = await services.swarms.update(
        swarm.id,
        storage=[ids[i] for i in sw.storage if i in ids],
        fuel_sources=[ids[i] for i in sw.fuel_sources if i in ids],
        home=sw.home,
    )
    for m in seed.machines:
        try:
            mt = services.machines.type_of(m)
            if mt.block:
                sim.set(m.vec, mt.block)
            await services.machines.add(type=m.type, x=m.x, y=m.y, z=m.z, rotation=m.rotation, swarm_id=swarm.id)
        except Exception:
            log.warning("machine %s left out of the dry run", m.id, exc_info=True)
    sc = Scenario(sim, clock)
    for r in seed.turtles:
        assert r.pose is not None
        carried: dict[str, int] = {}
        for st in r.inventory:
            if st is not None:
                carried[st.name] = carried.get(st.name, 0) + st.count
        t = sc.spawn(
            r.id,
            Vec3(r.pose.x, r.pose.y, r.pose.z),
            Heading(r.pose.heading),
            fuel=r.fuel if r.fuel is not None else 0,
            equipment=dict(r.equipment),
            items=carried,
        )
        d = SimDriver(
            t,
            clock=clock,
            hooks=services.hooks,
            dim=seed.dim,
            peripheral_types=lambda: dict(services.plugins.registries.peripheral_types.items()),
            tick_costs=seed.tick_costs,
        )
        services.sim_drivers[t.id] = d
        services.fleet.set_online(t.id, True, pose=d.pose)
        services.swarms.assign_turtle(t.id, swarm.id)
        await d.sync()
    changed = 0

    def count_cells(env: Any) -> None:
        nonlocal changed
        changed += len(env.payload.cells)

    services.bus.subscribe_callback("world.delta", count_cells)
    goal = await services.tasks.create_goal(
        swarm.id, "custom", {"tasks": [s.model_dump(mode="json") for s in seed.tasks]}
    )
    await services.tasks.commit(goal.id)
    status: RunStatus = "done"
    try:
        virtual_s = await sc.run_until(
            lambda: services.tasks.goal(goal.id).status in ("done", "failed", "cancelled"),
            timeout_s=seed.timeout_s,
            poll_s=5,
        )
        status = "done" if services.tasks.goal(goal.id).status == "done" else "failed"
    except TimeoutError:
        virtual_s = seed.timeout_s
        status = "timeout"
    graph = services.tasks.graph(goal.graph_id)
    tasks = [
        SimTaskResult(
            task_id=t.key or t.id,
            title=t.title,
            skill=t.skill,
            status=t.status,
            error=t.error.message if t.error is not None else None,
        )
        for t in sorted(graph.tasks.values(), key=lambda t: t.seq)
    ]
    turtles = [SimTurtleResult(turtle_id=s.turtle_id, moves=s.moves, fuel_used=s.fuel_used) for s in sc.stats()]
    return SimRun(
        id=seed.run_id,
        goal_id="",
        swarm_id=seed.swarm.id,
        status=status,
        timeout_s=seed.timeout_s,
        virtual_s=round(virtual_s, 1),
        tasks=tasks,
        turtles=turtles,
        changed_cells=changed,
        region=seed.region,
    )


__all__ = [
    "LIVE_ID_BASE",
    "SIM_TOPICS",
    "LiveSim",
    "LiveSimRequest",
    "LiveSimUpdated",
    "SimRun",
    "SimRunRequest",
    "SimRunUpdated",
    "SimTaskResult",
    "SimTurtleResult",
    "SimulationService",
]
