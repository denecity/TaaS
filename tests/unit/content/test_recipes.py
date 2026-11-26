"""Recipe model: ingredient and result shapes, the vanilla adapters, the generic fallback and `normalize`."""

from __future__ import annotations

from typing import Any

import pytest

from taas.builtin_plugins.minecraft import ADAPTERS
from taas.content import (
    AdapterContext,
    ItemRef,
    RecipeError,
    TagRef,
    generic_recipe,
    normalize,
    parse_ingredient,
    parse_output,
)

CTX = AdapterContext()


def run(doc: dict[str, Any], rid: str = "t:r") -> Any:
    res = normalize(rid, doc, ADAPTERS, CTX)
    assert res.error is None, res.error
    return res


@pytest.mark.parametrize(
    ("raw", "refs", "count"),
    [
        ({"item": "stone"}, ["minecraft:stone"], 1),
        ({"tag": "c:ingots/iron"}, ["#c:ingots/iron"], 1),
        ("#minecraft:planks", ["#minecraft:planks"], 1),
        ("minecraft:stick", ["minecraft:stick"], 1),
        ([{"item": "a:x"}, {"tag": "a:t"}], ["a:x", "#a:t"], 1),
        ({"type": "neoforge:compound", "children": [{"item": "a:x"}, {"item": "a:y"}]}, ["a:x", "a:y"], 1),
        ({"ingredient": {"tag": "a:t"}, "count": 3}, ["#a:t"], 3),
        ({"items": ["a:x", "a:y"]}, ["a:x", "a:y"], 1),
        ({"item": "a:x", "count": 4}, ["a:x"], 4),
    ],
)
def test_parse_ingredient_shapes(raw: Any, refs: list[str], count: int) -> None:
    ing = parse_ingredient(raw)
    assert ing.refs() == refs and ing.count == count


def test_parse_ingredient_and_output_errors() -> None:
    with pytest.raises(RecipeError):
        parse_ingredient({"nothing": 1})
    with pytest.raises(RecipeError):
        parse_output({"count": 2})
    assert parse_output("minecraft:stone", 3).count == 3
    assert parse_output({"item": "a:x", "count": 2, "chance": 0.5}).chance == 0.5
    assert parse_output({"id": {"id": "a:x"}, "count": 5}).count == 5


def test_shaped_counts_symbols_and_keeps_shape() -> None:
    r = run(
        {
            "type": "minecraft:crafting_shaped",
            "pattern": ["###", " | ", " | "],
            "key": {"#": {"item": "minecraft:iron_ingot"}, "|": {"item": "minecraft:stick"}},
            "result": {"id": "minecraft:iron_pickaxe"},
        }
    ).recipes[0]
    assert [(i.refs(), i.count) for i in r.inputs] == [(["minecraft:iron_ingot"], 3), (["minecraft:stick"], 2)]
    assert r.shape == [[0, 0, 0], [None, 1, None], [None, 1, None]]
    assert r.process_type == "minecraft:crafting" and r.confidence == "exact"
    res = normalize(
        "t:bad", {"type": "minecraft:crafting_shaped", "pattern": ["X"], "key": {}, "result": "a:b"}, ADAPTERS, CTX
    )
    assert res.error is not None and "no key" in res.error


def test_shapeless_merges_duplicates() -> None:
    r = run(
        {
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["minecraft:stick", {"item": "minecraft:stick"}, "#minecraft:coals"],
            "result": {"id": "minecraft:torch", "count": 2},
        }
    ).recipes[0]
    assert [(i.refs(), i.count) for i in r.inputs] == [(["minecraft:stick"], 2), (["#minecraft:coals"], 1)]
    assert r.outputs[0].count == 2


def test_cooking_stonecutting_smithing_special() -> None:
    blast = run({"type": "minecraft:blasting", "ingredient": {"item": "a:ore"}, "result": {"id": "a:ingot"}}).recipes[0]
    assert blast.duration_ticks == 100 and blast.process_type == "minecraft:blasting"
    camp = run({"type": "campfire_cooking", "ingredient": "a:meat", "result": "a:cooked", "cookingtime": 77}).recipes[0]
    assert camp.type == "minecraft:campfire_cooking" and camp.duration_ticks == 77
    cut_old = run({"type": "minecraft:stonecutting", "ingredient": {"item": "a:s"}, "result": "a:slab", "count": 2})
    assert cut_old.recipes[0].outputs[0].count == 2
    smith = run(
        {
            "type": "minecraft:smithing_transform",
            "template": "a:t",
            "base": {"item": "a:b"},
            "addition": {"tag": "a:ingots"},
            "result": {"id": "a:out"},
        }
    ).recipes[0]
    assert [i.refs()[0] for i in smith.inputs] == ["a:t", "a:b", "#a:ingots"]
    trim = run({"type": "minecraft:smithing_trim", "template": "a:t", "base": "a:b", "addition": "a:c"}).recipes[0]
    assert not trim.plannable
    special = run({"type": "minecraft:crafting_special_firework_rocket"}).recipes[0]
    assert not special.plannable and special.inputs == []
    transmute = run(
        {"type": "minecraft:crafting_transmute", "input": "#a:boxes", "material": "a:dye", "result": "a:red_box"}
    ).recipes[0]
    assert [i.options[0] for i in transmute.inputs] == [TagRef(tag="a:boxes"), ItemRef(item="a:dye")]


def test_generic_fallback_is_heuristic() -> None:
    res = normalize(
        "x:mix",
        {
            "type": "x:mixing",
            "ingredients": [{"item": "a:sand"}, {"fluid": "minecraft:water", "amount": 250}],
            "results": [{"item": "a:clay", "count": 2}, {"fluid": "a:mud", "amount": 100}],
            "processingTime": 60,
        },
        ADAPTERS,
        CTX,
    )
    assert res.unknown_type == "x:mixing"
    r = res.recipes[0]
    assert r.confidence == "heuristic" and r.process_type == "x:mixing" and r.duration_ticks == 60
    assert r.inputs[0].refs() == ["a:sand"] and r.fluid_inputs[0].amount_mb == 250
    assert r.outputs[0].count == 2 and r.fluid_outputs[0].fluid == "a:mud"
    assert r.raw["type"] == "x:mixing"
    assert generic_recipe("x:none", {"type": "x:weird", "foo": 1}, CTX) is None
    assert normalize("x:none", {"type": "x:weird"}, ADAPTERS, CTX).recipes == []


def test_source_is_set_by_normalize() -> None:
    res = normalize(
        "t:s",
        {"type": "minecraft:smelting", "ingredient": "a:x", "result": "a:y"},
        ADAPTERS,
        AdapterContext(source="export"),
    )
    assert res.recipes[0].source == "export"
