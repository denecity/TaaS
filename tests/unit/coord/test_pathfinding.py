from __future__ import annotations

import time

from taas.coord import ReservationTable, WorldCosts, find_path
from taas.core import BlockPos, Vec3, VirtualClock
from taas.world import Source
from tests.support.worldhooks import world_model

D = "minecraft:overworld"


def grid_cost(walls: set[tuple[int, int, int]]):
    def cost(x: int, y: int, z: int) -> float | None:
        if y != 0 or not (0 <= x < 10 and 0 <= z < 10) or (x, y, z) in walls:
            return None
        return 1.0

    return cost


def test_maze_and_unreachable() -> None:
    walls = {(5, 0, z) for z in range(9)}  # a wall with a gap at z = 9
    p = find_path(grid_cost(walls), Vec3(0, 0, 0), [Vec3(9, 0, 0)])
    assert p is not None and p.cells[-1] == Vec3(9, 0, 0)
    assert Vec3(5, 0, 9) in p.cells
    assert all(
        abs((a - b).x) + abs((a - b).y) + abs((a - b).z) == 1
        for a, b in zip([Vec3(0, 0, 0), *p.cells], p.cells, strict=False)
    )
    walls.add((5, 0, 9))
    assert find_path(grid_cost(walls), Vec3(0, 0, 0), [Vec3(9, 0, 0)]) is None
    assert find_path(grid_cost(set()), Vec3(0, 0, 0), [Vec3(0, 0, 0)]) is not None


def test_goal_test_and_budget() -> None:
    p = find_path(grid_cost(set()), Vec3(0, 0, 0), goal_test=lambda v: v.x == 3 and v.z == 3)
    assert p is not None and len(p) == 6
    assert find_path(grid_cost(set()), Vec3(0, 0, 0), [Vec3(9, 0, 9)], node_budget=5) is None


def test_prefers_straight_lines() -> None:
    p = find_path(grid_cost(set()), Vec3(0, 0, 0), [Vec3(3, 0, 3)])
    assert p is not None
    turns = sum(
        1 for a, b, c in zip([Vec3(0, 0, 0), *p.cells], p.cells, p.cells[1:], strict=False) if (b - a) != (c - b)
    )
    assert turns == 1


def test_fifty_thousand_nodes_under_a_second() -> None:
    def open_space(x: int, y: int, z: int) -> float | None:
        return 1.0 if 0 <= y < 40 and 0 <= x < 40 and 0 <= z < 40 else None

    start = time.perf_counter()
    p = find_path(open_space, Vec3(0, 0, 0), [Vec3(100, 0, 0)], node_budget=50_000)
    elapsed = time.perf_counter() - start
    assert p is None  # budget exhausted
    assert elapsed < 1.0, elapsed


async def test_world_costs(vclock: VirtualClock) -> None:
    world, _ = world_model(vclock)
    res = ReservationTable(vclock)

    def put(x: int, name: str | None) -> None:
        world.set_block(BlockPos(D, x, 64, 0), name, Source.INSPECT)

    put(1, None)
    put(2, "minecraft:stone")
    put(3, "minecraft:bedrock")
    put(4, "minecraft:lava")
    put(5, "minecraft:chest")
    costs = WorldCosts(world, dim=D, turtle_id=1, reservations=res)
    assert costs(1, 64, 0) == 1.0
    assert costs(2, 64, 0) == 3.0
    assert costs(3, 64, 0) is None and costs(4, 64, 0) is None and costs(5, 64, 0) is None
    assert costs(9, 64, 0) == 2.0  # unknown
    assert WorldCosts(world, dim=D, turtle_id=1, dig_policy="never")(2, 64, 0) is None
    assert WorldCosts(world, dim=D, turtle_id=1, dig_policy="always")(2, 64, 0) == 1.0
    res.try_reserve(2, "s", [(D, 1, 64, 0)], "path")
    assert costs(1, 64, 0) == 5.0
    assert WorldCosts(world, dim=D, turtle_id=1, reservations=res, avoid_reserved=True)(1, 64, 0) is None
    res.try_reserve(2, "s", [(D, 9, 64, 0)], "occupy")
    assert costs(9, 64, 0) is None
    assert costs(0, 400, 0) is None
