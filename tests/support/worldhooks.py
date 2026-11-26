"""Driver hooks wired to a world model and registry, like `app.ServiceHooks` but without the fleet."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from taas.core import Box, Bus, Clock, Vec3
from taas.drivers import RecordingHooks
from taas.sim import SimWorld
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

PROFILES = Path(__file__).resolve().parents[2] / "profiles"


class WorldHooks(RecordingHooks):
    def __init__(self, world: WorldService, registry: ObservedRegistry) -> None:
        super().__init__()
        self.world = world
        self.registry = registry

    def observe(self, observations: Sequence[BlockObservation]) -> None:
        super().observe(observations)
        self.registry.observe_blocks(observations)
        self.world.observe(observations)

    def observe_scan(self, scan: GeoScan) -> None:
        super().observe_scan(scan)
        self.registry.observe_blocks(scan.blocks)
        self.world.observe_scan(scan)

    def observe_items(self, items: Sequence[ItemObservation]) -> None:
        super().observe_items(items)
        self.registry.observe_items(items)


def world_model(clock: Clock, bus: Bus | None = None) -> tuple[WorldService, ObservedRegistry]:
    bus = bus or Bus(clock)
    registry = ObservedRegistry(clock, bus, Classifier(ProfileService([PROFILES], "vanilla")))
    return WorldService(clock, bus, registry=registry), registry


def reveal(world: WorldService, sim: SimWorld, box: Box, t: int = 0) -> None:
    """Copies the simulated cells in `box` into the world model as if inspected (scenario set-up)."""
    from taas.core import BlockPos

    for v in box:
        world.set_block(BlockPos(world_dim(sim), v.x, v.y, v.z), sim.name(v), Source.INSPECT, t)


def world_dim(sim: SimWorld) -> str:
    return sim.dim


__all__ = ["PROFILES", "Vec3", "WorldHooks", "reveal", "world_model"]
