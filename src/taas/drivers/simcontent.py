"""Content recipes in the simulator (P9): a `turtle.craft` crafter and furnace-like machines from snapshot recipes.

This lives in `drivers` because only drivers may import the simulator.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from taas.content import Ingredient, ItemRef, Recipe
from taas.sim import SimFurnace, SimWorld, Stack
from taas.sim import blocks as sim_blocks

CRAFTING_TYPES = frozenset({"minecraft:crafting_shaped", "minecraft:crafting_shapeless", "minecraft:crafting"})
FURNACE_TYPES: dict[str, str] = {
    "minecraft:furnace": "minecraft:smelting",
    "minecraft:blast_furnace": "minecraft:blasting",
    "minecraft:smoker": "minecraft:smoking",
}
DEFAULT_COOK_TICKS = {"minecraft:smelting": 200, "minecraft:blasting": 100, "minecraft:smoking": 100}

Grid = list[list[str | None]]


def _matches(ing: Ingredient, item: str, tags: Callable[[str], Iterable[str]]) -> bool:
    for o in ing.options:
        if isinstance(o, ItemRef):
            if o.item == item:
                return True
        elif item in tags(o.tag):
            return True
    return False


def _trim(cells: list[list[object]]) -> list[list[object]]:
    """Drops empty outer rows and columns (vanilla shrinks patterns the same way)."""
    used = [i for i, r in enumerate(cells) if any(c is not None for c in r)]
    if not used:
        return []
    width = max(len(r) for r in cells)
    rows = [list(r) + [None] * (width - len(r)) for r in cells[used[0] : used[-1] + 1]]
    cols = [i for i in range(width) if any(r[i] is not None for r in rows)]
    return [r[cols[0] : cols[-1] + 1] for r in rows]


@dataclass
class RecipeCrafter:
    """`turtle.craft` over content crafting recipes (shaped with mirroring, shapeless)."""

    recipes: list[Recipe]
    tag_members: Mapping[str, list[str]] = field(default_factory=dict[str, list[str]])

    def _tags(self, tag: str) -> list[str]:
        return self.tag_members.get(tag, [])

    def _shaped(self, r: Recipe, grid: Grid) -> bool:
        assert r.shape is not None
        shape = _trim([list(row) for row in r.shape])
        g = _trim([list(row) for row in grid])
        if not shape or len(shape) != len(g) or len(shape[0]) != len(g[0]):
            return False

        def fits(mirror: bool) -> bool:
            for y, row in enumerate(shape):
                for x, idx in enumerate(row):
                    cell = g[y][len(row) - 1 - x if mirror else x]
                    if idx is None:
                        if cell is not None:
                            return False
                        continue
                    if cell is None or not isinstance(idx, int) or idx >= len(r.inputs):
                        return False
                    if not _matches(r.inputs[idx], str(cell), self._tags):
                        return False
            return True

        return fits(False) or fits(True)

    def _shapeless(self, r: Recipe, items: list[str]) -> bool:
        need: list[Ingredient] = [ing for ing in r.inputs for _ in range(max(1, ing.count))]
        if len(need) != len(items):
            return False

        def assign(i: int, used: list[bool]) -> bool:
            if i == len(items):
                return True
            for j, ing in enumerate(need):
                if not used[j] and _matches(ing, items[i], self._tags):
                    used[j] = True
                    if assign(i + 1, used):
                        return True
                    used[j] = False
            return False

        return assign(0, [False] * len(need))

    def find(self, grid: Grid) -> Recipe | None:
        items = [c for row in grid for c in row if c is not None]
        if not items:
            return None
        for r in self.recipes:
            if r.type not in CRAFTING_TYPES or not r.plannable or not r.outputs:
                continue
            if r.shape is not None:
                if self._shaped(r, grid):
                    return r
            elif self._shapeless(r, items):
                return r
        return None

    def craft(self, grid: list[Stack | None], limit: int) -> tuple[Stack, list[Stack | None]] | str:
        names: Grid = [[(grid[y * 3 + x].name if grid[y * 3 + x] else None) for x in range(3)] for y in range(3)]  # pyright: ignore[reportOptionalMemberAccess]
        r = self.find(names)
        if r is None:
            return "No matching recipes"
        out = r.outputs[0]
        if limit <= 0:
            return Stack(out.item, 0), grid
        smallest = min(s.count for s in grid if s is not None)
        per_stack = max(1, sim_blocks.stack_limit(out.item) // max(1, out.count))
        n = max(1, min(limit, smallest, per_stack))
        after: list[Stack | None] = []
        for s in grid:
            if s is None:
                after.append(None)
                continue
            left = s.count - n
            after.append(Stack(s.name, left) if left > 0 else None)
        return Stack(out.item, out.count * n), after


def furnace_smelter(recipes: Iterable[Recipe], recipe_type: str) -> Callable[[str], tuple[str, int, int] | None]:
    """Input item → (output, count, ticks) for one cooking recipe type (tag inputs must be expanded first)."""
    table: dict[str, tuple[str, int, int]] = {}
    for r in recipes:
        if r.type != recipe_type or not r.inputs or not r.outputs:
            continue
        ticks = r.duration_ticks or DEFAULT_COOK_TICKS.get(recipe_type, 200)
        res = (r.outputs[0].item, r.outputs[0].count, ticks)
        for o in r.inputs[0].options:
            if isinstance(o, ItemRef):
                table.setdefault(o.item, res)
    return table.get


def install_content(world: SimWorld, recipes: list[Recipe], tag_members: Mapping[str, list[str]]) -> None:
    """Makes `turtle.craft` and furnaces in `world` follow the snapshot's recipes."""
    world.crafter = RecipeCrafter(recipes, dict(tag_members))
    for block, rtype in FURNACE_TYPES.items():
        expanded = _expand_tag_inputs(recipes, rtype, tag_members)
        smelt = furnace_smelter(expanded, rtype)
        world.machine_types[block] = lambda smelt=smelt: SimFurnace(smelt)


def _expand_tag_inputs(recipes: list[Recipe], rtype: str, tags: Mapping[str, list[str]]) -> list[Recipe]:
    out: list[Recipe] = []
    for r in recipes:
        if r.type != rtype or not r.inputs:
            continue
        opts = [
            ItemRef(item=m)
            for o in r.inputs[0].options
            for m in ([o.item] if isinstance(o, ItemRef) else tags.get(o.tag, []))
        ]
        out.append(r.model_copy(update={"inputs": [Ingredient(options=list(opts), count=1)]}))
    return out
