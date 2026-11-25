"""Typed wrappers for Advanced Peripherals devices (names and shapes per firmware/spec/advanced-peripherals;
verified in game by IN_GAME_CHECKLIST A1 and G1)."""

from __future__ import annotations

from typing import Any

from taas.core import BlockPos, TaasModel
from taas.drivers import PeripheralWrapper
from taas.world import BlockObservation, GeoScan


class ScannedBlock(TaasModel):
    """One `scanBlocks` entry. `x, y, z` are relative to the scanner, in world axes."""

    name: str
    x: int
    y: int
    z: int
    tags: list[str] = []
    state: dict[str, Any] = {}


def _str_list(v: Any) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v]  # pyright: ignore[reportUnknownVariableType]
    if isinstance(v, dict):
        return sorted(str(k) for k in v)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return []


def _state_str(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class GeoScanner(PeripheralWrapper):
    """Geo Scanner block or turtle upgrade."""

    TYPE = "geo_scanner"

    async def scan(self, radius: int) -> list[ScannedBlock]:
        """Scans every block within `radius` and records the result in the world model (ARCHITECTURE 12.2)."""
        raw = self.unwrap(await self.proxy.call("scanBlocks", radius), "scanBlocks")
        entries: list[ScannedBlock] = []
        for e in raw if isinstance(raw, list) else []:  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(e, dict) or "name" not in e:
                continue
            d: dict[str, Any] = e  # pyright: ignore[reportUnknownVariableType]
            state_raw = d.get("state")
            entries.append(
                ScannedBlock(
                    name=str(d["name"]),
                    x=int(d.get("x", 0)),
                    y=int(d.get("y", 0)),
                    z=int(d.get("z", 0)),
                    tags=_str_list(d.get("tags")),
                    state=dict(state_raw) if isinstance(state_raw, dict) else {},  # pyright: ignore[reportUnknownArgumentType]
                )
            )
        pose = self.driver.current_pose()
        if pose is not None:
            now = self.driver.clock.now_ms()
            dim = self.driver.dim
            blocks = tuple(
                BlockObservation(
                    BlockPos(dim, pose.x + b.x, pose.y + b.y, pose.z + b.z),
                    b.name,
                    "geo_scan",
                    now,
                    state={k: _state_str(v) for k, v in b.state.items()} or None,
                    tags=tuple(b.tags),
                    turtle_id=self.driver.turtle_id,
                )
                for b in entries
                if (b.x, b.y, b.z) != (0, 0, 0)
            )
            self.driver.hooks.observe_scan(
                GeoScan(
                    origin=BlockPos(dim, pose.x, pose.y, pose.z),
                    radius=radius,
                    blocks=blocks,
                    t=now,
                    turtle_id=self.driver.turtle_id,
                )
            )
        return entries

    async def chunk_analyze(self, filter_: str | None = None) -> dict[str, int]:
        raw = self.unwrap(await self.proxy.call("chunkAnalyze", *([filter_] if filter_ else [])), "chunkAnalyze")
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v) for k, v in raw.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]

    async def fuel_level(self) -> int:
        return int(await self.proxy.call1("getFuelLevel") or 0)

    async def cost(self, radius: int) -> int | None:
        """Fuel cost of a scan, on versions that expose it (`cost`); None otherwise."""
        try:
            value = await self.proxy.call1("cost", radius)
        except Exception:
            return None
        return int(value) if isinstance(value, int | float) else None


class BlockReader(PeripheralWrapper):
    TYPE = "block_reader"

    async def block_name(self) -> str | None:
        return await self.proxy.call1("getBlockName")

    async def block_state(self) -> dict[str, Any]:
        value = await self.proxy.call1("getBlockState")
        return dict(value) if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownArgumentType]

    async def block_data(self) -> dict[str, Any]:
        value = await self.proxy.call1("getBlockData")
        return dict(value) if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownArgumentType]

    async def has_block_entity(self) -> bool:
        return bool(await self.proxy.call1("hasBlockEntity"))


class EnvironmentDetector(PeripheralWrapper):
    TYPE = "environment_detector"

    async def biome(self) -> str:
        return str(await self.proxy.call1("getBiome"))

    async def dimension(self) -> str:
        return str(await self.proxy.call1("getDimension"))

    async def time(self) -> int:
        return int(await self.proxy.call1("getTime") or 0)

    async def is_raining(self) -> bool:
        return bool(await self.proxy.call1("isRaining"))

    async def light_levels(self) -> dict[str, int]:
        return {
            "block": int(await self.proxy.call1("getBlockLightLevel") or 0),
            "sky": int(await self.proxy.call1("getSkyLightLevel") or 0),
            "day": int(await self.proxy.call1("getDayLightLevel") or 0),
        }

    async def scan_entities(self, radius: int, detailed: bool = False) -> list[dict[str, Any]]:
        value = await self.proxy.call1("scanEntities", radius, detailed)
        if not isinstance(value, list):
            return []
        return [dict(e) for e in value if isinstance(e, dict)]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


class EndAutomata(PeripheralWrapper):
    """End Automata core: saved warp points and teleporting between them."""

    TYPE = "end_automata"

    async def points(self) -> list[str]:
        value = self.unwrap(await self.proxy.call("points"), "points")
        return [str(p) for p in value] if isinstance(value, list) else []  # pyright: ignore[reportUnknownVariableType]

    async def save_point(self, name: str) -> None:
        self.unwrap(await self.proxy.call("savePoint", name), "savePoint")

    async def delete_point(self, name: str) -> None:
        self.unwrap(await self.proxy.call("deletePoint", name), "deletePoint")

    async def distance_to_point(self, name: str) -> float:
        return float(self.unwrap(await self.proxy.call("distanceToPoint", name), "distanceToPoint"))

    async def estimate_warp_cost(self, name: str) -> int:
        return int(self.unwrap(await self.proxy.call("estimateWarpCost", name), "estimateWarpCost"))

    async def warp_cooldown(self) -> int:
        return int(await self.proxy.call1("getWarpCooldown") or 0)

    async def warp_to_point(self, name: str) -> None:
        """Teleports. The firmware's pose is now wrong: call `driver.gps_fix()` or set the pose afterwards."""
        self.unwrap(await self.proxy.call("warpToPoint", name), "warpToPoint")


class ChunkyTurtle(PeripheralWrapper):
    """Chunky turtle upgrade: keeps its chunk loaded while equipped. It has no methods of its own."""

    TYPE = "chunky"


WRAPPERS: tuple[type[PeripheralWrapper], ...] = (
    GeoScanner,
    BlockReader,
    EnvironmentDetector,
    EndAutomata,
    ChunkyTurtle,
)
