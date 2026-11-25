"""Built-in plugin: Advanced Peripherals (typed peripheral wrappers, capabilities)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from taas.builtin_plugins.advancedperipherals.peripherals import (
    WRAPPERS,
    BlockReader,
    ChunkyTurtle,
    EndAutomata,
    EnvironmentDetector,
    GeoScanner,
    ScannedBlock,
)
from taas.plugins import PluginContext

ITEM_CAPABILITIES: dict[str, str] = {
    "advancedperipherals:geo_scanner": "geo_scan",
    "advancedperipherals:chunk_controller": "chunk_loading",
    "advancedperipherals:end_automata_core": "warp",
    "advancedperipherals:environment_detector": "environment",
    "advancedperipherals:player_detector": "player_detection",
    "advancedperipherals:chat_box": "chat",
}

PERIPHERAL_CAPABILITIES: dict[str, str] = {
    "geo_scanner": "geo_scan",
    "geoScanner": "geo_scan",
    "chunky": "chunk_loading",
    "end_automata": "warp",
    "endAutomata": "warp",
    "environment_detector": "environment",
    "environmentDetector": "environment",
    "block_reader": "block_reader",
    "player_detector": "player_detection",
    "chat_box": "chat",
}


def ap_capabilities(equipment: Mapping[str, str | None], peripherals: Mapping[str, str]) -> Iterable[str]:
    """Capabilities from Advanced Peripherals upgrades (by item) and attached peripherals (by type)."""
    caps = {ITEM_CAPABILITIES[i] for i in equipment.values() if i is not None and i in ITEM_CAPABILITIES}
    caps |= {PERIPHERAL_CAPABILITIES[t] for t in peripherals.values() if t in PERIPHERAL_CAPABILITIES}
    return caps


def register(ctx: PluginContext) -> None:
    for wrapper in WRAPPERS:
        ctx.register_peripheral_type(wrapper.TYPE, wrapper)
    ctx.register_capability_probe(ap_capabilities)


__all__ = [
    "BlockReader",
    "ChunkyTurtle",
    "EndAutomata",
    "EnvironmentDetector",
    "GeoScanner",
    "ScannedBlock",
    "ap_capabilities",
    "register",
]
