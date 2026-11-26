"""`Driver`: the TurtleAPI every skill uses, shared by the real and the simulated driver (ARCHITECTURE 8.3).

A driver subclass only has to run `Call`s and return CC's raw values (`_run`). Everything else lives here, so
both drivers behave identically: result parsing, pipelining, and the observations fed into the world model
(ARCHITECTURE 12.2) and the fleet.
"""

from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from typing import Any

from taas.core import (
    OVERWORLD,
    BlockPos,
    Clock,
    Heading,
    NeedsHelp,
    TurtleCommandFailed,
    Vec3,
)
from taas.drivers.api import (
    SKIPPED,
    ActionResult,
    BlockInfo,
    Call,
    DriverHooks,
    InspectResult,
    NullHooks,
    RunOutcome,
    item_observation,
)
from taas.fleet import SLOTS, ItemStack, Side, TurtleUpdate, parse_inventory
from taas.protocol import Fuel, Pose, Result
from taas.world import BlockObservation

MOVES = {"turtle.forward": "forward", "turtle.back": "back", "turtle.up": "up", "turtle.down": "down"}
TURNS = {"turtle.turnLeft": -1, "turtle.turnRight": 1}
DIGS = {"turtle.dig": "forward", "turtle.digUp": "up", "turtle.digDown": "down"}
PLACES = {"turtle.place": "forward", "turtle.placeUp": "up", "turtle.placeDown": "down"}
DETECTS = {"turtle.detect": "forward", "turtle.detectUp": "up", "turtle.detectDown": "down"}
INSPECTS = {"turtle.inspect": "forward", "turtle.inspectUp": "up", "turtle.inspectDown": "down"}
INVENTORY_CHANGING = frozenset(
    {
        *DIGS,
        *PLACES,
        "turtle.suck",
        "turtle.suckUp",
        "turtle.suckDown",
        "turtle.drop",
        "turtle.dropUp",
        "turtle.dropDown",
        "turtle.transferTo",
        "turtle.refuel",
        "turtle.craft",
        "turtle.equipLeft",
        "turtle.equipRight",
    }
)
PIPELINE_SAFE = frozenset(
    {*MOVES, *TURNS, *DIGS, *PLACES, "turtle.select", "turtle.suck", "turtle.suckUp", "turtle.suckDown"}
    | {"turtle.drop", "turtle.dropUp", "turtle.dropDown", "turtle.attack", "turtle.attackUp", "turtle.attackDown"}
)
"""Calls that return `true` / `false, reason`: a batch with `stop_on_false` stops exactly at a failed action."""

NOTHING_TO_DIG = "Nothing to dig here"
NO_BLOCK = "No block to inspect"


def _vec_of(pose: Pose) -> Vec3:
    return Vec3(pose.x, pose.y, pose.z)


def _target(pos: Vec3, heading: Heading, direction: str) -> Vec3:
    if direction == "up":
        return pos + Vec3(0, 1, 0)
    if direction == "down":
        return pos + Vec3(0, -1, 0)
    if direction == "back":
        return pos - heading.delta
    return pos + heading.delta


class Driver(ABC):
    """The TurtleAPI. Methods mirror CC's turtle functions and return structured results."""

    def __init__(
        self,
        turtle_id: int,
        *,
        clock: Clock,
        hooks: DriverHooks | None = None,
        dim: str = OVERWORLD,
        peripheral_types: Callable[[], Mapping[str, Any]] = dict,
    ) -> None:
        self.turtle_id = turtle_id
        self.clock = clock
        self.hooks: DriverHooks = hooks or NullHooks()
        self.dim = dim
        self._peripheral_types = peripheral_types
        self.selected_slot = 1
        self.slot_items: dict[int, str | None] = {}
        """Item names per slot as far as the driver knows (from inventory reads)."""
        self.fuel: Fuel | None = None
        self.calls = 0
        self.round_trips = 0

    # -- what subclasses provide

    @abstractmethod
    async def _run(self, calls: Sequence[Call], *, stop_on_false: bool) -> RunOutcome:
        """Runs the calls in order on the turtle and returns their raw CC values.

        With `stop_on_false`, the run stops after the first call whose first value is `false`. A Lua error stops
        it too and sets `RunOutcome.error`.
        """

    @abstractmethod
    def current_pose(self) -> Pose | None:
        """The turtle's pose as last reported."""

    @abstractmethod
    async def exec(self, src: str, *, timeout: float | None = None) -> list[Any]:
        """Escape hatch: runs raw Lua and returns its values. Raises `TurtleCommandFailed` if it throws."""

    @abstractmethod
    async def batch(
        self,
        steps: list[str],
        *,
        stop_on_error: bool = True,
        stop_on_false: bool = False,
        timeout: float | None = None,
    ) -> Result:
        """Escape hatch: runs several raw Lua chunks in one request."""

    @property
    def pose(self) -> Pose | None:
        return self.current_pose()

    # -- running calls

    async def run(self, calls: Sequence[Call], *, stop_on_false: bool = False) -> RunOutcome:
        """Runs calls, records what they reveal, and raises `TurtleCommandFailed` if one threw."""
        if not calls:
            return RunOutcome(values=[], pose=self.current_pose())
        before = self.current_pose()
        out = await self._run(calls, stop_on_false=stop_on_false)
        self.calls += len(calls)
        self.round_trips += 1
        self._digest(calls, out, before)
        if out.error is not None:
            failed = calls[len(out.values)] if len(out.values) < len(calls) else calls[-1]
            raise TurtleCommandFailed(
                f"{failed.fn} failed on turtle {self.turtle_id}: {out.error}",
                code="lua_error",
                details={"turtle_id": self.turtle_id, "call": failed.fn, "error": out.error},
            )
        return out

    async def call(self, fn: str, *args: Any) -> list[Any]:
        """Runs one CC function and returns its raw values."""
        out = await self.run([Call(fn, args)])
        return out.values[0]

    async def call1(self, fn: str, *args: Any) -> Any:
        values = await self.call(fn, *args)
        return values[0] if values else None

    def _digest(self, calls: Sequence[Call], out: RunOutcome, before: Pose | None) -> None:
        now = self.clock.now_ms()
        tid = self.turtle_id
        pos = _vec_of(before) if before is not None else None
        heading = Heading(before.heading) if before is not None else None
        obs: list[BlockObservation] = []
        update = TurtleUpdate()
        inventory_changed = False

        def air(v: Vec3, source: str = "inferred") -> None:
            obs.append(BlockObservation(BlockPos(self.dim, v.x, v.y, v.z), None, source, now, turtle_id=tid))  # pyright: ignore[reportArgumentType]

        for call, values in zip(calls, out.values, strict=False):
            fn = call.fn
            ok = bool(values) and values[0] is True
            reason = values[1] if len(values) > 1 and isinstance(values[1], str) else None
            if fn in MOVES:
                if ok:
                    if self.fuel is not None and isinstance(self.fuel, int):
                        self.fuel = max(0, self.fuel - 1)
                        update.fuel = self.fuel
                    if pos is not None and heading is not None:
                        air(pos)
                        pos = _target(pos, heading, MOVES[fn])
                        air(pos)
            elif fn in TURNS:
                if ok and heading is not None:
                    heading = heading.right() if TURNS[fn] > 0 else heading.left()
            elif fn in DIGS:
                if pos is not None and heading is not None and (ok or reason == NOTHING_TO_DIG):
                    air(_target(pos, heading, DIGS[fn]))
            elif fn in DETECTS:
                if pos is not None and heading is not None and values and values[0] is False:
                    air(_target(pos, heading, DETECTS[fn]))
            elif fn in INSPECTS:
                if pos is not None and heading is not None:
                    cell = _target(pos, heading, INSPECTS[fn])
                    info = BlockInfo.from_cc(values[1]) if ok and len(values) > 1 else None
                    if info is not None:
                        obs.append(
                            BlockObservation(
                                BlockPos(self.dim, cell.x, cell.y, cell.z),
                                info.name,
                                "inspect",
                                now,
                                state=info.state_strings(),
                                tags=tuple(info.tags),
                                turtle_id=tid,
                            )
                        )
                    elif reason == NO_BLOCK:
                        air(cell, "inspect")
            elif fn in PLACES:
                if ok and pos is not None and heading is not None:
                    cell = _target(pos, heading, PLACES[fn])
                    item = self.slot_items.get(self.selected_slot)
                    obs.append(
                        BlockObservation(
                            BlockPos(self.dim, cell.x, cell.y, cell.z), None, "placed", now, turtle_id=tid, item=item
                        )
                    )
            elif fn == "turtle.select":
                if ok and call.args:
                    self.selected_slot = int(call.args[0])
                    update.selected_slot = self.selected_slot
            elif fn == "turtle.getFuelLevel" and values:
                self.fuel = values[0]
                update.fuel = values[0]
            elif fn == "turtle.getItemDetail" and values:
                stack = ItemStack.from_cc(values[0])
                slot = int(call.args[0]) if call.args and call.args[0] is not None else self.selected_slot
                self.slot_items[slot] = stack.name if stack else None
                update.slots[slot] = stack
                if stack is not None:
                    self.hooks.observe_items([item_observation(stack)])
            elif fn == "taas.inventory" and values:
                inv = parse_inventory(values[0])
                self.slot_items = {i + 1: (s.name if s else None) for i, s in enumerate(inv)}
                update.inventory = inv
                self.hooks.observe_items([item_observation(s) for s in inv if s is not None])
            if fn in INVENTORY_CHANGING and ok:
                inventory_changed = True
        if inventory_changed:
            self.inventory_stale = True
        update.pose = out.pose
        if obs:
            self.hooks.observe(obs)
        self.hooks.turtle_update(tid, update)

    inventory_stale: bool = True
    """True when an action may have changed the inventory since it was last read."""

    # -- movement

    async def _action(self, fn: str, *args: Any) -> ActionResult:
        return ActionResult.of(await self.call(fn, *args))

    async def forward(self) -> ActionResult:
        return await self._action("turtle.forward")

    async def back(self) -> ActionResult:
        return await self._action("turtle.back")

    async def up(self) -> ActionResult:
        return await self._action("turtle.up")

    async def down(self) -> ActionResult:
        return await self._action("turtle.down")

    async def turn_left(self) -> ActionResult:
        return await self._action("turtle.turnLeft")

    async def turn_right(self) -> ActionResult:
        return await self._action("turtle.turnRight")

    async def face(self, heading: Heading | int) -> ActionResult:
        """Turns (fewest turns) to face `heading`. Needs a known pose."""
        pose = self.current_pose()
        if pose is None:
            raise NeedsHelp("cannot face a heading: the pose is unknown", details={"turtle_id": self.turtle_id})
        turns = Heading(pose.heading).turns_to(Heading(heading))
        if turns == 0:
            return ActionResult(ok=True)
        fn = "turtle.turnRight" if turns > 0 else "turtle.turnLeft"
        out = await self.run([Call(fn)] * abs(turns), stop_on_false=True)
        return ActionResult.of(out.values[-1])

    # -- world

    async def dig(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.dig", *([side] if side else []))

    async def dig_up(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.digUp", *([side] if side else []))

    async def dig_down(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.digDown", *([side] if side else []))

    async def place(self, text: str | None = None) -> ActionResult:
        return await self._action("turtle.place", *([text] if text else []))

    async def place_up(self, text: str | None = None) -> ActionResult:
        return await self._action("turtle.placeUp", *([text] if text else []))

    async def place_down(self, text: str | None = None) -> ActionResult:
        return await self._action("turtle.placeDown", *([text] if text else []))

    async def detect(self) -> bool:
        return bool(await self.call1("turtle.detect"))

    async def detect_up(self) -> bool:
        return bool(await self.call1("turtle.detectUp"))

    async def detect_down(self) -> bool:
        return bool(await self.call1("turtle.detectDown"))

    async def _inspect(self, fn: str) -> InspectResult:
        values = await self.call(fn)
        if values and values[0] is True:
            return InspectResult(ok=True, block=BlockInfo.from_cc(values[1] if len(values) > 1 else None))
        return InspectResult(ok=False, reason=values[1] if len(values) > 1 else None)

    async def inspect(self) -> InspectResult:
        return await self._inspect("turtle.inspect")

    async def inspect_up(self) -> InspectResult:
        return await self._inspect("turtle.inspectUp")

    async def inspect_down(self) -> InspectResult:
        return await self._inspect("turtle.inspectDown")

    async def compare(self) -> bool:
        return bool(await self.call1("turtle.compare"))

    async def compare_up(self) -> bool:
        return bool(await self.call1("turtle.compareUp"))

    async def compare_down(self) -> bool:
        return bool(await self.call1("turtle.compareDown"))

    async def attack(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.attack", *([side] if side else []))

    async def attack_up(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.attackUp", *([side] if side else []))

    async def attack_down(self, side: Side | None = None) -> ActionResult:
        return await self._action("turtle.attackDown", *([side] if side else []))

    # -- inventory

    async def select(self, slot: int) -> bool:
        if not 1 <= slot <= SLOTS:
            raise ValueError(f"slot {slot} out of range 1..{SLOTS}")
        return bool(await self.call1("turtle.select", slot))

    async def get_selected_slot(self) -> int:
        slot = int(await self.call1("turtle.getSelectedSlot"))
        self.selected_slot = slot
        return slot

    async def get_item_count(self, slot: int | None = None) -> int:
        return int(await self.call1("turtle.getItemCount", *([slot] if slot else [])) or 0)

    async def get_item_space(self, slot: int | None = None) -> int:
        return int(await self.call1("turtle.getItemSpace", *([slot] if slot else [])) or 0)

    async def get_item_detail(self, slot: int | None = None, detailed: bool = False) -> ItemStack | None:
        s = slot if slot is not None else self.selected_slot
        return ItemStack.from_cc(await self.call1("turtle.getItemDetail", s, detailed))

    async def inventory(self, detailed: bool = False) -> list[ItemStack | None]:
        """All 16 slots in one round trip (`taas.inventory`)."""
        inv = parse_inventory(await self.call1("taas.inventory", detailed))
        self.inventory_stale = False
        return inv

    async def transfer_to(self, slot: int, count: int | None = None) -> bool:
        return bool(await self.call1("turtle.transferTo", slot, *([count] if count is not None else [])))

    async def drop(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.drop", *([count] if count is not None else []))

    async def drop_up(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.dropUp", *([count] if count is not None else []))

    async def drop_down(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.dropDown", *([count] if count is not None else []))

    async def suck(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.suck", *([count] if count is not None else []))

    async def suck_up(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.suckUp", *([count] if count is not None else []))

    async def suck_down(self, count: int | None = None) -> ActionResult:
        return await self._action("turtle.suckDown", *([count] if count is not None else []))

    async def refuel(self, count: int | None = None) -> ActionResult:
        result = await self._action("turtle.refuel", *([count] if count is not None else []))
        if result.ok:
            await self.get_fuel_level()
        return result

    async def get_fuel_level(self) -> Fuel:
        return await self.call1("turtle.getFuelLevel")

    async def get_fuel_limit(self) -> Fuel:
        return await self.call1("turtle.getFuelLimit")

    async def equip_left(self) -> ActionResult:
        return await self._action("turtle.equipLeft")

    async def equip_right(self) -> ActionResult:
        return await self._action("turtle.equipRight")

    async def get_equipped(self, side: Side) -> ItemStack | None:
        fn = "turtle.getEquippedLeft" if side == "left" else "turtle.getEquippedRight"
        stack = ItemStack.from_cc(await self.call1(fn))
        self.hooks.turtle_update(self.turtle_id, TurtleUpdate(equipment={side: stack.name if stack else None}))
        return stack

    async def craft(self, limit: int | None = None) -> ActionResult:
        """Crafts with the 3x3 grid of the turtle's inventory (needs a crafting table upgrade)."""
        return await self._action("turtle.craft", *([limit] if limit is not None else []))

    async def compare_to(self, slot: int) -> bool:
        return bool(await self.call1("turtle.compareTo", slot))

    async def sync(self) -> None:
        """Reads the full state (inventory, fuel, selected slot, equipment, peripherals) in one round trip and
        reports it to the fleet."""
        out = await self.run(
            [
                Call("taas.inventory", (False,)),
                Call("turtle.getFuelLevel"),
                Call("turtle.getFuelLimit"),
                Call("turtle.getSelectedSlot"),
                Call("turtle.getEquippedLeft"),
                Call("turtle.getEquippedRight"),
                Call("taas.peripherals"),
            ]
        )
        v = [vals[0] if vals else None for vals in out.values]
        left, right = ItemStack.from_cc(v[4]), ItemStack.from_cc(v[5])
        peripherals_raw = v[6]
        peripherals = (
            {str(k): str(t) for k, t in peripherals_raw.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            if isinstance(peripherals_raw, dict)
            else {}
        )
        if isinstance(v[3], int):
            self.selected_slot = v[3]
        self.inventory_stale = False
        self.hooks.turtle_update(
            self.turtle_id,
            TurtleUpdate(
                fuel_limit=v[2],
                selected_slot=self.selected_slot,
                equipment={"left": left.name if left else None, "right": right.name if right else None},
                peripherals=peripherals,
            ),
        )

    # -- pose

    async def gps_fix(self) -> Pose | None:
        """Re-fixes position and heading with GPS (firmware SPEC 11.6). None if there is no fix."""
        values = await self.call("taas.gps_fix")
        if values and isinstance(values[0], dict):
            return Pose.model_validate(values[0])
        return None

    # -- peripherals

    def peripheral(self, name: str) -> PeripheralProxy:
        return PeripheralProxy(self, name)

    async def peripherals(self) -> dict[str, str]:
        """Attached peripherals by name (side) → type."""
        value = await self.call1("taas.peripherals")
        if not isinstance(value, dict):
            return {}
        found = {str(k): str(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        self.hooks.turtle_update(self.turtle_id, TurtleUpdate(peripherals=found))
        return found

    async def wrap(self, name: str) -> Any:
        """The typed wrapper for the peripheral at `name` (from the plugins' peripheral types), or a plain proxy."""
        ptype = (await self.peripherals()).get(name)
        cls = self._peripheral_types().get(ptype) if ptype else None
        proxy = PeripheralProxy(self, name, ptype)
        return cls(proxy) if cls is not None else proxy

    async def find(self, ptype: str) -> Any | None:
        """The first attached peripheral of type `ptype`, wrapped, or None."""
        for name, t in sorted((await self.peripherals()).items()):
            if t == ptype:
                cls = self._peripheral_types().get(t)
                proxy = PeripheralProxy(self, name, t)
                return cls(proxy) if cls is not None else proxy
        return None

    # -- pipelining

    @contextlib.asynccontextmanager
    async def pipeline(self, max_steps: int = 8) -> AsyncGenerator[Pipeline]:
        """Groups actions into batches of up to `max_steps` (one round trip each on the real driver).

        Once an action fails, the rest are skipped. Results are in `pipeline.results` after the block.
        """
        p = Pipeline(self, max_steps)
        try:
            yield p
        finally:
            await p.flush()


class Pipeline:
    """Queued actions, sent as batches with `stop_on_false`. See `Driver.pipeline`."""

    def __init__(self, driver: Driver, max_steps: int) -> None:
        self.driver = driver
        self.max_steps = max(1, max_steps)
        self._queue: list[Call] = []
        self.results: list[ActionResult] = []
        self.failed = False

    @property
    def ok(self) -> bool:
        return not self.failed

    @property
    def first_failure(self) -> tuple[int, ActionResult] | None:
        for i, r in enumerate(self.results):
            if not r.ok:
                return i, r
        return None

    async def add(self, fn: str, *args: Any) -> None:
        if fn not in PIPELINE_SAFE:
            raise ValueError(f"{fn} can't be pipelined (it doesn't return true / false, reason)")
        if self.failed:
            self.results.append(SKIPPED)
            return
        self._queue.append(Call(fn, args))
        if len(self._queue) >= self.max_steps:
            await self.flush()

    async def flush(self) -> None:
        calls, self._queue = self._queue, []
        if not calls:
            return
        out = await self.driver.run(calls, stop_on_false=True)
        for values in out.values:
            r = ActionResult.of(values)
            self.results.append(r)
            if not r.ok:
                self.failed = True
        self.results.extend([SKIPPED] * (len(calls) - len(out.values)))

    async def forward(self) -> None:
        await self.add("turtle.forward")

    async def back(self) -> None:
        await self.add("turtle.back")

    async def up(self) -> None:
        await self.add("turtle.up")

    async def down(self) -> None:
        await self.add("turtle.down")

    async def turn_left(self) -> None:
        await self.add("turtle.turnLeft")

    async def turn_right(self) -> None:
        await self.add("turtle.turnRight")

    async def dig(self) -> None:
        await self.add("turtle.dig")

    async def dig_up(self) -> None:
        await self.add("turtle.digUp")

    async def dig_down(self) -> None:
        await self.add("turtle.digDown")

    async def place(self) -> None:
        await self.add("turtle.place")

    async def place_up(self) -> None:
        await self.add("turtle.placeUp")

    async def place_down(self) -> None:
        await self.add("turtle.placeDown")

    async def select(self, slot: int) -> None:
        await self.add("turtle.select", slot)


class PeripheralProxy:
    """A peripheral on the turtle, called through `peripheral.call` (works on both drivers)."""

    def __init__(self, driver: Driver, name: str, ptype: str | None = None) -> None:
        self.driver = driver
        self.name = name
        self.ptype = ptype

    async def call(self, method: str, *args: Any) -> list[Any]:
        """Calls a method and returns all its values. Raises `TurtleCommandFailed` if it throws."""
        return await self.driver.call("peripheral.call", self.name, method, *args)

    async def call1(self, method: str, *args: Any) -> Any:
        values = await self.call(method, *args)
        return values[0] if values else None

    async def type(self) -> str | None:
        return await self.driver.call1("peripheral.getType", self.name)

    async def methods(self) -> list[str]:
        value = await self.driver.call1("peripheral.getMethods", self.name)
        return [str(m) for m in value] if isinstance(value, list) else []  # pyright: ignore[reportUnknownVariableType]


class PeripheralWrapper:
    """Base class for typed peripheral wrappers registered by plugins (`register_peripheral_type`)."""

    TYPE: str = ""

    def __init__(self, proxy: PeripheralProxy) -> None:
        self.proxy = proxy

    @property
    def driver(self) -> Driver:
        return self.proxy.driver

    @staticmethod
    def unwrap(values: list[Any], what: str) -> Any:
        """AP convention: `value` or `nil, error`. Returns the value or raises `TurtleCommandFailed`."""
        if values and values[0] is not None:
            return values[0]
        reason = values[1] if len(values) > 1 else "no result"
        raise TurtleCommandFailed(f"{what} failed: {reason}", code="peripheral_error", details={"reason": reason})
