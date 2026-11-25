from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from taas.core import BlockPos, Box, Bus, Vec3, VirtualClock
from taas.db import Database, Repositories, migrate
from taas.world import (
    BlockObservation,
    Classifier,
    GeoScan,
    ItemObservation,
    ObservedRegistry,
    ProfileService,
    Source,
    WorldService,
)

REPO_PROFILES = Path(__file__).resolve().parents[3] / "profiles"


@pytest.fixture
async def repos(tmp_path: Path, vclock: VirtualClock) -> AsyncIterator[Repositories]:
    db = Database(tmp_path / "w.sqlite", vclock)
    await db.open()
    await migrate(db)
    yield Repositories(db)
    await db.close()


def make(
    vclock: VirtualClock, repos: Repositories | None, cache: int = 64
) -> tuple[WorldService, ObservedRegistry, Bus]:
    bus = Bus(vclock)
    registry = ObservedRegistry(
        vclock, bus, Classifier(ProfileService([REPO_PROFILES], "vanilla")), repos.registry if repos else None
    )
    world = WorldService(vclock, bus, repos.world_sections if repos else None, registry=registry, cache_sections=cache)
    return world, registry, bus


def obs(x: int, y: int, z: int, block: str | None, source: Any, t: int, **kw: Any) -> BlockObservation:  # noqa: PLR0917
    return BlockObservation(BlockPos("minecraft:overworld", x, y, z), block, source, t, **kw)


async def test_observe_and_query_across_section_borders(vclock: VirtualClock) -> None:
    world, _, _ = make(vclock, None)
    await world.start()
    world.observe([obs(-1, 64, 0, "minecraft:stone", "inspect", 1), obs(0, 64, 0, None, "inferred", 1)])
    world.observe(
        [obs(15, 64, 15, "minecraft:iron_ore", "geo_scan", 1), obs(16, 64, 16, "minecraft:dirt", "inspect", 1)]
    )
    cells = dict(await world.region("minecraft:overworld", Box(Vec3(-1, 64, 0), Vec3(16, 64, 16))))
    assert {v.t(): c.name for v, c in cells.items()} == {
        (-1, 64, 0): "minecraft:stone",
        (0, 64, 0): None,
        (15, 64, 15): "minecraft:iron_ore",
        (16, 64, 16): "minecraft:dirt",
    }
    assert world.cell(BlockPos("minecraft:overworld", 15, 64, 15)).source == Source.GEO_SCAN
    assert not world.cell(BlockPos("minecraft:the_nether", 15, 64, 15)).known
    assert world.category(world.cell_at(Vec3(15, 64, 15))) == "valuable"
    ores = await world.find(
        "minecraft:overworld", Box(Vec3(-20, 0, -20), Vec3(20, 100, 20)), lambda c: c.name == "minecraft:iron_ore"
    )
    assert ores == [Vec3(15, 64, 15)]
    await world.stop()


async def test_geo_scan_fills_air_and_keeps_newer_inspect(vclock: VirtualClock) -> None:
    world, registry, _ = make(vclock, None)
    await world.start()
    world.observe([obs(1, 0, 0, "minecraft:chest", "inspect", 100)])
    origin = BlockPos("minecraft:overworld", 0, 0, 0)
    scan = GeoScan(
        origin,
        1,
        (obs(0, -1, 0, "minecraft:coal_ore", "geo_scan", 50, tags=("c:ores",)),),
        t=50,
    )
    registry.observe_blocks(scan.blocks)
    world.observe_scan(scan)
    region = dict(await world.region("minecraft:overworld", Box(Vec3(-1, -1, -1), Vec3(1, 1, 1))))
    assert len(region) == 26  # the scanner's own cell isn't observed
    assert region[Vec3(0, -1, 0)].name == "minecraft:coal_ore"
    assert region[Vec3(1, 0, 0)].name == "minecraft:chest"  # newer inspect kept
    assert region[Vec3(-1, 1, 1)].block.is_air and region[Vec3(-1, 1, 1)].source == Source.GEO_SCAN
    assert registry.require("block", "minecraft:coal_ore").category == "valuable"
    await world.stop()


async def test_persistence_lru_and_pending_loads(vclock: VirtualClock, repos: Repositories) -> None:
    world, _, _ = make(vclock, repos, cache=2)
    await world.start()
    for i in range(5):
        world.observe([obs(i * 16, 0, 0, "minecraft:stone", "inspect", 1)])
    await world.flush()
    assert world.stats()["loaded_sections"] <= 2
    assert world.stats()["stored_sections"] == 5
    # observing into an evicted, stored section queues until it is loaded
    world.observe([obs(1, 0, 0, "minecraft:dirt", "inspect", 2)])
    await world.settle()
    assert (await world.get(BlockPos("minecraft:overworld", 1, 0, 0))).name == "minecraft:dirt"
    assert (await world.get(BlockPos("minecraft:overworld", 0, 0, 0))).name == "minecraft:stone"
    await world.stop()

    again, _, _ = make(vclock, repos)
    await again.start()
    assert (await again.get(BlockPos("minecraft:overworld", 64, 0, 0))).name == "minecraft:stone"
    assert (await again.get(BlockPos("minecraft:overworld", 1, 0, 0))).name == "minecraft:dirt"
    await again.clear()
    assert not (await again.get(BlockPos("minecraft:overworld", 64, 0, 0))).known
    await again.stop()


async def test_deltas_and_region_subscriptions(vclock: VirtualClock) -> None:
    world, _, bus = make(vclock, None)
    seen: list[Any] = []
    bus.subscribe_callback("world.delta", lambda env: seen.append(env.payload))
    sub: list[Any] = []
    unsubscribe = world.subscribe_region("minecraft:overworld", Box(Vec3(0, 0, 0), Vec3(3, 3, 3)), sub.extend)
    await world.start()
    world.observe([obs(1, 1, 1, "minecraft:stone", "inspect", 1), obs(10, 1, 1, "minecraft:stone", "inspect", 1)])
    world.observe([obs(1, 1, 1, "minecraft:stone", "inspect", 2)])  # same block: no visible change, still one cell
    await vclock.sleep(0.3)
    assert len(seen) == 1 and len(seen[0].cells) == 2
    assert [(c.x, c.block, c.source) for c in sub] == [(1, "minecraft:stone", "inspect")]
    unsubscribe()
    world.observe([obs(2, 2, 2, None, "inferred", 3)])
    await vclock.sleep(0.3)
    assert len(seen) == 2 and len(sub) == 1
    await world.stop()


async def test_placement_learning(vclock: VirtualClock, repos: Repositories) -> None:
    world, registry, _ = make(vclock, repos)
    await registry.start()
    await world.start()
    world.observe([obs(0, 0, 0, None, "placed", 1, item="minecraft:wheat_seeds")])
    assert world.cell_at(Vec3(0, 0, 0)).name == "minecraft:wheat_seeds"
    world.observe([obs(0, 0, 0, "minecraft:wheat", "inspect", 2, state={"age": "0"})])
    assert registry.require("item", "minecraft:wheat_seeds").places_as == "minecraft:wheat"
    assert registry.require("block", "minecraft:wheat").placed_by == "minecraft:wheat_seeds"
    registry.observe_items([ItemObservation("minecraft:coal", "Coal", ("minecraft:coals",), 64)])
    assert registry.require("item", "minecraft:coal").category == "fuel"
    assert registry.require("item", "minecraft:coal").display_name == "Coal"
    await world.stop()
    await registry.stop()
    reloaded, _, _ = make(vclock, repos)
    assert reloaded.registry is not None
    await reloaded.registry.start()
    assert reloaded.registry.require("item", "minecraft:wheat_seeds").places_as == "minecraft:wheat"
    await reloaded.registry.stop()


async def test_registry_reclassifies_on_override(tmp_path: Path, vclock: VirtualClock) -> None:
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "p.toml").write_text('[[rule]]\ntag = "c:ores"\ncategory = "valuable"\n', "utf-8")
    bus = Bus(vclock)
    registry = ObservedRegistry(vclock, bus, Classifier(ProfileService([folder], "p")))
    updates: list[Any] = []
    bus.subscribe_callback("registry.updated", lambda env: updates.extend(env.payload.entries))
    await registry.start()
    registry.observe_blocks([obs(0, 0, 0, "mod:thing", "inspect", 1)])
    assert registry.require("block", "mod:thing").category == "unknown"
    registry.observe_blocks([obs(0, 0, 0, "mod:thing", "inspect", 2, tags=("c:ores",))])
    assert registry.require("block", "mod:thing").category == "valuable"
    registry.set_category("block", "mod:thing", "protected")
    assert registry.require("block", "mod:thing").category == "protected"
    assert [e.name for e in registry.all(category="protected")] == ["mod:thing"]
    await vclock.sleep(2.5)
    assert updates and updates[-1].category == "protected"
    await registry.stop()
