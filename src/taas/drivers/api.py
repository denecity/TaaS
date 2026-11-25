"""Driver result types, the `Call` that every driver executes, and the hooks drivers report to (ARCHITECTURE 8.3)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Protocol

from taas.core import TaasModel
from taas.fleet import ItemStack, TurtleUpdate
from taas.protocol import Pose, lua_literal
from taas.world import BlockObservation, GeoScan, ItemObservation


class ActionResult(TaasModel):
    """The outcome of a turtle action: `ok`, and CC's failure reason when it failed."""

    ok: bool
    reason: str | None = None

    def __bool__(self) -> bool:
        return self.ok

    @staticmethod
    def of(values: Sequence[Any]) -> ActionResult:
        """From CC's `true` / `false, reason` return values."""
        ok = bool(values[0]) if values else False
        reason = values[1] if not ok and len(values) > 1 and isinstance(values[1], str) else None
        return ActionResult(ok=ok, reason=reason)


SKIPPED = ActionResult(ok=False, reason="skipped: an earlier pipeline step failed")


class BlockInfo(TaasModel):
    """A block as `turtle.inspect` reports it."""

    name: str
    state: dict[str, Any] = {}
    tags: list[str] = []

    @staticmethod
    def from_cc(data: Any) -> BlockInfo | None:
        if not isinstance(data, dict) or "name" not in data:
            return None
        d: dict[str, Any] = data  # pyright: ignore[reportUnknownVariableType]
        state_raw = d.get("state")
        state: dict[str, Any] = dict(state_raw) if isinstance(state_raw, dict) else {}  # pyright: ignore[reportUnknownArgumentType]
        tags_raw = d.get("tags")
        tags = sorted(str(k) for k in tags_raw) if isinstance(tags_raw, dict) else []  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return BlockInfo(name=str(d["name"]), state=state, tags=tags)

    def state_strings(self) -> dict[str, str]:
        return {k: _state_str(v) for k, v in self.state.items()}


def _state_str(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class InspectResult(TaasModel):
    ok: bool
    block: BlockInfo | None = None
    reason: str | None = None

    def __bool__(self) -> bool:
        return self.ok


class Call(NamedTuple):
    """One driver operation: a CC function (by its Lua path) and its arguments.

    Both drivers run the same calls and return CC's raw values, so the interpretation (results, observations)
    is shared. A few virtual calls (`taas.peripherals`) have no single Lua function; the real driver expands
    them to a small chunk.
    """

    fn: str
    args: tuple[Any, ...] = ()

    def lua(self) -> str:
        template = VIRTUAL_CALLS.get(self.fn)
        if template is not None:
            return template
        return f"{self.fn}({','.join(lua_literal(a) for a in self.args)})"


VIRTUAL_CALLS: dict[str, str] = {
    "taas.peripherals": (
        "local t = {} for _, n in ipairs(peripheral.getNames()) do t[n] = peripheral.getType(n) end return t"
    ),
}


@dataclass
class RunOutcome:
    """What a driver run returned: the values of every call that ran, and the pose afterwards."""

    values: list[list[Any]]
    pose: Pose | None
    error: str | None = None
    """Set when a call raised a Lua error; it was call number `len(values)` (0-based)."""
    ms: int = 0


class DriverHooks(Protocol):
    """Where drivers report what they learn. Wired in `app` to the world model, the registry and the fleet."""

    def observe(self, observations: Sequence[BlockObservation]) -> None: ...

    def observe_scan(self, scan: GeoScan) -> None: ...

    def observe_items(self, items: Sequence[ItemObservation]) -> None: ...

    def turtle_update(self, turtle_id: int, update: TurtleUpdate) -> None: ...


class NullHooks:
    """Hooks that discard everything (unit tests without a world model)."""

    def observe(self, observations: Sequence[BlockObservation]) -> None:
        pass

    def observe_scan(self, scan: GeoScan) -> None:
        pass

    def observe_items(self, items: Sequence[ItemObservation]) -> None:
        pass

    def turtle_update(self, turtle_id: int, update: TurtleUpdate) -> None:
        pass


@dataclass
class RecordingHooks:
    """Hooks that keep everything (tests)."""

    observations: list[BlockObservation] = field(default_factory=list)
    scans: list[GeoScan] = field(default_factory=list)
    items: list[ItemObservation] = field(default_factory=list)
    updates: list[tuple[int, TurtleUpdate]] = field(default_factory=list)

    def observe(self, observations: Sequence[BlockObservation]) -> None:
        self.observations.extend(observations)

    def observe_scan(self, scan: GeoScan) -> None:
        self.scans.append(scan)

    def observe_items(self, items: Sequence[ItemObservation]) -> None:
        self.items.extend(items)

    def turtle_update(self, turtle_id: int, update: TurtleUpdate) -> None:
        self.updates.append((turtle_id, update))


def item_observation(stack: ItemStack) -> ItemObservation:
    return ItemObservation(
        name=stack.name, display_name=stack.display_name, tags=tuple(stack.tags), max_count=stack.max_count
    )
