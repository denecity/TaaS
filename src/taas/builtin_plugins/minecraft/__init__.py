"""Built-in plugin: vanilla Minecraft (recipe adapters, furnace-like machines, process types)."""

from __future__ import annotations

from taas.builtin_plugins.minecraft.recipes import ADAPTERS
from taas.core import Face
from taas.plugins import PluginContext
from taas.processes import MachineType, PortSpec, ProcessType

FURNACE_FUEL: dict[str, float] = {
    "minecraft:coal": 8,
    "minecraft:charcoal": 8,
    "minecraft:coal_block": 80,
    "minecraft:blaze_rod": 12,
    "minecraft:dried_kelp_block": 20,
}
"""Fuel item → items one smelts in a furnace (blast furnaces and smokers burn twice as fast)."""


def furnace_like(block: str, title: str) -> MachineType:
    """Vanilla furnace faces: input from the top, fuel from a side, output from below."""
    return MachineType(
        id=block,
        title=title,
        block=block,
        ports=[
            PortSpec(name="input", face=Face.UP, role="insert"),
            PortSpec(name="fuel", face=Face.NORTH, role="insert"),
            PortSpec(name="output", face=Face.DOWN, role="extract"),
        ],
        build_notes="Needs free cells above, below and on one side for the turtle.",
    )


MACHINE_TYPES = (
    furnace_like("minecraft:furnace", "Furnace"),
    furnace_like("minecraft:blast_furnace", "Blast furnace"),
    furnace_like("minecraft:smoker", "Smoker"),
)
FAST_FUEL = {k: v / 2 for k, v in FURNACE_FUEL.items()}
PROCESS_TYPES = (
    ProcessType(
        id="minecraft:smelting",
        machine_types=["minecraft:furnace"],
        skill="operate_furnace_like",
        time_s_per_item=10,
        fuel=FURNACE_FUEL,
    ),
    ProcessType(
        id="minecraft:blasting",
        machine_types=["minecraft:blast_furnace"],
        skill="operate_furnace_like",
        time_s_per_item=5,
        fuel=FAST_FUEL,
    ),
    ProcessType(
        id="minecraft:smoking",
        machine_types=["minecraft:smoker"],
        skill="operate_furnace_like",
        time_s_per_item=5,
        fuel=FAST_FUEL,
    ),
    # done by hand until there are skills for them (BACKLOG-6, BACKLOG-7)
    ProcessType(id="minecraft:campfire_cooking", time_s_per_item=30),
    ProcessType(id="minecraft:stonecutting", time_s_per_item=1),
    ProcessType(id="minecraft:smithing", time_s_per_item=2),
)


def register(ctx: PluginContext) -> None:
    for recipe_type, adapter in ADAPTERS.items():
        ctx.register_recipe_adapter(recipe_type, adapter)
    for mt in MACHINE_TYPES:
        ctx.register_machine_type(mt)
    for pt in PROCESS_TYPES:
        ctx.register_process_type(pt)


__all__ = ["ADAPTERS", "FURNACE_FUEL", "MACHINE_TYPES", "PROCESS_TYPES", "furnace_like", "register"]
