"""Production goals (IMPLEMENTATION_PLAN 6.4): `obtain_items` turns a production plan into a task graph;
`pursue_node` obtains the items a progression node (a quest) asks for.

The graph follows the storage-hub model: mining tasks unload into storage, every process task takes its inputs
from storage and stores its outputs, and an optional last pair of tasks delivers the targets to a container.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import Field

from taas.content import ItemTask
from taas.core import TaasModel, ValidationFailed
from taas.processes import PlanningService, PlanStep, ProcessRegistry, ProductionPlan
from taas.skills import TaskSpec
from taas.tasks.expanders import BASIC_EXPANDERS, ExpandContext, GoalExpander, expander


class ObtainItemsGoal(TaasModel):
    items: dict[str, int] = Field(min_length=1)
    """Item id → count."""
    use_stock: bool = True
    """Count what storage already holds (otherwise make everything)."""
    deliver_to: str | None = None
    """A container to put the items into at the end (they stay in storage otherwise)."""
    allow_manual: bool = True
    """Accept plans with manual steps (their tasks wait for the operator)."""


def _planning(ctx: ExpandContext) -> PlanningService:
    svc = getattr(ctx.services, "planning", None) if ctx.services is not None else None
    if svc is None:
        raise ValidationFailed("production planning isn't available (no content snapshot or processes service)")
    return svc


@dataclass
class _Mine:
    key: str
    also: list[str]
    blocks: int = 0
    items: dict[str, int] = field(default_factory=dict[str, int])


class _Builder:
    def __init__(self, registry: ProcessRegistry) -> None:
        self.registry = registry
        self.specs: list[TaskSpec] = []
        self.mining: dict[str, _Mine] = {}
        """Block → merged mining spec (one mining task per block)."""
        self.placing: dict[str, str] = {}
        """Machine type → key of its place_machine task."""
        self.producers: dict[str, list[str]] = {}
        """Item → keys of the tasks that put it into storage."""
        self.n = 0

    def key(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"

    def add(self, st: PlanStep, missing_machines: set[str]) -> str | None:
        """Adds the tasks for a step (inputs first). Returns the key later tasks depend on, if any."""
        deps = [k for k in (self.add(i, missing_machines) for i in st.inputs) if k]
        if st.source == "stock":
            return None
        if st.source == "surplus":
            made = self.producers.get(st.item, [])
            return made[-1] if made else None
        if st.source == "mine":
            assert st.block is not None
            m = self.mining.get(st.block)
            if m is None:
                also = sorted({a[5:] for a in st.alternatives if a.startswith("mine:")} - {st.block})
                m = _Mine(key=self.key("mine"), also=also)
                self.mining[st.block] = m
            m.blocks += st.batches
            m.items[st.item] = m.items.get(st.item, 0) + st.count
            self.producers.setdefault(st.item, []).append(f"{m.key}u")
            return f"{m.key}u"
        assert st.recipe_id is not None
        params: dict[str, Any] = {"recipe_id": st.recipe_id, "batches": st.batches, "inputs": dict(st.choices)}
        if st.fuel:
            params["fuel"] = st.fuel
        skill = "run_process"
        if st.source == "recipe" and st.process_type:
            proc = self.registry.process_type(st.process_type)
            if proc is not None and proc.skill:
                skill = proc.skill
        if st.source == "manual":
            params["expect"] = {st.item: st.count}
        if st.machine_type and st.machine_type in missing_machines:
            mt = self.registry.machine_type(st.machine_type)
            if mt is not None and mt.kind == "block":
                deps.append(self.placing.setdefault(st.machine_type, self.key("place")))
        key = self.key("make")
        self.producers.setdefault(st.item, []).append(key)
        verb = "Make" if st.source == "recipe" else "Hand-make"
        self.specs.append(
            TaskSpec(
                title=f"{verb} {st.count} {st.item} ({st.batches}x {st.recipe_id})",
                skill=skill,
                params=params,
                depends_on=sorted(set(deps)),
                key=key,
            )
        )
        return key

    def finish(self) -> list[TaskSpec]:
        head: list[TaskSpec] = []
        for block, m in self.mining.items():
            items = ", ".join(f"{v} {k}" for k, v in m.items.items())
            head.append(
                TaskSpec(
                    title=f"Mine {m.blocks} {block} (for {items})",
                    skill="mine_resource",
                    params={"block": block, "count": m.blocks, "also": m.also},
                    key=m.key,
                )
            )
            head.append(
                TaskSpec(
                    title=f"Unload {items}",
                    skill="unload",
                    depends_on=[m.key],
                    same_turtle_as=m.key,
                    key=f"{m.key}u",
                )
            )
        for machine_type, key in self.placing.items():
            mt = self.registry.machine_type(machine_type)
            block = mt.block if mt is not None else None
            deps = self.producers.get(block, []) if block else []
            head.append(
                TaskSpec(
                    title=f"Place a {mt.title if mt else machine_type}",
                    skill="place_machine",
                    params={"machine_type": machine_type},
                    depends_on=sorted(set(deps)),
                    key=key,
                )
            )
        return _topological([*head, *self.specs])


def _topological(specs: list[TaskSpec]) -> list[TaskSpec]:
    """Specs ordered so each comes after the ones it depends on (stable otherwise)."""
    out: list[TaskSpec] = []
    placed: set[str] = set()
    rest = list(specs)
    while rest:
        ready = [s for s in rest if all(d in placed for d in s.depends_on)]
        if not ready:
            raise ValidationFailed("the production plan has a dependency cycle")
        for s in ready:
            out.append(s)
            if s.key:
                placed.add(s.key)
        rest = [s for s in rest if s not in ready]
    return out


async def plan_tasks(p: ObtainItemsGoal, ctx: ExpandContext) -> tuple[ProductionPlan, list[TaskSpec]]:
    planning = _planning(ctx)
    if not ctx.has_storage:
        raise ValidationFailed("obtain_items needs a storage container for the swarm (the hub every task uses)")
    targets = dict(p.items)
    plan = await planning.plan(targets, ctx.swarm.id, use_stock=p.use_stock)
    missing = set(plan.missing_machines)
    extra: dict[str, int] = {}
    for t in missing:
        mt = planning.registry.machine_type(t)
        if mt is not None and mt.kind == "block" and mt.block:
            extra[mt.block] = 1
    if extra:
        plan = await planning.plan(
            {**extra, **{k: v + extra.get(k, 0) for k, v in targets.items()}}, ctx.swarm.id, use_stock=p.use_stock
        )
    if plan.unresolved:
        raise ValidationFailed(
            f"can't obtain {', '.join(plan.unresolved)}: no recipe, drop or stock",
            details={"unresolved": plan.unresolved, "plan": plan.model_dump(mode="json")},
        )
    if plan.manual and not p.allow_manual:
        raise ValidationFailed(f"the plan has manual steps ({', '.join(plan.manual)})", details={"manual": plan.manual})
    b = _Builder(planning.registry)
    for st in plan.steps:
        b.add(st, missing)
    specs = b.finish()
    if p.deliver_to:
        deps = [s.key for s in specs if s.key]
        specs.append(
            TaskSpec(
                title=f"Fetch {len(p.items)} item kinds for delivery",
                skill="fetch_items",
                params={"items": dict(p.items)},
                depends_on=deps,
                key="fetch",
            )
        )
        specs.append(
            TaskSpec(
                title=f"Deliver to {p.deliver_to}",
                skill="deliver",
                params={"container_id": p.deliver_to, "items": dict(p.items)},
                depends_on=["fetch"],
                same_turtle_as="fetch",
                key="deliver",
            )
        )
    return plan, specs


@expander(
    kind="obtain_items",
    params=ObtainItemsGoal,
    description="Get items into storage: plan from stock, mining and recipes, then mine, craft, smelt and place "
    "missing machines as needed.",
)
async def expand_obtain_items(p: ObtainItemsGoal, ctx: ExpandContext) -> list[TaskSpec]:
    _plan, specs = await plan_tasks(p, ctx)
    if not specs:
        raise ValidationFailed("everything is in storage already", details={"items": p.items})
    return specs


class PursueNodeGoal(TaasModel):
    node_id: str
    deliver_to: str | None = None
    use_stock: bool = True


@expander(
    kind="pursue_node",
    params=PursueNodeGoal,
    description="Obtain the items a progression node (quest) asks for; other task kinds stay with the operator.",
)
async def expand_pursue_node(p: PursueNodeGoal, ctx: ExpandContext) -> list[TaskSpec]:
    planning = _planning(ctx)
    node = await planning.content.node(p.node_id)
    targets: dict[str, int] = {}
    for t in node.tasks:
        if not isinstance(t, ItemTask):
            continue
        item = t.item
        if item is None and t.tag:
            item = await planning.cheapest(await planning.content.tag_members(t.tag), ctx.swarm.id)
        if item:
            targets[item] = targets.get(item, 0) + t.count
    if not targets:
        raise ValidationFailed(f"node {node.title or node.id} has no item tasks to automate")
    goal = ObtainItemsGoal(items=targets, deliver_to=p.deliver_to, use_stock=p.use_stock)
    return (await plan_tasks(goal, ctx))[1]


CORE_EXPANDERS: tuple[GoalExpander, ...] = (*BASIC_EXPANDERS, expand_obtain_items, expand_pursue_node)
"""Basic and production expanders (`taas.tasks.CORE_EXPANDERS` adds `build_blueprint`)."""
