"""Block and item facts the simulator needs (vanilla 1.21 subset). Unknown names get safe defaults: they are
solid, need a pickaxe, drop themselves and stack to 64."""

from __future__ import annotations

import re

AIR_NAMES = frozenset({"minecraft:air", "minecraft:cave_air", "minecraft:void_air"})
LIQUIDS = frozenset({"minecraft:water", "minecraft:lava"})
UNBREAKABLE = frozenset(
    {
        "minecraft:bedrock",
        "minecraft:barrier",
        "minecraft:end_portal_frame",
        "minecraft:command_block",
        "minecraft:reinforced_deepslate",
    }
)
FALLING = frozenset(
    {
        "minecraft:sand",
        "minecraft:red_sand",
        "minecraft:gravel",
        "minecraft:suspicious_sand",
        "minecraft:suspicious_gravel",
        "minecraft:anvil",
    }
)
_CONCRETE_POWDER = re.compile(r"^minecraft:[a-z_]+_concrete_powder$")

DROPS: dict[str, tuple[str | None, int]] = {
    "minecraft:stone": ("minecraft:cobblestone", 1),
    "minecraft:deepslate": ("minecraft:cobbled_deepslate", 1),
    "minecraft:grass_block": ("minecraft:dirt", 1),
    "minecraft:coal_ore": ("minecraft:coal", 1),
    "minecraft:deepslate_coal_ore": ("minecraft:coal", 1),
    "minecraft:iron_ore": ("minecraft:raw_iron", 1),
    "minecraft:deepslate_iron_ore": ("minecraft:raw_iron", 1),
    "minecraft:gold_ore": ("minecraft:raw_gold", 1),
    "minecraft:deepslate_gold_ore": ("minecraft:raw_gold", 1),
    "minecraft:copper_ore": ("minecraft:raw_copper", 3),
    "minecraft:deepslate_copper_ore": ("minecraft:raw_copper", 3),
    "minecraft:diamond_ore": ("minecraft:diamond", 1),
    "minecraft:deepslate_diamond_ore": ("minecraft:diamond", 1),
    "minecraft:emerald_ore": ("minecraft:emerald", 1),
    "minecraft:deepslate_emerald_ore": ("minecraft:emerald", 1),
    "minecraft:redstone_ore": ("minecraft:redstone", 4),
    "minecraft:deepslate_redstone_ore": ("minecraft:redstone", 4),
    "minecraft:lapis_ore": ("minecraft:lapis_lazuli", 6),
    "minecraft:deepslate_lapis_ore": ("minecraft:lapis_lazuli", 6),
    "minecraft:oak_leaves": (None, 0),
    "minecraft:glass": (None, 0),
    "minecraft:short_grass": (None, 0),
    "minecraft:wheat": ("minecraft:wheat_seeds", 1),
    "minecraft:redstone_wire": ("minecraft:redstone", 1),
    "minecraft:torch": ("minecraft:torch", 1),
    "minecraft:wall_torch": ("minecraft:torch", 1),
}

PLACES_AS: dict[str, str] = {
    "minecraft:wheat_seeds": "minecraft:wheat",
    "minecraft:redstone": "minecraft:redstone_wire",
    "minecraft:water_bucket": "minecraft:water",
    "minecraft:lava_bucket": "minecraft:lava",
}
NOT_PLACEABLE = frozenset(
    {
        "minecraft:coal",
        "minecraft:charcoal",
        "minecraft:stick",
        "minecraft:raw_iron",
        "minecraft:raw_gold",
        "minecraft:raw_copper",
        "minecraft:iron_ingot",
        "minecraft:gold_ingot",
        "minecraft:copper_ingot",
        "minecraft:diamond",
        "minecraft:emerald",
        "minecraft:lapis_lazuli",
        "minecraft:flint",
        "minecraft:bucket",
        "minecraft:blaze_rod",
    }
)
_ITEM_ONLY = re.compile(
    r"_(pickaxe|axe|shovel|hoe|sword|ingot|nugget)$|^computercraft:wireless_modem|^advancedperipherals:"
)

FUEL_VALUES: dict[str, int] = {
    "minecraft:coal": 80,
    "minecraft:charcoal": 80,
    "minecraft:coal_block": 800,
    "minecraft:lava_bucket": 1000,
    "minecraft:blaze_rod": 120,
    "minecraft:dried_kelp_block": 200,
    "minecraft:stick": 5,
}
_WOODEN = re.compile(r"^minecraft:[a-z_]+_(planks|log|wood|stem|hyphae)$")
REFUEL_LEAVES: dict[str, str] = {"minecraft:lava_bucket": "minecraft:bucket"}

STACK_1 = re.compile(r"_(pickaxe|axe|shovel|hoe|sword|helmet|chestplate|leggings|boots)$|_bucket$|^minecraft:bucket$")
STACK_16 = frozenset(
    {"minecraft:ender_pearl", "minecraft:egg", "minecraft:snowball", "minecraft:oak_sign", "minecraft:bucket"}
)

DISPLAY_OVERRIDES: dict[str, str] = {"minecraft:raw_iron": "Raw Iron"}

CONTAINERS: dict[str, int] = {
    "minecraft:chest": 27,
    "minecraft:trapped_chest": 27,
    "minecraft:barrel": 27,
    "minecraft:hopper": 5,
    "minecraft:dropper": 9,
    "minecraft:dispenser": 9,
}

FACING_TOWARDS_PLACER = re.compile(
    r"^minecraft:(furnace|blast_furnace|smoker|chest|trapped_chest|barrel|dropper|dispenser|observer|piston|"
    r"sticky_piston|carved_pumpkin|jack_o_lantern|[a-z_]+_glazed_terracotta)$"
)
STAIRS = re.compile(r"_stairs$")
AXIS_BLOCKS = re.compile(
    r"_(log|wood|stem|hyphae)$|^minecraft:(basalt|polished_basalt|bone_block|hay_block|chain|quartz_pillar"
    r"|purpur_pillar|deepslate|muddy_mangrove_roots)$"
)
SLABS = re.compile(r"_slab$")


def is_air(name: str | None) -> bool:
    return name is None or name in AIR_NAMES


def is_liquid(name: str | None) -> bool:
    return name in LIQUIDS


def is_solid(name: str | None) -> bool:
    """Blocks movement (and `detect` reports it)."""
    return not is_air(name) and not is_liquid(name)


def is_falling(name: str | None) -> bool:
    return name is not None and (name in FALLING or bool(_CONCRETE_POWDER.match(name)))


def drop_of(name: str) -> tuple[str | None, int]:
    return DROPS.get(name, (name, 1))


def fuel_value(item: str) -> int:
    v = FUEL_VALUES.get(item)
    if v is not None:
        return v
    return 15 if _WOODEN.match(item) else 0


def stack_limit(item: str) -> int:
    if item in STACK_16:
        return 16
    if STACK_1.search(item):
        return 1
    return 64


def block_for_item(item: str) -> str | None:
    """The block an item places, or None if it isn't placeable."""
    if item in PLACES_AS:
        return PLACES_AS[item]
    if item in NOT_PLACEABLE or _ITEM_ONLY.search(item):
        return None
    return item


def tags_of(name: str) -> list[str]:
    """The tags `turtle.inspect` reports for a block (a useful subset of vanilla's)."""
    tags: set[str] = set()
    base = name.split(":", 1)[-1]
    if base.endswith("_ore"):
        tags |= {"c:ores", "minecraft:mineable/pickaxe"}
        metal = base.removeprefix("deepslate_").removesuffix("_ore")
        tags.add(f"minecraft:{metal}_ores")
        tags.add(f"c:ores/{metal}")
    if base in {"stone", "granite", "diorite", "andesite", "deepslate", "tuff"}:
        tags |= {"minecraft:base_stone_overworld", "minecraft:mineable/pickaxe"}
    if base in {"cobblestone", "cobbled_deepslate"}:
        tags |= {"c:cobblestones", "minecraft:mineable/pickaxe"}
    if base in {"dirt", "grass_block", "coarse_dirt", "podzol", "rooted_dirt", "mud"}:
        tags |= {"minecraft:dirt", "minecraft:mineable/shovel"}
    if base in {"sand", "red_sand", "gravel"}:
        tags.add("minecraft:mineable/shovel")
    if base in {"netherrack", "basalt", "blackstone"}:
        tags |= {"minecraft:base_stone_nether", "minecraft:mineable/pickaxe"}
    if base.endswith(("_log", "_planks", "_wood")):
        tags.add("minecraft:mineable/axe")
        if base.endswith("_log"):
            tags.add("minecraft:logs")
    if base in {"chest", "trapped_chest"}:
        tags |= {"c:chests", "minecraft:mineable/axe"}
    if base == "barrel":
        tags |= {"c:barrels", "minecraft:mineable/axe"}
    if base == "bedrock":
        tags.add("minecraft:features_cannot_replace")
    return sorted(tags)


def placed_state(name: str, heading_name: str, direction: str) -> dict[str, str]:
    """Block state a turtle produces when placing `name` (IN_GAME_CHECKLIST P1 confirms the matrix).

    `heading_name` is the turtle's heading (north/east/south/west), `direction` forward/up/down.
    """
    opposite = {"north": "south", "south": "north", "east": "west", "west": "east"}
    if FACING_TOWARDS_PLACER.search(name):
        return {"facing": opposite[heading_name]}
    if STAIRS.search(name):
        return {"facing": heading_name, "half": "bottom", "shape": "straight", "waterlogged": "false"}
    if AXIS_BLOCKS.search(name):
        if direction in {"up", "down"}:
            return {"axis": "y"}
        return {"axis": "z" if heading_name in {"north", "south"} else "x"}
    if SLABS.search(name):
        return {"type": "top" if direction == "up" else "bottom", "waterlogged": "false"}
    return {}
