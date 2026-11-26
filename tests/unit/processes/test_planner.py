"""The production planner (IMPLEMENTATION_PLAN 6.3): source choice, tags, cycles, surplus, and property tests."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from taas.builtin_plugins.computercraft import CRAFTING, CRAFTY_TURTLE
from taas.builtin_plugins.minecraft import MACHINE_TYPES, PROCESS_TYPES
from taas.content import Ingredient, ItemRef, LootDrop, Output, Recipe
from taas.processes import MemoryData, PlanStep, ProcessRegistry, ProductionPlan, ProductionPlanner, walk
from tests.support.production import DROPS, ITEM_TAGS, RECIPES

REGISTRY = ProcessRegistry(lambda: [*MACHINE_TYPES, CRAFTY_TURTLE], lambda: [*PROCESS_TYPES, CRAFTING])
VANILLA = MemoryData(recipes=RECIPES, drops=DROPS, tags=ITEM_TAGS)
TURTLE_ONLY = {"computercraft:crafty_turtle"}


def planner(data: MemoryData = VANILLA, machines: set[str] | None = None) -> ProductionPlanner:
    return ProductionPlanner(data, REGISTRY, TURTLE_ONLY if machines is None else machines)


def by_item(plan: ProductionPlan) -> dict[str, list[PlanStep]]:
    out: dict[str, list[PlanStep]] = {}
    for s in walk(plan.steps):
        out.setdefault(s.item, []).append(s)
    return out


def test_torches_from_scratch_mine_coal_and_a_log() -> None:
    plan = planner().plan({"minecraft:torch": 16})
    assert plan.feasible and not plan.manual and not plan.missing_machines
    steps = by_item(plan)
    torch = steps["minecraft:torch"][0]
    assert (torch.source, torch.batches, torch.produced) == ("recipe", 4, 16)
    assert torch.process_type == "minecraft:crafting" and torch.machine_type == "computercraft:crafty_turtle"
    assert torch.choices == {"0": "minecraft:coal", "1": "minecraft:stick"}
    assert plan.raw == {"minecraft:coal": 4, "minecraft:oak_log": 1}
    sticks = steps["minecraft:stick"][0]
    assert (sticks.batches, sticks.produced) == (1, 4)
    planks = steps["minecraft:oak_planks"][0]
    assert (planks.count, planks.produced, planks.choices) == (2, 4, {"0": "minecraft:oak_log"})
    coal = steps["minecraft:coal"][0]
    assert (coal.source, coal.block) == ("mine", "minecraft:coal_ore")
    assert "mine:minecraft:deepslate_coal_ore" in coal.alternatives
    assert plan.machines == ["computercraft:crafty_turtle"]


def test_stock_is_used_first_and_partially() -> None:
    plan = planner().plan({"minecraft:torch": 16}, {"minecraft:stick": 3, "minecraft:coal": 64})
    steps = by_item(plan)
    assert plan.from_stock == {"minecraft:coal": 4, "minecraft:stick": 3}
    stick_sources = sorted(s.source for s in steps["minecraft:stick"] if s.item == "minecraft:stick")
    assert stick_sources == ["recipe", "stock"]
    assert "minecraft:coal" not in plan.raw


def test_target_fully_in_stock_needs_no_work() -> None:
    plan = planner().plan({"minecraft:torch": 10}, {"minecraft:torch": 12})
    assert [s.source for s in plan.steps] == ["stock"]
    assert plan.est_time_s < 1


def test_smelting_needs_fuel_and_a_furnace() -> None:
    furnace = TURTLE_ONLY | {"minecraft:furnace"}
    plan = planner(machines=furnace).plan({"minecraft:iron_ingot": 32})
    ingot = by_item(plan)["minecraft:iron_ingot"][0]
    assert ingot.process_type == "minecraft:smelting" and ingot.batches == 32
    assert ingot.machine_type == "minecraft:furnace" and ingot.fuel == "minecraft:coal"
    assert plan.missing_machines == []
    assert plan.raw == {"minecraft:raw_iron": 32, "minecraft:coal": 4}
    assert ingot.alternatives == []  # blasting needs a blast furnace, which this pack can't make


def test_a_missing_machine_must_be_obtainable() -> None:
    plan = planner().plan({"minecraft:iron_ingot": 8})
    ingot = by_item(plan)["minecraft:iron_ingot"][0]
    # the blast furnace would be faster, but nothing makes its block; the furnace's comes from cobblestone
    assert ingot.machine_type == "minecraft:furnace" and plan.missing_machines == ["minecraft:furnace"]
    # with a blast furnace block in stock, the faster machine wins
    stocked = planner().plan({"minecraft:iron_ingot": 8}, {"minecraft:blast_furnace": 1})
    assert by_item(stocked)["minecraft:iron_ingot"][0].machine_type == "minecraft:blast_furnace"


def test_the_furnace_itself_comes_from_cobblestone() -> None:
    plan = planner().plan({"minecraft:furnace": 1})
    assert plan.raw == {"minecraft:cobblestone": 8}
    furnace = by_item(plan)["minecraft:furnace"][0]
    assert furnace.choices == {"0": "minecraft:cobblestone"}


def test_tag_prefers_the_member_in_stock() -> None:
    plan = planner().plan({"minecraft:furnace": 1}, {"minecraft:cobbled_deepslate": 20})
    assert by_item(plan)["minecraft:furnace"][0].choices == {"0": "minecraft:cobbled_deepslate"}
    assert plan.from_stock == {"minecraft:cobbled_deepslate": 8}


def test_manual_processes_are_marked() -> None:
    plan = planner().plan({"minecraft:stone_bricks": 4}, {"minecraft:stone": 10})
    bricks = by_item(plan)["minecraft:stone_bricks"][0]
    assert bricks.source == "manual" and "by hand" in (bricks.reason or "")
    assert plan.manual == ["minecraft:stone_bricks_stonecutting"]
    assert plan.feasible


def test_silk_touch_only_drops_are_not_mined() -> None:
    plan = planner().plan({"minecraft:stone": 1})
    assert plan.unresolved == ["minecraft:stone"] and not plan.feasible


def test_ingot_block_cycle_terminates() -> None:
    plan = planner(machines=TURTLE_ONLY | {"minecraft:furnace"}).plan({"minecraft:iron_block": 1})
    assert plan.feasible
    assert plan.raw == {"minecraft:raw_iron": 9, "minecraft:coal": 2}


def test_chance_outputs_never_satisfy_demand() -> None:
    data = MemoryData(
        recipes=[
            Recipe(
                id="x:sift",
                type="minecraft:crafting_shapeless",
                process_type="minecraft:crafting",
                inputs=[Ingredient(options=[ItemRef(item="x:gravel")])],
                outputs=[Output(item="x:gravel_dust"), Output(item="x:flint", chance=0.1)],
            )
        ],
        drops=[LootDrop(block="x:gravel_block", item="x:gravel")],
    )
    plan = planner(data).plan({"x:flint": 1})
    assert plan.unresolved == ["x:flint"]


# -- property tests


@st.composite
def recipe_worlds(draw: st.DrawFn) -> tuple[MemoryData, list[str]]:
    n = draw(st.integers(3, 9))
    names = [f"t:i{i}" for i in range(n)]
    recipes: list[Recipe] = []
    for i, name in enumerate(names):
        for j in range(draw(st.integers(0, 2))):
            ins = draw(st.lists(st.sampled_from(names), min_size=1, max_size=3, unique=True))
            recipes.append(
                Recipe(
                    id=f"t:r{i}_{j}",
                    type="minecraft:crafting_shapeless",
                    process_type="minecraft:crafting",
                    inputs=[Ingredient(options=[ItemRef(item=x)], count=draw(st.integers(1, 3))) for x in ins],
                    outputs=[Output(item=name, count=draw(st.integers(1, 4)))],
                )
            )
    mined = draw(st.lists(st.sampled_from(names), max_size=n, unique=True))
    drops = [LootDrop(block=f"{m}_ore", item=m, min=1, max=draw(st.integers(1, 3))) for m in mined]
    return MemoryData(recipes=recipes, drops=drops), names


def _check(plan: ProductionPlan, stock: dict[str, int]) -> None:
    for s in walk(plan.steps):
        assert s.count > 0
        assert s.source in ("stock", "surplus", "mine", "recipe", "manual", "missing")
        if s.source in ("recipe", "manual"):
            assert s.batches >= 1 and s.produced >= s.count
        if s.source in ("stock", "surplus", "mine", "missing"):
            assert not s.inputs  # leaves: stock, mining, or unresolved
    for k, v in plan.from_stock.items():
        assert 0 < v <= stock.get(k, 0)  # never more than there is
    mined: dict[str, int] = {}
    for s in walk(plan.steps):
        if s.source == "mine":
            mined[s.item] = mined.get(s.item, 0) + s.count
    assert mined == plan.raw


@settings(max_examples=150, deadline=None)
@given(recipe_worlds(), st.data())
def test_plans_are_consistent_and_terminate(world: tuple[MemoryData, list[str]], data: st.DataObject) -> None:
    mem, names = world
    targets = {data.draw(st.sampled_from(names)): data.draw(st.integers(1, 40))}
    stock = data.draw(st.dictionaries(st.sampled_from(names), st.integers(0, 50), max_size=4))
    plan = ProductionPlanner(mem, REGISTRY, TURTLE_ONLY).plan(targets, stock)
    _check(plan, stock)
    # the targets are covered: what the top-level steps provide adds up to the demand
    for item, count in targets.items():
        assert sum(s.count for s in plan.steps if s.item == item) == count


@settings(max_examples=100, deadline=None)
@given(recipe_worlds(), st.data())
def test_production_is_conserved(world: tuple[MemoryData, list[str]], data: st.DataObject) -> None:
    """For every recipe step, its inputs ask exactly for batches times the ingredient count of each chosen item."""
    mem, names = world
    target = data.draw(st.sampled_from(names))
    plan = ProductionPlanner(mem, REGISTRY, TURTLE_ONLY).plan({target: data.draw(st.integers(1, 30))})
    recipes = {r.id: r for r in mem.recipes}
    for s in walk(plan.steps):
        if s.source != "recipe" or s.recipe_id is None:
            continue
        r = recipes[s.recipe_id]
        want: dict[str, int] = {}
        for idx, ing in enumerate(r.inputs):
            chosen = s.choices[str(idx)]
            want[chosen] = want.get(chosen, 0) + ing.count * s.batches
        got: dict[str, int] = {}
        for i in s.inputs:
            got[i.item] = got.get(i.item, 0) + i.count
        if s.fuel:
            want[s.fuel] = want.get(s.fuel, 0) + got.get(s.fuel, 0)  # fuel is on top of the ingredients
        if all(i.source != "missing" for i in s.inputs):
            assert got == want
