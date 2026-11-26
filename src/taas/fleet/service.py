"""FleetService: turtle records, capabilities and health (ARCHITECTURE 5.2, 10.2).

It mirrors what the gateway reports (connections, pose, heartbeats, inventory events) and what drivers learn
(`apply`), derives capabilities through the plugins' capability probes, computes health flags and persists the
records.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from taas.core import Bus, Clock, Conflict, Envelope, NotFound, TaasModel, TurtleOffline
from taas.db import Repositories
from taas.fleet.models import (
    SLOTS,
    HealthFlag,
    HealthKind,
    HealthThresholds,
    ItemStack,
    TurtleRecord,
    TurtleStatus,
    parse_inventory,
)
from taas.gateway import (
    GatewayService,
    TurtleConnected,
    TurtleDisconnected,
    TurtleEvents,
    TurtleHeartbeat,
    TurtlePose,
)
from taas.protocol import FIRMWARE_VERSION, Fuel, Pose

log = logging.getLogger("taas.fleet")

FLUSH_S = 2.0
HEALTH_TICK_S = 5.0
INVENTORY_REFRESH_DEBOUNCE_S = 1.0

CapabilityProbe = Callable[[Mapping[str, str | None], Mapping[str, str]], Iterable[str]]
"""`probe(equipment, peripherals) -> capabilities`. Equipment maps `left`/`right` to an item name (or None);
peripherals map a peripheral name (side) to its type."""

REFRESH_LUA = """
local p = {}
for _, n in ipairs(peripheral.getNames()) do p[n] = peripheral.getType(n) end
local function equipped(f)
  if not f then return nil end
  local ok, v = pcall(f)
  if ok and type(v) == "table" then return v.name end
  return nil
end
return {
  inventory = taas.inventory(false),
  fuel = turtle.getFuelLevel(),
  fuel_limit = turtle.getFuelLimit(),
  selected = turtle.getSelectedSlot(),
  left = equipped(turtle.getEquippedLeft),
  right = equipped(turtle.getEquippedRight),
  peripherals = p,
  label = os.getComputerLabel(),
}
"""


class _Unset:
    pass


UNSET: Any = _Unset()


@dataclass
class TurtleUpdate:
    """A partial update from a driver. Fields left `UNSET` are unchanged."""

    pose: Pose | None = UNSET
    fuel: Fuel | None = UNSET
    fuel_limit: Fuel | None = UNSET
    inventory: list[ItemStack | None] = UNSET
    slots: dict[int, ItemStack | None] = field(default_factory=dict)
    selected_slot: int = UNSET
    equipment: dict[str, str | None] = UNSET
    peripherals: dict[str, str] = UNSET
    label: str | None = UNSET


class TurtleHealth(TaasModel):
    turtle_id: int
    health: list[HealthFlag]


class TurtleRemoved(TaasModel):
    turtle_id: int


FLEET_TOPICS: dict[str, type[BaseModel]] = {
    "turtle.updated": TurtleRecord,
    "turtle.health": TurtleHealth,
    "turtle.removed": TurtleRemoved,
}


def _set(v: Any) -> bool:
    return not isinstance(v, _Unset)


class FleetService:
    """The fleet: one `TurtleRecord` per turtle that ever connected."""

    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        repos: Repositories | None = None,
        gateway: GatewayService | None = None,
        *,
        probes: Callable[[], Sequence[CapabilityProbe]] = lambda: (),
        thresholds: Callable[[str | None], HealthThresholds] = lambda _swarm: HealthThresholds(),
        expected_firmware: str = FIRMWARE_VERSION,
    ) -> None:
        self.clock = clock
        self.bus = bus
        bus.register_topics(FLEET_TOPICS)
        self.repos = repos
        self.gateway = gateway
        self._probes = probes
        self._thresholds = thresholds
        self.expected_firmware = expected_firmware
        self.records: dict[int, TurtleRecord] = {}
        self._manual_flags: dict[int, dict[HealthKind, HealthFlag]] = {}
        self._dirty: set[int] = set()
        self._unsubscribe: list[Callable[[], None]] = []
        self._tasks: set[asyncio.Task[Any]] = set()
        self._refresh_due: dict[int, asyncio.Task[Any]] = {}
        self._loop_task: asyncio.Task[None] | None = None

    # -- lifecycle

    async def start(self) -> None:
        if self.repos is not None:
            for doc in await self.repos.turtles.all():
                rec = TurtleRecord.load(doc)
                rec.online = False
                rec.status = "offline"
                self.records[rec.id] = rec
                self._recompute(rec, publish=False)
        for topic, handler in (
            ("turtle.connected", self._on_connected),
            ("turtle.disconnected", self._on_disconnected),
            ("turtle.pose", self._on_pose),
            ("turtle.heartbeat", self._on_heartbeat),
            ("turtle.events", self._on_events),
        ):
            self._unsubscribe.append(self.bus.subscribe_callback(topic, handler))
        self._loop_task = asyncio.get_running_loop().create_task(self._loop(), name="fleet")

    async def stop(self) -> None:
        for unsub in self._unsubscribe:
            unsub()
        self._unsubscribe.clear()
        tasks = [t for t in (self._loop_task, *self._tasks) if t is not None]
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._loop_task = None
        await self.flush()

    async def _loop(self) -> None:
        elapsed = 0.0
        while True:
            await self.clock.sleep(FLUSH_S)
            elapsed += FLUSH_S
            if elapsed >= HEALTH_TICK_S:
                elapsed = 0.0
                for rec in self.records.values():
                    self._recompute(rec)
            await self.flush()

    async def flush(self) -> None:
        """Writes changed records to the database."""
        if self.repos is None or not self._dirty:
            return
        dirty, self._dirty = self._dirty, set()
        now = self.clock.now_ms()
        try:
            async with self.repos.db.transaction() as tx:
                for tid in sorted(dirty):
                    rec = self.records.get(tid)
                    if rec is not None:
                        await self.repos.turtles.put(tid, rec.dump(), t=now, tx=tx, swarm_id=rec.swarm_id)
        except Exception:
            self._dirty |= dirty
            log.exception("saving turtle records failed")

    async def forget(self, turtle_id: int) -> None:
        """Removes an offline turtle's record (a retired turtle, or a stopped simulated one)."""
        self.get(turtle_id)
        if self.gateway is not None and turtle_id in self.gateway.online_ids():
            raise Conflict(f"turtle {turtle_id} is connected", details={"turtle_id": turtle_id})
        del self.records[turtle_id]
        self._dirty.discard(turtle_id)
        if self.repos is not None:
            await self.repos.turtles.delete(turtle_id)
        self.bus.publish("turtle.removed", TurtleRemoved(turtle_id=turtle_id))

    # -- queries

    def get(self, turtle_id: int) -> TurtleRecord:
        rec = self.records.get(turtle_id)
        if rec is None:
            raise NotFound(f"turtle {turtle_id} is unknown", details={"turtle_id": turtle_id})
        return rec

    def find(self, turtle_id: int) -> TurtleRecord | None:
        return self.records.get(turtle_id)

    def all(self) -> list[TurtleRecord]:
        return [self.records[k] for k in sorted(self.records)]

    def in_swarm(self, swarm_id: str) -> list[TurtleRecord]:
        return [r for r in self.all() if r.swarm_id == swarm_id]

    def online_count(self) -> int:
        return sum(1 for r in self.records.values() if r.online)

    def ensure(self, turtle_id: int) -> TurtleRecord:
        rec = self.records.get(turtle_id)
        if rec is None:
            now = self.clock.now_ms()
            rec = self.records[turtle_id] = TurtleRecord(id=turtle_id, first_seen=now, last_progress=now)
            self._dirty.add(turtle_id)
        return rec

    # -- changes

    def apply(self, turtle_id: int, update: TurtleUpdate) -> TurtleRecord:
        """Merges a driver's update into the record."""
        rec = self.ensure(turtle_id)
        caps_changed = False
        if _set(update.pose):
            rec.pose = update.pose
        if _set(update.fuel):
            rec.fuel = update.fuel
        if _set(update.fuel_limit):
            rec.fuel_limit = update.fuel_limit
        if _set(update.inventory):
            inv = list(update.inventory)[:SLOTS]
            rec.inventory = inv + [None] * (SLOTS - len(inv))
        for slot, stack in update.slots.items():
            if 1 <= slot <= SLOTS:
                rec.inventory[slot - 1] = stack
        if _set(update.selected_slot):
            rec.selected_slot = update.selected_slot
        if _set(update.equipment):
            rec.equipment = {**rec.equipment, **update.equipment}
            caps_changed = True
        if _set(update.peripherals):
            rec.peripherals = dict(update.peripherals)
            caps_changed = True
        if _set(update.label):
            rec.label = update.label
        if caps_changed:
            rec.capabilities = self._capabilities(rec)
        self._changed(rec)
        return rec

    def set_swarm(self, turtle_id: int, swarm_id: str | None) -> TurtleRecord:
        rec = self.get(turtle_id)
        rec.swarm_id = swarm_id
        self._changed(rec)
        return rec

    def set_status(self, turtle_id: int, status: TurtleStatus, task_id: str | None = None) -> TurtleRecord:
        rec = self.get(turtle_id)
        if not rec.online and status != "offline":
            status = "offline"
        rec.status = status
        rec.current_task_id = task_id
        rec.last_progress = self.clock.now_ms()
        self._changed(rec)
        return rec

    def set_online(
        self,
        turtle_id: int,
        online: bool,
        *,
        pose: Pose | None = None,
        label: str | None = None,
        dim: str | None = None,
    ) -> TurtleRecord:
        """Marks a turtle online or offline without a gateway connection (simulated turtles)."""
        rec = self.ensure(turtle_id)
        rec.online = online
        if dim is not None:
            rec.dim = dim
        if pose is not None:
            rec.pose = pose
        if label is not None:
            rec.label = label
        if online:
            rec.last_seen = self.clock.now_ms()
            rec.firmware = rec.firmware or self.expected_firmware
            if rec.status == "offline":
                rec.status = "idle"
        else:
            rec.status = "offline"
        self._changed(rec)
        return rec

    def note_progress(self, turtle_id: int) -> None:
        """A skill made progress (resets the `stuck` timer)."""
        rec = self.records.get(turtle_id)
        if rec is not None:
            rec.last_progress = self.clock.now_ms()
            if rec.has_flag("stuck"):
                self._recompute(rec)

    def flag(self, turtle_id: int, kind: HealthKind, message: str) -> None:
        """Raises a flag that only an explicit `clear_flag` removes (e.g. `pose_mismatch`)."""
        flags = self._manual_flags.setdefault(turtle_id, {})
        if kind not in flags:
            flags[kind] = HealthFlag(kind=kind, message=message, since=self.clock.now_ms())
            self._recompute(self.ensure(turtle_id))

    def clear_flag(self, turtle_id: int, kind: HealthKind) -> None:
        flags = self._manual_flags.get(turtle_id, {})
        if flags.pop(kind, None) is not None:
            self._recompute(self.ensure(turtle_id))

    def _changed(self, rec: TurtleRecord) -> None:
        self._dirty.add(rec.id)
        self._recompute(rec, force_publish=True)

    def _capabilities(self, rec: TurtleRecord) -> list[str]:
        caps: set[str] = set()
        for probe in self._probes():
            try:
                caps.update(probe(rec.equipment, rec.peripherals))
            except Exception:
                log.exception("capability probe %r failed", probe)
        return sorted(caps)

    def _recompute(self, rec: TurtleRecord, *, publish: bool = True, force_publish: bool = False) -> None:
        now = self.clock.now_ms()
        th = self._thresholds(rec.swarm_id)
        found: dict[HealthKind, str] = {}
        if not rec.online:
            found["offline"] = "not connected"
        if isinstance(rec.fuel, int) and rec.fuel < th.low_fuel:
            found["low_fuel"] = f"fuel {rec.fuel} < {th.low_fuel}"
        if rec.free_slots <= th.min_free_slots:
            found["inventory_full"] = f"{rec.free_slots} free slots"
        if "can_dig" not in rec.capabilities:
            found["no_tool"] = "no digging tool equipped"
        if rec.pose is None:
            found["pose_unknown"] = "pose unknown"
        elif rec.pose.uncertain or rec.pose.heading_uncertain:
            found["pose_unknown"] = "pose uncertain after a reboot"
        elif rec.pose.moves_since_fix > th.pose_stale_moves:
            found["pose_stale"] = f"{rec.pose.moves_since_fix} moves since the last fix"
        if rec.status == "busy" and now - rec.last_progress > th.stuck_s * 1000:
            found["stuck"] = f"no progress for {(now - rec.last_progress) // 1000} s"
        if rec.firmware is not None and rec.firmware != self.expected_firmware:
            found["firmware_outdated"] = f"firmware {rec.firmware}, expected {self.expected_firmware}"
        old = {f.kind: f for f in rec.health}
        flags = [
            HealthFlag(kind=k, message=m, since=old[k].since if k in old else now) for k, m in sorted(found.items())
        ]
        flags.extend(self._manual_flags.get(rec.id, {}).values())
        changed = [(f.kind, f.message) for f in flags] != [(f.kind, f.message) for f in rec.health]
        rec.health = flags
        if changed:
            self._dirty.add(rec.id)
        if publish and changed:
            self.bus.publish("turtle.health", TurtleHealth(turtle_id=rec.id, health=flags))
        if publish and (changed or force_publish):
            self.bus.publish("turtle.updated", rec.model_copy(deep=True))

    # -- gateway events

    def _on_connected(self, env: Envelope) -> None:
        p = env.payload
        assert isinstance(p, TurtleConnected)
        rec = self.ensure(p.turtle_id)
        rec.online = True
        rec.boot = p.boot
        rec.firmware = p.firmware
        rec.label = p.label
        rec.pose = p.pose
        rec.last_seen = self.clock.now_ms()
        if rec.status == "offline":
            rec.status = "idle"
        self._changed(rec)
        self._spawn(self.refresh(p.turtle_id))

    def _on_disconnected(self, env: Envelope) -> None:
        p = env.payload
        assert isinstance(p, TurtleDisconnected)
        rec = self.records.get(p.turtle_id)
        if rec is not None:
            rec.online = False
            rec.status = "offline"
            self._changed(rec)

    def _on_pose(self, env: Envelope) -> None:
        p = env.payload
        assert isinstance(p, TurtlePose)
        rec = self.records.get(p.turtle_id)
        if rec is not None and rec.pose != p.pose:
            rec.pose = p.pose
            self._changed(rec)

    def _on_heartbeat(self, env: Envelope) -> None:
        p = env.payload
        assert isinstance(p, TurtleHeartbeat)
        rec = self.records.get(p.turtle_id)
        if rec is not None:
            rec.last_seen = self.clock.now_ms()
            if p.fuel is not None and p.fuel != rec.fuel:
                rec.fuel = p.fuel
                self._changed(rec)

    def _on_events(self, env: Envelope) -> None:
        p = env.payload
        assert isinstance(p, TurtleEvents)
        if any(e.name == "turtle_inventory" for e in p.events):
            self.schedule_refresh(p.turtle_id)

    # -- refreshing from the turtle

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def schedule_refresh(self, turtle_id: int) -> None:
        """Refreshes inventory and equipment soon (debounced: one refresh for a burst of inventory events)."""
        if turtle_id in self._refresh_due or self.gateway is None:
            return

        async def later() -> None:
            try:
                await self.clock.sleep(INVENTORY_REFRESH_DEBOUNCE_S)
            finally:
                self._refresh_due.pop(turtle_id, None)
            await self.refresh(turtle_id)

        self._refresh_due[turtle_id] = self._spawn(later())

    async def refresh(self, turtle_id: int) -> TurtleRecord | None:
        """Reads inventory, fuel, equipment and peripherals from the turtle. Returns None if it is offline."""
        if self.gateway is None:
            return self.records.get(turtle_id)
        try:
            result = await self.gateway.exec(turtle_id, REFRESH_LUA, timeout=20)
        except TurtleOffline:
            return None
        if not result.ok or not isinstance(result.value, dict):
            log.warning("turtle %s: refresh failed: %s", turtle_id, result.error)
            return None
        v: dict[str, Any] = result.value  # pyright: ignore[reportUnknownVariableType]
        peripherals_raw = v.get("peripherals")
        peripherals = (
            {str(k): str(t) for k, t in peripherals_raw.items()}  # pyright: ignore[reportUnknownVariableType]
            if isinstance(peripherals_raw, dict)
            else {}
        )
        update = TurtleUpdate(
            inventory=parse_inventory(v.get("inventory")),
            fuel=v.get("fuel"),
            fuel_limit=v.get("fuel_limit"),
            equipment={"left": v.get("left"), "right": v.get("right")},
            peripherals=peripherals,
            label=v.get("label"),
        )
        if isinstance(v.get("selected"), int):
            update.selected_slot = int(v["selected"])
        return self.apply(turtle_id, update)
