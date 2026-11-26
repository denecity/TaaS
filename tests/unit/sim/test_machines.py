"""Simulated machines (furnace faces and timing), content crafting in the simulator, `pushItems` (P9)."""

from __future__ import annotations

from taas.core import Heading, Vec3
from taas.drivers import RecipeCrafter, furnace_smelter, install_content
from taas.sim import Empty, SimFurnace, SimTurtle, SimWorld, Stack
from tests.support.production import ITEM_TAGS, RECIPES

SMELT = furnace_smelter(
    [r for r in RECIPES if r.type == "minecraft:smelting" and r.id.endswith("raw_iron")], "minecraft:smelting"
)


def test_furnace_cooks_lazily_with_fuel() -> None:
    f = SimFurnace(SMELT)
    assert f.insert("up", Stack("minecraft:raw_iron", 3), 0) == 3
    assert f.insert("up", Stack("minecraft:coal", 1), 0) == 0  # coal doesn't smelt: not accepted on top
    assert f.insert("east", Stack("minecraft:raw_iron", 1), 0) == 0  # raw iron isn't fuel
    assert f.insert("east", Stack("minecraft:coal", 1), 0) == 1
    assert f.extract("down", 64, 9_999) is None  # 10 s per item
    out = f.extract("down", 64, 10_000)
    assert out == Stack("minecraft:iron_ingot", 1)
    assert f.slots(30_000)[2] == Stack("minecraft:iron_ingot", 2)
    assert f.slots(30_000)[0] is None and f.slots(30_000)[1] is None  # the coal is burning (8 items' worth)


def test_furnace_stops_without_fuel_and_gives_input_back_from_the_top() -> None:
    f = SimFurnace(SMELT)
    f.insert("up", Stack("minecraft:raw_iron", 2), 0)
    assert f.slots(60_000)[2] is None
    assert f.extract("up", 1, 60_000) == Stack("minecraft:raw_iron", 1)
    assert f.extract("north", 1, 60_000) is None  # fuel slot is empty


def grid(*names: str | None) -> list[Stack | None]:
    return [Stack(n, 2) if n else None for n in names] + [None] * (9 - len(names))


def test_crafter_shaped_shapeless_and_tags() -> None:
    c = RecipeCrafter(RECIPES, ITEM_TAGS)
    # sticks: two planks stacked, anywhere in the grid
    res = c.craft(grid(None, "minecraft:oak_planks", None, None, "minecraft:oak_planks"), 64)
    assert not isinstance(res, str)
    assert res[0] == Stack("minecraft:stick", 8) and all(s is None for s in res[1])
    # torch: coal over stick; a stick over coal doesn't match
    assert not isinstance(c.craft(grid("minecraft:coal", None, None, "minecraft:stick"), 1), str)
    assert c.craft(grid("minecraft:stick", None, None, "minecraft:coal"), 1) == "No matching recipes"
    # shapeless planks from a log tag member, in any cell
    res = c.craft(grid(None, None, None, None, None, None, None, None, "minecraft:oak_log"), 1)
    assert not isinstance(res, str) and res[0] == Stack("minecraft:oak_planks", 4)
    left = res[1][8]
    assert left == Stack("minecraft:oak_log", 1)
    # limit 0 only checks
    res = c.craft(grid("minecraft:oak_log"), 0)
    assert not isinstance(res, str) and res[0].count == 0


def test_crafter_mirrors_shapes() -> None:
    from taas.content import Ingredient, ItemRef, Output, Recipe

    hoe = Recipe(
        id="t:hoe",
        type="minecraft:crafting_shaped",
        shape=[[0, 0], [None, 1], [None, 1]],
        inputs=[Ingredient(options=[ItemRef(item="t:a")], count=2), Ingredient(options=[ItemRef(item="t:s")], count=2)],
        outputs=[Output(item="t:hoe")],
    )
    c = RecipeCrafter([hoe])
    assert not isinstance(c.craft(grid("t:a", "t:a", None, None, "t:s", None, None, "t:s"), 1), str)
    assert not isinstance(c.craft(grid("t:a", "t:a", None, "t:s", None, None, "t:s"), 1), str)  # mirrored


def test_turtle_uses_furnace_faces_and_inventory_peripheral() -> None:
    world = SimWorld(Empty())
    install_content(world, RECIPES, ITEM_TAGS)
    now = [0]
    furnace = Vec3(0, 64, 0)
    world.set(furnace, "minecraft:furnace")
    top = SimTurtle(world, 1, furnace + Vec3(0, 1, 0), Heading.NORTH, clock_ms=lambda: now[0])
    side = SimTurtle(world, 2, Vec3(0, 64, 1), Heading.NORTH, clock_ms=lambda: now[0])  # south of it, facing it
    below = SimTurtle(world, 3, furnace - Vec3(0, 1, 0), Heading.NORTH, clock_ms=lambda: now[0])
    top.give("minecraft:raw_iron", 4)
    side.give("minecraft:coal", 1)
    assert top.call("turtle.dropDown") == [True]
    assert side.call("turtle.drop") == [True]
    assert top.call("peripheral.getType", ("bottom",)) == ["minecraft:furnace"]
    listing = top.call("peripheral.call", ("bottom", "list"))[0]
    assert listing == {1: {"name": "minecraft:raw_iron", "count": 4}, 2: {"name": "minecraft:coal", "count": 1}}
    now[0] = 40_000
    assert below.call("turtle.suckUp") == [True]
    assert below.count_of("minecraft:iron_ingot") == 4


def test_push_items_reorders_a_chest() -> None:
    world = SimWorld(Empty())
    chest = Vec3(0, 64, -1)
    world.set(chest, "minecraft:chest")
    slots = world.container(chest)
    assert slots is not None
    slots[0] = Stack("minecraft:dirt", 10)
    slots[3] = Stack("minecraft:coal", 5)
    t = SimTurtle(world, 1, Vec3(0, 64, 0), Heading.NORTH)
    assert t.call("peripheral.call", ("front", "pushItems", "front", 1, 64, 2)) == [10]
    assert t.call("peripheral.call", ("front", "pushItems", "front", 4, 64, 1)) == [5]
    assert slots[0] == Stack("minecraft:coal", 5) and slots[1] == Stack("minecraft:dirt", 10)
    assert t.call("turtle.suck", (3,)) == [True]
    assert t.count_of("minecraft:coal") == 3
