"""Vanilla recipe adapters (IMPLEMENTATION_PLAN 5.5): crafting (shaped, shapeless, transmute, special), cooking
(smelting, blasting, smoking, campfire), stonecutting and smithing."""

from __future__ import annotations

from typing import Any

from taas.content import (
    AdapterContext,
    Ingredient,
    Output,
    Recipe,
    RecipeAdapter,
    as_dict,
    as_list,
    parse_ingredient,
    parse_output,
)


def shaped(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    pattern = [str(r) for r in as_list(doc.get("pattern"))]
    key = as_dict(doc.get("key"))
    symbols: dict[str, int] = {}
    inputs: list[Ingredient] = []
    shape: list[list[int | None]] = []
    for row in pattern:
        cells: list[int | None] = []
        for ch in row:
            if ch == " ":
                cells.append(None)
                continue
            if ch not in symbols:
                if ch not in key:
                    raise ValueError(f"pattern symbol {ch!r} has no key")
                symbols[ch] = len(inputs)
                inputs.append(parse_ingredient(key[ch]))
            cells.append(symbols[ch])
        shape.append(cells)
    # one Ingredient per symbol, counted by how often it appears
    counts = [sum(1 for row in shape for c in row if c == i) for i in range(len(inputs))]
    for ing, n in zip(inputs, counts, strict=True):
        ing.count = n
    return Recipe(
        id=rid,
        type="minecraft:crafting_shaped",
        inputs=inputs,
        outputs=[parse_output(doc["result"])],
        shape=shape,
        process_type="minecraft:crafting",
        raw=doc,
    )


def shapeless(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    merged: dict[tuple[str, ...], Ingredient] = {}
    for x in as_list(doc.get("ingredients")):
        ing = parse_ingredient(x)
        key = tuple(sorted(ing.refs()))
        if key in merged:
            merged[key].count += ing.count
        else:
            merged[key] = ing
    return Recipe(
        id=rid,
        type="minecraft:crafting_shapeless",
        inputs=list(merged.values()),
        outputs=[parse_output(doc["result"])],
        process_type="minecraft:crafting",
        raw=doc,
    )


def transmute(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    return Recipe(
        id=rid,
        type="minecraft:crafting_transmute",
        inputs=[parse_ingredient(doc["input"]), parse_ingredient(doc["material"])],
        outputs=[parse_output(doc["result"])],
        process_type="minecraft:crafting",
        raw=doc,
    )


def special(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    """Special crafting (map cloning, fireworks, banner patterns...): kept for display, never planned."""
    return Recipe(id=rid, type=str(doc.get("type")), process_type="minecraft:crafting", plannable=False, raw=doc)


def cooking(kind: str, default_time: int) -> RecipeAdapter:
    def adapt(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
        t = doc.get("cookingtime", default_time)
        return Recipe(
            id=rid,
            type=f"minecraft:{kind}",
            inputs=[parse_ingredient(doc["ingredient"])],
            outputs=[parse_output(doc["result"])],
            duration_ticks=int(t) if isinstance(t, (int, float)) else default_time,
            conditions={"experience": doc.get("experience", 0)},
            process_type=f"minecraft:{kind}",
            raw=doc,
        )

    return adapt


def stonecutting(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    result: Any = doc.get("result")
    count = int(doc.get("count", 1) or 1)
    out: Output = parse_output(result, default_count=count)
    if isinstance(result, str):
        out.count = count
    return Recipe(
        id=rid,
        type="minecraft:stonecutting",
        inputs=[parse_ingredient(doc["ingredient"])],
        outputs=[out],
        process_type="minecraft:stonecutting",
        raw=doc,
    )


def smithing_transform(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    return Recipe(
        id=rid,
        type="minecraft:smithing_transform",
        inputs=[parse_ingredient(doc["template"]), parse_ingredient(doc["base"]), parse_ingredient(doc["addition"])],
        outputs=[parse_output(doc["result"])],
        process_type="minecraft:smithing",
        raw=doc,
    )


def smithing_trim(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe:
    return Recipe(
        id=rid,
        type="minecraft:smithing_trim",
        inputs=[parse_ingredient(doc["template"]), parse_ingredient(doc["base"]), parse_ingredient(doc["addition"])],
        process_type="minecraft:smithing",
        plannable=False,
        raw=doc,
    )


SPECIAL_TYPES = (
    "crafting_special_armordye",
    "crafting_special_bannerduplicate",
    "crafting_special_bookcloning",
    "crafting_special_firework_rocket",
    "crafting_special_firework_star",
    "crafting_special_firework_star_fade",
    "crafting_special_mapcloning",
    "crafting_special_mapextending",
    "crafting_special_repairitem",
    "crafting_special_shielddecoration",
    "crafting_special_shulkerboxcoloring",
    "crafting_special_suspiciousstew",
    "crafting_special_tippedarrow",
    "crafting_decorated_pot",
)

ADAPTERS: dict[str, RecipeAdapter] = {
    "minecraft:crafting_shaped": shaped,
    "minecraft:crafting_shapeless": shapeless,
    "minecraft:crafting_transmute": transmute,
    "minecraft:smelting": cooking("smelting", 200),
    "minecraft:blasting": cooking("blasting", 100),
    "minecraft:smoking": cooking("smoking", 100),
    "minecraft:campfire_cooking": cooking("campfire_cooking", 600),
    "minecraft:stonecutting": stonecutting,
    "minecraft:smithing_transform": smithing_transform,
    "minecraft:smithing_trim": smithing_trim,
    **{f"minecraft:{t}": special for t in SPECIAL_TYPES},
}
