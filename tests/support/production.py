"""A tiny vanilla-like content snapshot for production planning and process scenarios (P9)."""

from __future__ import annotations

from pathlib import Path

from taas.content import (
    AdvancementTask,
    Ingredient,
    ItemInfo,
    ItemRef,
    ItemTask,
    LootDrop,
    Output,
    ProgressionNode,
    Recipe,
    SnapshotInfo,
    SnapshotStore,
    TagRef,
)

SNAP_ID = "snap_production"


def item(i: str, count: int = 1) -> Ingredient:
    return Ingredient(options=[ItemRef(item=i)], count=count)


def tag(t: str, count: int = 1) -> Ingredient:
    return Ingredient(options=[TagRef(tag=t)], count=count)


def shaped(rid: str, shape: list[list[int | None]], inputs: list[Ingredient], out: str, n: int) -> Recipe:
    return Recipe(
        id=rid,
        type="minecraft:crafting_shaped",
        process_type="minecraft:crafting",
        shape=shape,
        inputs=inputs,
        outputs=[Output(item=out, count=n)],
    )


def shapeless(rid: str, inputs: list[Ingredient], out: str, n: int) -> Recipe:
    return Recipe(
        id=rid,
        type="minecraft:crafting_shapeless",
        process_type="minecraft:crafting",
        inputs=inputs,
        outputs=[Output(item=out, count=n)],
    )


def cooking(kind: str, rid: str, src: Ingredient, out: str, ticks: int) -> Recipe:
    return Recipe(
        id=rid,
        type=f"minecraft:{kind}",
        process_type=f"minecraft:{kind}",
        inputs=[src],
        outputs=[Output(item=out, count=1)],
        duration_ticks=ticks,
    )


IRON = "minecraft:iron_ingot"
RECIPES: list[Recipe] = [
    shapeless("minecraft:oak_planks", [tag("minecraft:oak_logs")], "minecraft:oak_planks", 4),
    shaped("minecraft:stick", [[0], [0]], [tag("minecraft:planks", 2)], "minecraft:stick", 4),
    shaped(
        "minecraft:torch",
        [[0], [1]],
        [
            Ingredient(options=[ItemRef(item="minecraft:coal"), ItemRef(item="minecraft:charcoal")]),
            item("minecraft:stick"),
        ],
        "minecraft:torch",
        4,
    ),
    shaped(
        "minecraft:furnace",
        [[0, 0, 0], [0, None, 0], [0, 0, 0]],
        [tag("minecraft:stone_crafting_materials", 8)],
        "minecraft:furnace",
        1,
    ),
    shaped("minecraft:crafting_table", [[0, 0], [0, 0]], [tag("minecraft:planks", 4)], "minecraft:crafting_table", 1),
    cooking(
        "smelting",
        "minecraft:iron_ingot_from_smelting_raw_iron",
        item("minecraft:raw_iron"),
        "minecraft:iron_ingot",
        200,
    ),
    cooking(
        "blasting",
        "minecraft:iron_ingot_from_blasting_raw_iron",
        item("minecraft:raw_iron"),
        "minecraft:iron_ingot",
        100,
    ),
    cooking("smelting", "minecraft:charcoal", tag("minecraft:logs_that_burn"), "minecraft:charcoal", 200),
    shapeless("minecraft:iron_block_from_ingots", [item("minecraft:iron_ingot", 9)], "minecraft:iron_block", 1),
    shapeless("minecraft:iron_ingot_from_iron_block", [item("minecraft:iron_block")], "minecraft:iron_ingot", 9),
    Recipe(
        id="minecraft:stone_bricks_stonecutting",
        type="minecraft:stonecutting",
        process_type="minecraft:stonecutting",
        inputs=[item("minecraft:stone")],
        outputs=[Output(item="minecraft:stone_bricks", count=1)],
    ),
]

DROPS: list[LootDrop] = [
    LootDrop(block="minecraft:coal_ore", item="minecraft:coal"),
    LootDrop(block="minecraft:deepslate_coal_ore", item="minecraft:coal"),
    LootDrop(block="minecraft:iron_ore", item="minecraft:raw_iron"),
    LootDrop(block="minecraft:deepslate_iron_ore", item="minecraft:raw_iron"),
    LootDrop(block="minecraft:oak_log", item="minecraft:oak_log"),
    LootDrop(block="minecraft:stone", item="minecraft:cobblestone"),
    LootDrop(block="minecraft:stone", item="minecraft:stone", silk_touch=True),
    LootDrop(block="minecraft:cobblestone", item="minecraft:cobblestone"),
    LootDrop(block="minecraft:grass_block", item="minecraft:dirt"),
]

ITEM_TAGS: dict[str, list[str]] = {
    "minecraft:oak_logs": ["minecraft:oak_log"],
    "minecraft:logs_that_burn": ["minecraft:oak_log"],
    "minecraft:planks": ["minecraft:oak_planks"],
    "minecraft:stone_crafting_materials": ["minecraft:cobblestone", "minecraft:cobbled_deepslate"],
}


NODES: list[ProgressionNode] = [
    ProgressionNode(
        id="ftbquests:light",
        source="ftbquests",
        title="Let there be light",
        tasks=[
            ItemTask(item="minecraft:torch", count=8),
            ItemTask(tag="minecraft:planks", count=4),
            AdvancementTask(advancement="minecraft:story/root"),
        ],
    ),
    ProgressionNode(
        id="ftbquests:explore",
        source="ftbquests",
        title="Explore",
        tasks=[AdvancementTask(advancement="minecraft:adventure/root")],
    ),
]


def items() -> list[ItemInfo]:
    names = {o.item for r in RECIPES for o in r.outputs} | {d.item for d in DROPS}
    names |= {m for ms in ITEM_TAGS.values() for m in ms}
    return [ItemInfo(id=n, name=n.split(":")[1], mod="minecraft") for n in sorted(names)]


def write_snapshot(content_dir: Path, snap_id: str = SNAP_ID) -> Path:
    content_dir.mkdir(parents=True, exist_ok=True)
    path = content_dir / f"{snap_id}.sqlite"
    store = SnapshotStore(path)
    try:
        with store.tx() as conn:
            store.put_items(conn, items())
            store.put_recipes(conn, RECIPES)
            store.put_loot(conn, DROPS)
            store.put_tags(conn, {"item": ITEM_TAGS})
            store.put_nodes(conn, NODES)
            store.set_meta(conn, "info", SnapshotInfo(id=snap_id, minecraft="1.21.1", complete=True).model_dump())
    finally:
        store.close()
    return path
