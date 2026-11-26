"""The production planner (IMPLEMENTATION_PLAN 6.3).

For each demanded item it picks a source: stock first, then the cheapest of mining (from the inverse loot index)
and recipes. Costs are estimated turtle-seconds plus penalties (heuristic recipes, manual processes, missing
machines). Tags resolve to concrete items: in stock first, then the cheapest. Cycles are cut by a visited set per
branch. By-products with `chance < 1` never satisfy demand; surplus output (a recipe making more than needed) is
used by later steps as `surplus`, which depends on the step that makes it.

The planner is synchronous over a `PlannerData` source, so it runs on a worker thread against the snapshot store
and is easy to property-test with in-memory data.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from taas.content import Ingredient, ItemRef, LootDrop, Recipe, SnapshotStore
from taas.processes.models import PlanStep, ProcessType, ProductionPlan
from taas.processes.registry import ProcessRegistry

INF = math.inf


class PlannerData(Protocol):
    def recipes_for(self, item: str) -> list[Recipe]: ...

    def dropped_by(self, item: str) -> list[LootDrop]: ...

    def tag_members(self, tag: str) -> list[str]: ...


class StoreData:
    """`PlannerData` over a snapshot store, with caches (one planning run reads the same items many times)."""

    def __init__(self, store: SnapshotStore) -> None:
        self.store = store
        self._recipes: dict[str, list[Recipe]] = {}
        self._drops: dict[str, list[LootDrop]] = {}
        self._tags: dict[str, list[str]] = {}

    def recipes_for(self, item: str) -> list[Recipe]:
        if item not in self._recipes:
            self._recipes[item] = self.store.recipes_for(item)
        return self._recipes[item]

    def dropped_by(self, item: str) -> list[LootDrop]:
        if item not in self._drops:
            self._drops[item] = self.store.dropped_by(item)
        return self._drops[item]

    def tag_members(self, tag: str) -> list[str]:
        if tag not in self._tags:
            self._tags[tag] = self.store.tag_members("item", tag)
        return self._tags[tag]


@dataclass
class MemoryData:
    """`PlannerData` from lists (tests, small packs)."""

    recipes: list[Recipe] = field(default_factory=list[Recipe])
    drops: list[LootDrop] = field(default_factory=list[LootDrop])
    tags: dict[str, list[str]] = field(default_factory=dict[str, list[str]])

    def recipes_for(self, item: str) -> list[Recipe]:
        return [r for r in self.recipes if any(o.item == item for o in r.outputs)]

    def dropped_by(self, item: str) -> list[LootDrop]:
        return [d for d in self.drops if d.item == item]

    def tag_members(self, tag: str) -> list[str]:
        return list(self.tags.get(tag, []))


@dataclass
class PlannerSettings:
    mine_s_per_block: float = 6.0
    fetch_s_per_item: float = 0.05
    craft_s_per_batch: float = 2.0
    heuristic_penalty: float = 3.0
    manual_penalty_s: float = 600.0
    missing_machine_s: float = 900.0
    max_depth: int = 32
    mineable: Callable[[str], bool] = field(default=lambda _block: True)
    """Blocks the swarm may mine (profile rules can forbid some)."""


@dataclass
class _Option:
    cost: float
    """Per unit of the item."""
    kind: str
    recipe: Recipe | None = None
    process: ProcessType | None = None
    drop: LootDrop | None = None
    per_block: float = 0.0
    out_count: int = 1

    @property
    def label(self) -> str:
        if self.kind == "mine" and self.drop is not None:
            return f"mine:{self.drop.block}"
        return f"recipe:{self.recipe.id}" if self.recipe is not None else self.kind


@dataclass
class _Totals:
    raw: dict[str, int] = field(default_factory=dict[str, int])
    from_stock: dict[str, int] = field(default_factory=dict[str, int])
    machines: set[str] = field(default_factory=set[str])
    missing_machines: set[str] = field(default_factory=set[str])
    manual: set[str] = field(default_factory=set[str])
    unresolved: set[str] = field(default_factory=set[str])
    surplus: dict[str, int] = field(default_factory=dict[str, int])


def _add(d: dict[str, int], k: str, n: int) -> None:
    if n:
        d[k] = d.get(k, 0) + n


def _merged(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + v
    return out


class ProductionPlanner:
    def __init__(
        self,
        data: PlannerData,
        registry: ProcessRegistry,
        available_machines: Iterable[str] = (),
        settings: PlannerSettings | None = None,
    ) -> None:
        self.data = data
        self.registry = registry
        self.available = set(available_machines)
        """Machine types with a ready instance, plus turtle machine types some swarm turtle can act as."""
        self.settings = settings or PlannerSettings()
        self._process_types = registry.process_types()
        self._machine_types = registry.machine_types()
        self._cost_memo: dict[str, float] = {}
        self._stock_hint: dict[str, int] = {}
        """The stock at the start of `plan`: items in it cost a fetch in estimates."""

    # -- cost estimation

    def _process_for(self, r: Recipe) -> ProcessType | None:
        return self._process_types.get(r.process_type) or self._process_types.get(r.type)

    def _machine_for(self, p: ProcessType, visiting: frozenset[str] = frozenset()) -> tuple[str | None, bool, float]:
        """The machine type to use, whether one is available, and the extra cost of providing one if not: a placed
        machine costs its block item (one that can't be obtained rules the machine out)."""
        for t in p.machine_types:
            if t in self.available:
                return t, True, 0.0
        if not p.machine_types:
            return None, True, 0.0
        best: tuple[str | None, bool, float] = (p.machine_types[0], False, INF)
        for t in p.machine_types:
            mt = self._machine_types.get(t)
            if mt is None:
                continue
            # multiblocks come from blueprints and turtle machines from upgrades: no item cost to estimate
            item_cost = self.unit_cost(mt.block, visiting)[0] if mt.kind == "block" and mt.block else 0.0
            cost = self.settings.missing_machine_s + item_cost
            if cost < best[2]:
                best = (t, False, cost)
        return best

    def options(self, item: str, visiting: frozenset[str] = frozenset()) -> tuple[list[_Option], bool]:
        """Every way to make one `item`, cheapest first, and whether a cycle cut affected the result."""
        s = self.settings
        out: list[_Option] = []
        cut = False
        for d in self.data.dropped_by(item):
            if d.silk_touch is True or not s.mineable(d.block):
                continue
            per_block = (d.min + d.max) / 2 * d.chance
            if per_block <= 0:
                continue
            out.append(_Option(s.mine_s_per_block / per_block, "mine", drop=d, per_block=per_block))
        for r in self.data.recipes_for(item):
            if not r.plannable:
                continue
            made = sum(o.count for o in r.outputs if o.item == item and o.chance >= 1)
            if made <= 0:
                continue
            p = self._process_for(r)
            batch = s.craft_s_per_batch
            if r.duration_ticks:
                batch = max(batch, r.duration_ticks / 20)
            elif p is not None:
                batch = max(batch, p.time_s_per_item)
            if p is None or p.manual:
                batch += s.manual_penalty_s
            else:
                _mt, ok, extra = self._machine_for(p, visiting | {item})
                if not ok:
                    batch += extra
            inputs_cost = 0.0
            for ing in r.inputs:
                c, c_cut = self._ingredient_cost(ing, visiting | {item})
                cut = cut or c_cut
                inputs_cost += c * (ing.count if ing.consumed else ing.count / 8)
            if r.fluid_inputs:
                batch += s.manual_penalty_s
            cost = (batch + inputs_cost) / made
            if r.confidence == "heuristic":
                cost *= s.heuristic_penalty
            out.append(_Option(cost, "recipe", recipe=r, process=p, out_count=made))
        out.sort(
            key=lambda o: (o.cost, len(o.label), o.label)
        )  # ties: the base variant (`iron_ore`, not `deepslate_iron_ore`)
        return out, cut

    def unit_cost(self, item: str, visiting: frozenset[str] = frozenset()) -> tuple[float, bool]:
        if self._stock_hint.get(item, 0) > 0:
            return self.settings.fetch_s_per_item, False
        if item in self._cost_memo:
            return self._cost_memo[item], False
        if item in visiting or len(visiting) > self.settings.max_depth:
            return INF, True
        opts, cut = self.options(item, visiting)
        cost = opts[0].cost if opts else INF
        if not cut:
            self._cost_memo[item] = cost
        return cost, cut

    def _candidates(self, ing: Ingredient) -> list[str]:
        out: list[str] = []
        for o in ing.options:
            if isinstance(o, ItemRef):
                out.append(o.item)
            else:
                out.extend(self.data.tag_members(o.tag))
        return list(dict.fromkeys(out))

    def _ingredient_cost(self, ing: Ingredient, visiting: frozenset[str]) -> tuple[float, bool]:
        best, cut = INF, False
        for item in self._candidates(ing):
            c, c_cut = self.unit_cost(item, visiting)
            cut = cut or c_cut
            best = min(best, c)
        return best, cut

    def choose(self, ing: Ingredient, stock: dict[str, int], visiting: frozenset[str] = frozenset()) -> str | None:
        """A concrete item for an ingredient: the one most in stock (enough for the need), else the cheapest."""
        cands = self._candidates(ing)
        if not cands:
            return None
        in_stock = sorted((c for c in cands if stock.get(c, 0) > 0), key=lambda c: -stock.get(c, 0))
        if in_stock and stock.get(in_stock[0], 0) >= ing.count:
            return in_stock[0]
        priced = sorted(cands, key=lambda c: (self.unit_cost(c, visiting)[0], c))
        if self.unit_cost(priced[0], visiting)[0] < INF:
            return priced[0]
        return in_stock[0] if in_stock else priced[0]

    # -- expansion

    def plan(self, targets: dict[str, int], stock: dict[str, int] | None = None) -> ProductionPlan:
        pool = {k: v for k, v in (stock or {}).items() if v > 0}
        if pool != self._stock_hint:
            self._stock_hint = dict(pool)
            self._cost_memo.clear()
        totals = _Totals()
        steps: list[PlanStep] = []
        for item, count in targets.items():
            if count > 0:
                steps.extend(self._expand(item, count, frozenset(), pool, totals))
        return ProductionPlan(
            targets=dict(targets),
            steps=steps,
            raw=totals.raw,
            from_stock=totals.from_stock,
            machines=sorted(totals.machines),
            missing_machines=sorted(totals.missing_machines),
            manual=sorted(totals.manual),
            unresolved=sorted(totals.unresolved),
            est_time_s=round(sum(st.cost_s for st in steps), 1),
        )

    def _expand(
        self, item: str, count: int, visiting: frozenset[str], pool: dict[str, int], totals: _Totals
    ) -> list[PlanStep]:
        s = self.settings
        steps: list[PlanStep] = []
        take = min(pool.get(item, 0), count)
        if take:
            pool[item] -= take
            _add(totals.from_stock, item, take)
            steps.append(PlanStep(item=item, count=take, source="stock", cost_s=take * s.fetch_s_per_item))
        spare = min(totals.surplus.get(item, 0), count - take)
        if spare:
            totals.surplus[item] -= spare
            steps.append(PlanStep(item=item, count=spare, source="surplus", cost_s=spare * s.fetch_s_per_item))
        rest = count - take - spare
        if rest <= 0:
            return steps
        if item in visiting or len(visiting) > s.max_depth:
            totals.unresolved.add(item)
            steps.append(PlanStep(item=item, count=rest, source="missing", reason="recipe cycle"))
            return steps
        opts, _cut = self.options(item, visiting)
        opts = [o for o in opts if o.cost < INF]
        if not opts:
            totals.unresolved.add(item)
            steps.append(PlanStep(item=item, count=rest, source="missing", reason="no recipe, drop or stock"))
            return steps
        best = opts[0]
        alternatives = [o.label for o in opts[1:6]]
        if best.kind == "mine":
            assert best.drop is not None
            blocks = math.ceil(rest / best.per_block)
            _add(totals.raw, item, rest)
            steps.append(
                PlanStep(
                    item=item,
                    count=rest,
                    source="mine",
                    block=best.drop.block,
                    batches=blocks,
                    produced=rest,
                    cost_s=round(blocks * s.mine_s_per_block, 2),
                    alternatives=alternatives,
                )
            )
            return steps
        r, p = best.recipe, best.process
        assert r is not None
        batches = math.ceil(rest / best.out_count)
        produced = batches * best.out_count
        _add(totals.surplus, item, produced - rest)
        for o in r.outputs:
            if o.item != item and o.chance >= 1:
                _add(totals.surplus, o.item, o.count * batches)
        machine_type: str | None = None
        source = "recipe"
        reason: str | None = None
        if p is None or p.manual:
            source = "manual"
            reason = f"no automated process for {r.type}" if p is None else f"{p.id} is done by hand"
            totals.manual.add(r.id)
        else:
            machine_type, ok, _extra = self._machine_for(p, visiting | {item})
            if machine_type:
                totals.machines.add(machine_type)
                if not ok:
                    totals.missing_machines.add(machine_type)
        if r.fluid_inputs:
            source = "manual"
            reason = "needs fluids"
            totals.manual.add(r.id)
        inputs: list[PlanStep] = []
        choices: dict[str, str] = {}
        inner = visiting | {item}
        for idx, ing in enumerate(r.inputs):
            choice = self.choose(ing, _merged(pool, totals.surplus), inner)
            if choice is not None:
                choices[str(idx)] = choice
            if choice is None:
                totals.unresolved.add(f"#{'|'.join(ing.refs())}")
                inputs.append(
                    PlanStep(item="|".join(ing.refs()), count=ing.count, source="missing", reason="empty tag")
                )
                continue
            need = ing.count * batches if ing.consumed else ing.count
            inputs.extend(self._expand(choice, need, inner, pool, totals))
        fuel_item, fuel = self._fuel(p, batches, pool, inner, totals) if p is not None else (None, [])
        inputs.extend(fuel)
        own = batches * (r.duration_ticks / 20 if r.duration_ticks else s.craft_s_per_batch)
        steps.append(
            PlanStep(
                item=item,
                count=rest,
                source=source,  # pyright: ignore[reportArgumentType]
                recipe_id=r.id,
                process_type=p.id if p else None,
                machine_type=machine_type,
                batches=batches,
                produced=produced,
                cost_s=round(own + sum(i.cost_s for i in inputs), 2),
                reason=reason,
                choices=choices,
                fuel=fuel_item,
                inputs=inputs,
                alternatives=alternatives,
            )
        )
        return steps

    def _fuel(
        self, p: ProcessType, batches: int, pool: dict[str, int], visiting: frozenset[str], totals: _Totals
    ) -> tuple[str | None, list[PlanStep]]:
        if not p.fuel:
            return None, []
        ranked = sorted(
            p.fuel.items(),
            key=lambda kv: (
                0 if pool.get(kv[0], 0) + totals.surplus.get(kv[0], 0) >= math.ceil(batches / kv[1]) else 1,
                self.unit_cost(kv[0], visiting)[0] / kv[1],
            ),
        )
        item, per = ranked[0]
        return item, self._expand(item, math.ceil(batches / per), visiting, pool, totals)


def walk(steps: Iterable[PlanStep]) -> Iterable[PlanStep]:
    """Every step, depth first (inputs before the step that uses them)."""
    for st in steps:
        yield from walk(st.inputs)
        yield st
