"""Rigs: one driver plus control over the world it acts in. The same tests run against every rig.

- `sim`: SimDriver on a SimTurtle in an empty SimWorld.
- `emulated`: RealDriver through the gateway to the real firmware in the Lua emulator.

Running it against a real turtle is IN_GAME_CHECKLIST F1.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

import pytest

from taas.core import Bus, Vec3, VirtualClock
from taas.drivers import Driver, RealDriver, RecordingHooks, SimDriver
from taas.gateway import GatewayService
from taas.sim import Empty, SimTurtle, SimWorld
from tests.support.emulated import EmulatedTurtle

START = Vec3(0, 64, 0)


class Rig(Protocol):
    driver: Driver
    hooks: RecordingHooks

    def set_block(self, v: Vec3, name: str | None) -> None: ...

    def block_at(self, v: Vec3) -> str | None: ...

    def give(self, slot: int, name: str, count: int) -> None: ...

    def set_fuel(self, fuel: int) -> None: ...

    def count_in(self, slot: int) -> int: ...


class SimRig:
    def __init__(self, vclock: VirtualClock) -> None:
        self.world = SimWorld(Empty())
        self.turtle = SimTurtle(self.world, 1, START, equipment={"left": "minecraft:diamond_pickaxe"})
        self.hooks = RecordingHooks()
        self.driver: Driver = SimDriver(self.turtle, clock=vclock, hooks=self.hooks)

    def set_block(self, v: Vec3, name: str | None) -> None:
        self.world.set(v, name)

    def block_at(self, v: Vec3) -> str | None:
        return self.world.name(v)

    def give(self, slot: int, name: str, count: int) -> None:
        self.turtle.give(name, count, slot=slot)

    def set_fuel(self, fuel: int) -> None:
        self.turtle.fuel = fuel

    def count_in(self, slot: int) -> int:
        s = self.turtle.slots[slot - 1]
        return s.count if s else 0


class EmulatedRig:
    def __init__(self, turtle: EmulatedTurtle, driver: RealDriver, hooks: RecordingHooks) -> None:
        self.turtle = turtle
        self.driver: Driver = driver
        self.hooks = hooks

    def set_block(self, v: Vec3, name: str | None) -> None:
        if name is None:
            self.turtle.world.blocks[f"{v.x},{v.y},{v.z}"] = None
        else:
            self.turtle.block(v.x, v.y, v.z, name)

    def block_at(self, v: Vec3) -> str | None:
        return self.turtle.world.blocks[f"{v.x},{v.y},{v.z}"]

    def give(self, slot: int, name: str, count: int) -> None:
        self.turtle.world.slots[slot] = self.turtle.fw.lua_table({"name": name, "count": count})

    def set_fuel(self, fuel: int) -> None:
        self.turtle.world.fuel = fuel

    def count_in(self, slot: int) -> int:
        s: Any = self.turtle.world.slots[slot]
        return int(s["count"]) if s is not None else 0


@pytest.fixture(params=["sim", "emulated"])
async def rig(request: pytest.FixtureRequest, vclock: VirtualClock) -> AsyncIterator[Rig]:
    if request.param == "sim":
        yield SimRig(vclock)
        return
    gw = GatewayService(vclock, Bus(vclock))
    await gw.start()
    t = EmulatedTurtle(gw, vclock, computer_id=1, pose=(START.x, START.y, START.z, 0))
    t.world.equipment.left = "minecraft:diamond_pickaxe"
    hooks = RecordingHooks()
    async with t.running():
        yield EmulatedRig(t, RealDriver(1, gw, clock=vclock, hooks=hooks), hooks)
    await gw.stop()
