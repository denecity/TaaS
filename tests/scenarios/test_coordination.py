"""Scenario: path walking in the simulator, alone and four turtles crossing in narrow tunnels (P6)."""

from __future__ import annotations

import asyncio

from taas.coord import PathWalker, ReservationTable
from taas.core import Box, Heading, Vec3, VirtualClock
from taas.drivers import SimDriver
from taas.sim import Empty, Flat, Scenario, SimWorld
from tests.support.worldhooks import WorldHooks, reveal, world_model


async def test_walk_digs_through_unknown_rock(vclock: VirtualClock) -> None:
    sim = SimWorld(Flat(ground=64))
    sc = Scenario(sim, vclock)
    world, registry = world_model(vclock)
    t = sc.spawn(1, Vec3(0, 64, 0))
    d = SimDriver(t, clock=vclock, hooks=WorldHooks(world, registry))
    walker = PathWalker(d, world, ReservationTable(vclock), vclock)
    r = await walker.walk_to(Vec3(4, 58, -3))
    assert r.ok, r.reason
    assert t.pos == Vec3(4, 58, -3)
    assert r.digs >= 6 and t.count_of("minecraft:dirt") + t.count_of("minecraft:cobblestone") >= 6
    # what it dug is known air now
    assert world.cell_at(Vec3(4, 58, -3)).block.is_air


async def test_walk_without_digging_finds_the_way_round(vclock: VirtualClock) -> None:
    sim = SimWorld(Empty())
    sim.fill(Vec3(-3, 63, -3), Vec3(3, 63, 3), "minecraft:stone")
    sim.fill(Vec3(1, 64, -2), Vec3(1, 65, 2), "minecraft:stone")  # a wall the model doesn't know yet
    sc = Scenario(sim, vclock)
    world, registry = world_model(vclock)
    t = sc.spawn(1, Vec3(0, 64, 0), Heading.EAST)
    d = SimDriver(t, clock=vclock, hooks=WorldHooks(world, registry))
    walker = PathWalker(d, world, ReservationTable(vclock), vclock)
    r = await walker.walk_to(Vec3(2, 64, 0), dig_policy="never", bounds=(Vec3(-3, 64, -3), Vec3(3, 66, 3)))
    assert r.ok, r.reason
    assert r.digs == 0 and r.replans >= 1
    assert world.cell_at(Vec3(1, 64, 0)).name == "minecraft:stone"


async def test_four_turtles_cross_in_narrow_tunnels(vclock: VirtualClock) -> None:
    sim = SimWorld(Empty())
    sim.fill(Vec3(-6, 63, -6), Vec3(6, 67, 6), "minecraft:stone")
    sim.fill(Vec3(-5, 64, 0), Vec3(5, 65, 0), None)  # east-west tunnel, 1 wide, 2 high
    sim.fill(Vec3(0, 64, -5), Vec3(0, 65, 5), None)  # north-south tunnel
    sc = Scenario(sim, vclock)
    world, registry = world_model(vclock)
    reveal(world, sim, Box(Vec3(-6, 63, -6), Vec3(6, 67, 6)))
    reservations = ReservationTable(vclock)
    hooks = WorldHooks(world, registry)
    trips = {
        1: (Vec3(-5, 64, 0), Vec3(5, 64, 0)),
        2: (Vec3(5, 64, 0), Vec3(-5, 64, 0)),
        3: (Vec3(0, 64, -5), Vec3(0, 64, 5)),
        4: (Vec3(0, 64, 5), Vec3(0, 64, -5)),
    }
    walkers: dict[int, PathWalker] = {}
    for tid, (start, _) in trips.items():
        t = sc.spawn(tid, start)
        walkers[tid] = PathWalker(SimDriver(t, clock=vclock, hooks=hooks), world, reservations, vclock, swarm_id="s")
        walkers[tid].occupy_here()

    async def go(tid: int):
        return await walkers[tid].walk_to(trips[tid][1], dig_policy="never")

    results = await sc.run(asyncio.gather(*(go(tid) for tid in trips)), timeout_s=600)
    for tid, r in zip(trips, results, strict=True):
        assert r.ok, (tid, r)
        assert sc.turtles[tid].pos == trips[tid][1]
    assert sim.count(None, Vec3(-6, 63, -6), Vec3(6, 67, 6)) == 11 * 2 + 11 * 2 - 2  # nothing was dug
    assert all(r.kind == "occupy" for r in reservations.all())
    assert reservations.waits == {}
