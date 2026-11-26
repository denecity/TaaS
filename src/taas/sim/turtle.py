"""A simulated turtle: every TurtleAPI call with CC-compatible results and failure strings (ARCHITECTURE 15.1).

`call(fn, args)` takes the same `Call` paths the drivers use (`turtle.forward`, `peripheral.call`, `taas.inventory`,
...) and returns CC's raw values, so the shared driver code interprets them exactly like the real turtle's.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from taas.core import Heading, Vec3
from taas.protocol import Fuel, Pose
from taas.sim import blocks
from taas.sim.world import SimWorld, Slots, Stack

TICK_MS = 50
DEFAULT_TICK_COSTS: dict[str, int] = {
    "move": 8,
    "turn": 8,
    "dig": 8,
    "place": 4,
    "inspect": 1,
    "detail": 1,
    "action": 1,
    "peripheral": 1,
    "round_trip": 2,
}

_COST_KIND: dict[str, str] = {
    **dict.fromkeys(("turtle.forward", "turtle.back", "turtle.up", "turtle.down"), "move"),
    **dict.fromkeys(("turtle.turnLeft", "turtle.turnRight"), "turn"),
    **dict.fromkeys(("turtle.dig", "turtle.digUp", "turtle.digDown"), "dig"),
    **dict.fromkeys(("turtle.place", "turtle.placeUp", "turtle.placeDown"), "place"),
    **dict.fromkeys(
        (
            "turtle.inspect",
            "turtle.inspectUp",
            "turtle.inspectDown",
            "turtle.detect",
            "turtle.detectUp",
            "turtle.detectDown",
            "turtle.compare",
            "turtle.compareUp",
            "turtle.compareDown",
        ),
        "inspect",
    ),
    **dict.fromkeys(("turtle.getItemDetail", "taas.inventory"), "detail"),
    **dict.fromkeys(
        (
            "turtle.drop",
            "turtle.dropUp",
            "turtle.dropDown",
            "turtle.suck",
            "turtle.suckUp",
            "turtle.suckDown",
            "turtle.refuel",
            "turtle.equipLeft",
            "turtle.equipRight",
            "turtle.craft",
            "turtle.attack",
            "turtle.attackUp",
            "turtle.attackDown",
            "turtle.transferTo",
        ),
        "action",
    ),
    "peripheral.call": "peripheral",
    "taas.gps_fix": "peripheral",
}

SLOTS = 16
DIRECTIONS = {"": "forward", "Up": "up", "Down": "down"}
TOOL_SUFFIXES = ("_pickaxe", "_axe", "_shovel", "_hoe", "_sword")
UPGRADES = frozenset(
    {
        "minecraft:crafting_table",
        "computercraft:wireless_modem_normal",
        "computercraft:wireless_modem_advanced",
        "computercraft:speaker",
        "advancedperipherals:geo_scanner",
        "advancedperipherals:chunk_controller",
        "advancedperipherals:end_automata_core",
        "advancedperipherals:environment_detector",
        "advancedperipherals:block_reader",
    }
)
UPGRADE_PERIPHERALS = {
    "computercraft:wireless_modem_normal": "modem",
    "computercraft:wireless_modem_advanced": "modem",
    "computercraft:speaker": "speaker",
    "minecraft:crafting_table": "workbench",
    "advancedperipherals:geo_scanner": "geo_scanner",
    "advancedperipherals:chunk_controller": "chunky",
    "advancedperipherals:end_automata_core": "end_automata",
    "advancedperipherals:environment_detector": "environment_detector",
    "advancedperipherals:block_reader": "block_reader",
}
GEO_FREE_RADIUS = 8
GEO_MAX_RADIUS = 16
GEO_EXTRA_COST = 0.17
GEO_COOLDOWN_MS = 2000
TURTLE_BLOCK = "computercraft:turtle_normal"
HEADING_NAMES = ("north", "east", "south", "west")


class SimLuaError(Exception):
    """A Lua error, as the real turtle would raise it (the driver reports `lua_error`)."""


def display_name(item: str) -> str:
    return blocks.DISPLAY_OVERRIDES.get(item) or item.split(":", 1)[-1].replace("_", " ").title()


def detail(stack: Stack, detailed: bool) -> dict[str, Any]:
    d: dict[str, Any] = {"name": stack.name, "count": stack.count}
    if detailed:
        d["displayName"] = display_name(stack.name)
        d["maxCount"] = blocks.stack_limit(stack.name)
        tags = blocks.tags_of(stack.name)
        d["tags"] = dict.fromkeys(tags, True)
    return d


def is_tool(item: str | None) -> bool:
    return item is not None and item.endswith(TOOL_SUFFIXES)


class SimTurtle:
    def __init__(
        self,
        world: SimWorld,
        turtle_id: int,
        pos: Vec3,
        heading: Heading = Heading.NORTH,
        *,
        fuel: Fuel = 1000,
        fuel_limit: int = 20000,
        label: str | None = None,
        equipment: Mapping[str, str | None] | None = None,
        clock_ms: Callable[[], int] = lambda: 0,
    ) -> None:
        if world.occupant(pos) is not None:
            raise ValueError(f"cell {pos} is taken by another turtle")
        self.world = world
        self.id = turtle_id
        self.pos = pos
        self.heading = Heading(heading)
        self.fuel: Fuel = fuel
        self.fuel_limit = fuel_limit
        self.label = label if label is not None else str(turtle_id)
        self.slots: Slots = [None] * SLOTS
        self.selected = 1
        self.equipment: dict[str, str | None] = {"left": None, "right": None, **(equipment or {})}
        self.moves_since_fix = 0
        self.pose_source = "server"
        self.fix_source = "server"
        self.clock_ms = clock_ms
        self._geo_ready_at = 0
        self.moves = 0
        world.turtles[turtle_id] = self

    def remove(self) -> None:
        self.world.turtles.pop(self.id, None)

    # -- state helpers

    def pose(self) -> Pose:
        return Pose(
            x=self.pos.x,
            y=self.pos.y,
            z=self.pos.z,
            heading=int(self.heading),  # pyright: ignore[reportArgumentType]
            source=self.pose_source,  # pyright: ignore[reportArgumentType]
            fix_source=self.fix_source,  # pyright: ignore[reportArgumentType]
            moves_since_fix=self.moves_since_fix,
            t=self.clock_ms(),
        )

    def give(self, name: str, count: int = 1, slot: int | None = None) -> int:
        """Puts items into the inventory (tests and scenarios). Returns how many didn't fit."""
        if slot is not None:
            cur = self.slots[slot - 1]
            if cur is None:
                self.slots[slot - 1] = Stack(name, min(count, blocks.stack_limit(name)))
                return count - min(count, blocks.stack_limit(name))
            if cur.name != name:
                return count
            n = min(count, blocks.stack_limit(name) - cur.count)
            cur.count += n
            return count - n
        return self._insert(Stack(name, count), start=1)

    def count_of(self, name: str) -> int:
        return sum(s.count for s in self.slots if s is not None and s.name == name)

    def cost_ticks(self, fn: str, costs: Mapping[str, int]) -> int:
        kind = _COST_KIND.get(fn)
        return costs.get(kind, DEFAULT_TICK_COSTS.get(kind, 0)) if kind else 0

    def _target(self, direction: str) -> Vec3:
        if direction == "up":
            return self.pos + Vec3(0, 1, 0)
        if direction == "down":
            return self.pos - Vec3(0, 1, 0)
        if direction == "back":
            return self.pos - self.heading.delta
        return self.pos + self.heading.delta

    def _face_of(self, direction: str) -> str:
        """The face of the target block a turtle acting in `direction` touches."""
        if direction == "up":
            return "down"
        if direction == "down":
            return "up"
        return HEADING_NAMES[(int(self.heading) + 2) % 4]

    def _insert(self, stack: Stack, start: int) -> int:
        """Stores items like CC (`InventoryUtil.storeItemsFromOffset`): one pass from `start`, wrapping, into each
        slot that is empty or holds the same item. Returns how many didn't fit."""
        limit = blocks.stack_limit(stack.name)
        left = stack.count
        for k in range(SLOTS):
            if not left:
                break
            i = (start - 1 + k) % SLOTS
            s = self.slots[i]
            if s is None:
                n = min(left, limit)
                self.slots[i] = Stack(stack.name, n)
                left -= n
            elif s.name == stack.name and s.count < limit:
                n = min(left, limit - s.count)
                s.count += n
                left -= n
        return left

    def _selected(self) -> Stack | None:
        return self.slots[self.selected - 1]

    def _take_selected(self, n: int) -> Stack | None:
        s = self._selected()
        if s is None:
            return None
        n = min(n, s.count)
        s.count -= n
        if s.count == 0:
            self.slots[self.selected - 1] = None
        return Stack(s.name, n)

    def _tool_for(self, block: str) -> str | None:
        """The equipped tool that can dig `block`, or a reason why none can."""
        tags = blocks.tags_of(block)
        tools = [t for t in (self.equipment["left"], self.equipment["right"]) if is_tool(t)]
        if not tools:
            return None
        for tool in tools:
            assert tool is not None
            if tool.endswith("_pickaxe"):
                return tool
            kind = tool.rsplit("_", 1)[-1]
            mineable = [t for t in tags if t.startswith("minecraft:mineable/")]
            if kind == "sword":
                if "leaves" in block or "cobweb" in block:
                    return tool
                continue
            if not mineable or f"minecraft:mineable/{kind}" in mineable:
                return tool
        return ""

    def _peripheral_names(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for side in ("left", "right"):
            item = self.equipment[side]
            if item in UPGRADE_PERIPHERALS:
                out[side] = UPGRADE_PERIPHERALS[item]
        sides = {
            "front": self._target("forward"),
            "back": self._target("back"),
            "top": self._target("up"),
            "bottom": self._target("down"),
        }
        for side, v in sides.items():
            if side not in out and (self.world.container(v) is not None or self.world.machine(v) is not None):
                name = self.world.name(v)
                out[side] = name or "inventory"
        return dict(sorted(out.items()))

    # -- dispatch

    def call(self, fn: str, args: tuple[Any, ...] = ()) -> list[Any]:
        """Runs one call. Returns CC's values; raises `SimLuaError` where CC would throw."""
        if fn.startswith("turtle."):
            name = fn[7:]
            m = re.fullmatch(r"(forward|back|up|down)", name)
            if m:
                return self._move(name)
            if name in {"turnLeft", "turnRight"}:
                self.heading = self.heading.left() if name == "turnLeft" else self.heading.right()
                self.moves_since_fix += 1  # the firmware counts turns too (SPEC 11.2, test 20)
                self.pose_source = "dead_reckoning"
                return [True]
            for prefix in ("dig", "place", "detect", "inspect", "compare", "attack", "drop", "suck"):
                if name.startswith(prefix) and name[len(prefix) :] in DIRECTIONS:
                    direction = DIRECTIONS[name[len(prefix) :]]
                    handler: Callable[[str, tuple[Any, ...]], list[Any]] = getattr(self, f"_{prefix}")
                    return handler(direction, args)
            method: Callable[..., list[Any]] | None = getattr(self, f"_t_{name}", None)
            if method is None:
                raise SimLuaError(f"attempt to call field '{name}' (a nil value)")
            return method(*args)
        if fn.startswith("peripheral."):
            return self._peripheral(fn[11:], args)
        if fn == "taas.inventory":
            detailed = bool(args[0]) if args else True
            return [[detail(s, detailed) if s is not None else None for s in self.slots]]
        if fn == "taas.peripherals":
            return [self._peripheral_names()]
        if fn == "taas.gps_fix":
            if not self.world.gps:
                return [None, "no GPS fix"]
            self.moves_since_fix = 0
            self.pose_source = self.fix_source = "gps"
            return [self.pose().model_dump()]
        if fn == "taas.pose":
            return [self.pose().model_dump()]
        if fn == "os.getComputerLabel":
            return [self.label]
        if fn == "os.setComputerLabel":
            self.label = str(args[0]) if args and args[0] is not None else str(self.id)
            return []
        if fn == "os.getComputerID":
            return [self.id]
        raise SimLuaError(f"attempt to call field '{fn}' (a nil value)")

    # -- movement

    def _move(self, direction: str) -> list[Any]:
        if self.fuel != "unlimited" and self.fuel < 1:
            return [False, "Out of fuel"]
        target = self._target(direction)
        if target.y > self.world.max_y:
            return [False, "Too high to move"]
        if target.y < self.world.min_y:
            return [False, "Too low to move"]
        if self.world.blocked(target):
            return [False, "Movement obstructed"]
        old = self.pos
        self.pos = target
        if self.fuel != "unlimited":
            self.fuel -= 1
        self.moves += 1
        self.moves_since_fix += 1
        self.pose_source = "dead_reckoning"
        self.world.settle(old)
        return [True]

    # -- world interaction

    def _dig(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        target = self._target(direction)
        if self.world.occupant(target) is not None:
            return [False, "Cannot break block with this tool"]
        name = self.world.name(target)
        if not blocks.is_solid(name):
            return [False, "Nothing to dig here"]
        assert name is not None
        if name in blocks.UNBREAKABLE:
            return [False, "Cannot break unbreakable block"]
        tool = self._tool_for(name)
        if tool is None:
            return [False, "No tool to dig with"]
        if tool == "":
            return [False, "Cannot break block with this tool"]
        contents = self.world.container(target)
        self.world.set(target, None)
        drop, n = blocks.drop_of(name)
        if drop is not None and n > 0:
            rest = self._insert(Stack(drop, n), start=self.selected)
            self.world.spill(self.pos, Stack(drop, rest))
        for s in contents or []:
            if s is not None:
                self.world.spill(target, s)
        self.world.settle(target)
        return [True]

    def _place(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        s = self._selected()
        if s is None:
            return [False, "No items to place"]
        block = blocks.block_for_item(s.name)
        if block is None:
            return [False, "Cannot place item here"]
        target = self._target(direction)
        if self.world.blocked(target):
            return [False, "Cannot place block here"]
        state = blocks.placed_state(block, HEADING_NAMES[int(self.heading)], direction)
        self._take_selected(1)
        if s.name in blocks.REFUEL_LEAVES:  # buckets leave the empty bucket
            self._insert(Stack(blocks.REFUEL_LEAVES[s.name], 1), start=self.selected)
        self.world.set(target, block, state)
        if blocks.is_falling(block):
            below = target - Vec3(0, 1, 0)
            if not self.world.blocked(below):
                self.world.set(target, None)
                self.world.set(below, block, state)
                self.world.settle(below)
        return [True]

    def _detect(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        return [self.world.blocked(self._target(direction))]

    def _inspect(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        target = self._target(direction)
        other = self.world.occupant(target)
        if other is not None:
            facing = HEADING_NAMES[int(other.heading)]
            return [True, {"name": TURTLE_BLOCK, "state": {"facing": facing}, "tags": {}}]
        b = self.world.get(target)
        if blocks.is_air(b.name):
            return [False, "No block to inspect"]
        assert b.name is not None
        state: dict[str, Any] = dict(b.state)
        if blocks.is_liquid(b.name):
            state.setdefault("level", 0)
        return [True, {"name": b.name, "state": state, "tags": dict.fromkeys(blocks.tags_of(b.name), True)}]

    def _compare(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        s = self._selected()
        name = self.world.name(self._target(direction))
        if s is None:
            return [blocks.is_air(name)]
        return [blocks.block_for_item(s.name) == name]

    def _attack(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        return [False, "Nothing to attack here"]

    def _drop(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        count = int(args[0]) if args and args[0] is not None else 64
        s = self._selected()
        if s is None:
            return [False, "No items to drop"]
        target = self._target(direction)
        machine = self.world.machine(target)
        if machine is not None:
            moved = machine.insert(self._face_of(direction), Stack(s.name, min(count, s.count)), self.clock_ms())
            if moved == 0:
                return [False, "No space for items"]
            self._take_selected(moved)
            return [True]
        inv = self.world.container(target)
        if inv is None:
            taken = self._take_selected(count)
            assert taken is not None
            self.world.spill(target, taken)
            return [True]
        stack = Stack(s.name, min(count, s.count))
        moved = _insert_into(inv, stack)
        if moved == 0:
            return [False, "No space for items"]
        self._take_selected(moved)
        return [True]

    def _suck(self, direction: str, args: tuple[Any, ...]) -> list[Any]:
        count = int(args[0]) if args and args[0] is not None else 64
        target = self._target(direction)
        machine = self.world.machine(target)
        if machine is not None:
            got = machine.extract(self._face_of(direction), count, self.clock_ms())
            if got is None:
                return [False, "No items to take"]
            rest = self._insert(got, start=self.selected)
            if rest:
                machine.insert(self._face_of(direction), Stack(got.name, rest), self.clock_ms())
            return [True]
        inv = self.world.container(target)
        if inv is None:
            got = self.world.take_ground(target, count)
            if got is None:
                return [False, "No items to take"]
            rest = self._insert(got, start=self.selected)
            self.world.spill(target, Stack(got.name, rest))
            return [True]
        for i, s in enumerate(inv):
            if s is None:
                continue
            n = min(count, s.count)
            rest = self._insert(Stack(s.name, n), start=self.selected)
            moved = n - rest
            if moved == 0:
                return [False, "No space for items"]
            s.count -= moved
            if s.count == 0:
                inv[i] = None
            return [True]
        return [False, "No items to take"]

    # -- inventory (turtle.* functions without a direction)

    def _slot_arg(self, slot: Any, required: bool = True) -> int:
        if slot is None and not required:
            return self.selected
        if not isinstance(slot, int | float) or not 1 <= int(slot) <= SLOTS:
            raise SimLuaError("bad argument #1 (Slot out of range)")
        return int(slot)

    def _t_select(self, slot: Any = None) -> list[Any]:
        self.selected = self._slot_arg(slot)
        return [True]

    def _t_getSelectedSlot(self) -> list[Any]:
        return [self.selected]

    def _t_getItemCount(self, slot: Any = None) -> list[Any]:
        s = self.slots[self._slot_arg(slot, required=False) - 1]
        return [s.count if s else 0]

    def _t_getItemSpace(self, slot: Any = None) -> list[Any]:
        s = self.slots[self._slot_arg(slot, required=False) - 1]
        return [blocks.stack_limit(s.name) - s.count if s else 64]

    def _t_getItemDetail(self, slot: Any = None, detailed: Any = False) -> list[Any]:
        s = self.slots[self._slot_arg(slot, required=False) - 1]
        return [detail(s, bool(detailed)) if s else None]

    def _t_transferTo(self, slot: Any, count: Any = None) -> list[Any]:
        to = self._slot_arg(slot)
        src = self._selected()
        if src is None:
            return [False]
        n = src.count if count is None else min(int(count), src.count)
        dst = self.slots[to - 1]
        if dst is not None and dst.name != src.name:
            return [False]
        if to == self.selected:
            return [True]
        if dst is None:
            dst = Stack(src.name, 0)
            self.slots[to - 1] = dst
        n = min(n, blocks.stack_limit(src.name) - dst.count)
        dst.count += n
        self._take_selected(n)
        if dst.count == 0:
            self.slots[to - 1] = None
        return [True]

    def _t_compareTo(self, slot: Any) -> list[Any]:
        other = self.slots[self._slot_arg(slot) - 1]
        s = self._selected()
        return [(s.name if s else None) == (other.name if other else None)]

    def _t_refuel(self, count: Any = None) -> list[Any]:
        s = self._selected()
        if s is None:
            return [False, "No items to combust"]
        value = blocks.fuel_value(s.name)
        if value == 0:
            return [False, "Items not combustible"]
        n = s.count if count is None else min(int(count), s.count)
        if self.fuel == "unlimited" or n == 0:
            return [True]
        if self.fuel >= self.fuel_limit:
            return [False, "Fuel limit reached"] if n else [True]
        name = s.name
        self._take_selected(n)
        self.fuel = min(self.fuel_limit, self.fuel + n * value)
        if name in blocks.REFUEL_LEAVES:
            self._insert(Stack(blocks.REFUEL_LEAVES[name], n), start=self.selected)
        return [True]

    def _t_getFuelLevel(self) -> list[Any]:
        return [self.fuel]

    def _t_getFuelLimit(self) -> list[Any]:
        return ["unlimited" if self.fuel == "unlimited" else self.fuel_limit]

    def _equip(self, side: str) -> list[Any]:
        s = self._selected()
        if s is not None and not (is_tool(s.name) or s.name in UPGRADES):
            return [False, "Not a valid upgrade"]
        old = self.equipment[side]
        self.equipment[side] = s.name if s is not None else None
        if s is not None:
            self._take_selected(1)
        if old is not None:
            rest = self._insert(Stack(old, 1), start=self.selected)
            self.world.spill(self.pos, Stack(old, rest))
        return [True]

    def _t_equipLeft(self) -> list[Any]:
        return self._equip("left")

    def _t_equipRight(self) -> list[Any]:
        return self._equip("right")

    def _t_getEquippedLeft(self) -> list[Any]:
        n = self.equipment["left"]
        return [{"name": n, "count": 1} if n else None]

    def _t_getEquippedRight(self) -> list[Any]:
        n = self.equipment["right"]
        return [{"name": n, "count": 1} if n else None]

    def _t_craft(self, limit: Any = 64) -> list[Any]:
        if "minecraft:crafting_table" not in self.equipment.values():
            raise SimLuaError("attempt to call field 'craft' (a nil value)")
        grid_slots = (1, 2, 3, 5, 6, 7, 9, 10, 11)
        others = [i for i in range(1, SLOTS + 1) if i not in grid_slots]
        if any(self.slots[i - 1] is not None for i in others):
            return [False, "No matching recipes"]
        grid = [self.slots[i - 1].copy() if self.slots[i - 1] else None for i in grid_slots]  # pyright: ignore[reportOptionalMemberAccess]
        result = self.world.crafter.craft(grid, int(limit if limit is not None else 64))
        if isinstance(result, str):
            return [False, result]
        out, after = result
        if out.count == 0:
            return [True]
        for i, s in zip(grid_slots, after, strict=True):
            self.slots[i - 1] = s
        rest = self._insert(out, start=self.selected)
        self.world.spill(self.pos, Stack(out.name, rest))
        return [True]

    # -- peripherals

    def _peripheral(self, fn: str, args: tuple[Any, ...]) -> list[Any]:
        names = self._peripheral_names()
        if fn == "getNames":
            return [list(names)]
        name = str(args[0]) if args else ""
        ptype = names.get(name)
        if fn == "isPresent":
            return [ptype is not None]
        if fn == "getType":
            return [ptype] if ptype else [None]
        if ptype is None:
            if fn == "getMethods":
                return [None]
            raise SimLuaError(f"No peripheral attached to {name!r}")
        methods = self._methods(name, ptype)
        if fn == "getMethods":
            return [sorted(methods)]
        if fn == "call":
            method = str(args[1]) if len(args) > 1 else ""
            impl = methods.get(method)
            if impl is None:
                raise SimLuaError(f"No such method {method}")
            return impl(*args[2:])
        raise SimLuaError(f"attempt to call field '{fn}' (a nil value)")

    def _methods(self, name: str, ptype: str) -> dict[str, Callable[..., list[Any]]]:
        if ptype == "geo_scanner":
            return {
                "scanBlocks": self._geo_scan,
                "getFuelLevel": lambda: [self.fuel],
                "getMaxFuelLevel": lambda: [self.fuel_limit],
                "cost": lambda r: [self._geo_cost(int(r))],
                "chunkAnalyze": self._chunk_analyze,
            }
        if ptype == "modem":
            return {"isWireless": lambda: [True], "getNamesRemote": lambda: [[]]}
        side_cells = {
            "front": self._target("forward"),
            "back": self._target("back"),
            "top": self._target("up"),
            "bottom": self._target("down"),
        }
        cell = side_cells.get(name)
        machine = self.world.machine(cell) if cell is not None else None
        if machine is not None:
            m = machine

            def mlist() -> list[Any]:
                return [
                    {i + 1: {"name": s.name, "count": s.count} for i, s in enumerate(m.slots(self.clock_ms())) if s}
                ]

            return {
                "size": lambda: [len(m.slots(self.clock_ms()))],
                "list": mlist,
                "getItemLimit": lambda slot: [64],
            }
        inv = self.world.container(cell) if cell is not None else None
        if inv is not None:
            return {
                "size": lambda: [len(inv)],
                "list": lambda: [{i + 1: {"name": s.name, "count": s.count} for i, s in enumerate(inv) if s}],
                "getItemDetail": lambda slot: [detail(inv[int(slot) - 1], True) if inv[int(slot) - 1] else None],  # pyright: ignore[reportArgumentType]
                "getItemLimit": lambda slot: [64],
                "pushItems": lambda to, src, limit=None, dst=None: self._push_items(
                    inv, side_cells, to, src, limit=limit, dst=dst
                ),
            }
        return {}

    def _push_items(
        self, inv: Slots, side_cells: dict[str, Vec3], to: Any, src: Any, *, limit: Any, dst: Any
    ) -> list[Any]:
        """The generic inventory `pushItems` between inventories this turtle sees (itself included)."""
        cell = side_cells.get(str(to))
        target = self.world.container(cell) if cell is not None else None
        if target is None:
            raise SimLuaError(f"Target '{to}' does not exist")
        i = int(src) - 1
        if not 0 <= i < len(inv):
            raise SimLuaError("From slot out of range")
        s = inv[i]
        if s is None:
            return [0]
        n = min(s.count, int(limit) if limit is not None else 64)
        if dst is None:
            moved = _insert_into(target, Stack(s.name, n))
        else:
            j = int(dst) - 1
            if not 0 <= j < len(target):
                raise SimLuaError("To slot out of range")
            cur = target[j]
            if target is inv and i == j:
                return [0]
            if cur is None:
                moved = n
                target[j] = Stack(s.name, n)
            elif cur.name == s.name:
                moved = min(n, blocks.stack_limit(s.name) - cur.count)
                cur.count += moved
            else:
                moved = 0
        s.count -= moved
        if s.count == 0:
            inv[i] = None
        return [moved]

    def _geo_cost(self, radius: int) -> int:
        if radius <= GEO_FREE_RADIUS:
            return 0
        return int((radius - GEO_FREE_RADIUS) ** 2 * GEO_EXTRA_COST * 100) // 100 + 1

    def _geo_scan(self, radius: Any = 8) -> list[Any]:
        r = int(radius)
        now = self.clock_ms()
        if r > GEO_MAX_RADIUS or r < 1:
            return [None, "Radius exceeds max value"]
        if now < self._geo_ready_at:
            return [None, f"scanBlocks is on cooldown for {self._geo_ready_at - now} ms"]
        cost = self._geo_cost(r)
        if cost and self.fuel != "unlimited":
            if self.fuel < cost:
                return [None, f"not enough fuel, {cost} needed"]
            self.fuel -= cost
        self._geo_ready_at = now + GEO_COOLDOWN_MS
        out: list[dict[str, Any]] = []
        for dy in range(-r, r + 1):
            for dz in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    v = self.pos + Vec3(dx, dy, dz)
                    b = self.world.get(v)
                    if blocks.is_air(b.name) or (dx, dy, dz) == (0, 0, 0):
                        continue
                    assert b.name is not None
                    out.append(
                        {
                            "name": b.name,
                            "x": dx,
                            "y": dy,
                            "z": dz,
                            "tags": blocks.tags_of(b.name),
                            "state": dict(b.state),
                        }
                    )
        return [out]

    def _chunk_analyze(self, *args: Any) -> list[Any]:
        cx, cz = self.pos.x >> 4, self.pos.z >> 4
        counts: dict[str, int] = {}
        for y in range(self.world.min_y, self.pos.y + 1):
            for z in range(cz * 16, cz * 16 + 16):
                for x in range(cx * 16, cx * 16 + 16):
                    n = self.world.name(Vec3(x, y, z))
                    if n is not None and "c:ores" in blocks.tags_of(n):
                        counts[n] = counts.get(n, 0) + 1
        return [counts]


def _insert_into(inv: Slots, stack: Stack) -> int:
    """Inserts into a container; returns how many went in."""
    limit = blocks.stack_limit(stack.name)
    left = stack.count
    for s in inv:
        if left and s is not None and s.name == stack.name and s.count < limit:
            n = min(left, limit - s.count)
            s.count += n
            left -= n
    for i, s in enumerate(inv):
        if left and s is None:
            n = min(left, limit)
            inv[i] = Stack(stack.name, n)
            left -= n
    return stack.count - left
