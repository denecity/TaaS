"""Built-in plugin: CC: Tweaked (turtle upgrade capabilities)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from taas.plugins import PluginContext
from taas.processes import MachineType, ProcessType

CRAFTY_TURTLE = MachineType(
    id="computercraft:crafty_turtle",
    title="Crafty turtle",
    kind="turtle",
    requires_capabilities={"can_craft"},
    build_notes="Any turtle with a crafting table equipped.",
)
CRAFTING = ProcessType(
    id="minecraft:crafting",
    machine_types=[CRAFTY_TURTLE.id],
    skill="craft_in_turtle",
    batch="stackable",
    time_s_per_item=1,
)

TOOL_CAPABILITIES: tuple[tuple[str, str], ...] = (
    ("_pickaxe", "can_dig"),
    ("_axe", "can_chop"),
    ("_shovel", "can_shovel"),
    ("_sword", "can_attack"),
    ("_hoe", "can_till"),
)
WIRELESS_MODEMS = frozenset({"computercraft:wireless_modem_normal", "computercraft:wireless_modem_advanced"})


def turtle_capabilities(equipment: Mapping[str, str | None], peripherals: Mapping[str, str]) -> Iterable[str]:
    """Capabilities from equipped tools and CC upgrades.

    Any pickaxe (vanilla or modded, by name) gives `can_dig`. A wireless or ender modem gives `wireless_modem`
    and `gps` (GPS still needs hosts in range; `taas.gps_fix` reports when there is no fix).
    """
    caps: set[str] = set()
    for item in equipment.values():
        if not item:
            continue
        for suffix, cap in TOOL_CAPABILITIES:
            if item.endswith(suffix):
                caps.add(cap)
        if item == "minecraft:crafting_table":
            caps.add("can_craft")
        if item in WIRELESS_MODEMS:
            caps |= {"wireless_modem", "gps"}
        if item == "computercraft:speaker":
            caps.add("speaker")
    for ptype in peripherals.values():
        if ptype == "modem":
            caps.add("modem")
        elif ptype == "workbench":
            caps.add("can_craft")
        elif ptype == "speaker":
            caps.add("speaker")
    return caps


def register(ctx: PluginContext) -> None:
    ctx.register_capability_probe(turtle_capabilities)
    ctx.register_machine_type(CRAFTY_TURTLE)
    ctx.register_process_type(CRAFTING)


__all__ = ["CRAFTING", "CRAFTY_TURTLE", "register", "turtle_capabilities"]
