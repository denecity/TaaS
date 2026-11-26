"""PlanningService: production plans against the active snapshot, the swarm's stock and its machines
(IMPLEMENTATION_PLAN 6.3)."""

from __future__ import annotations

from taas.content import ContentService
from taas.core import Vec3
from taas.fleet import FleetService
from taas.processes.machines import MachineService
from taas.processes.models import ProductionPlan
from taas.processes.planner import PlannerSettings, ProductionPlanner, StoreData
from taas.processes.registry import ProcessRegistry
from taas.processes.stock import StockService


class PlanningService:
    def __init__(
        self,
        content: ContentService,
        registry: ProcessRegistry,
        machines: MachineService,
        stock: StockService,
        fleet: FleetService,
        *,
        settings: PlannerSettings | None = None,
    ) -> None:
        self.content = content
        self.registry = registry
        self.machines = machines
        self.stock = stock
        self.fleet = fleet
        self.settings = settings or PlannerSettings()

    def available_machine_types(self, swarm_id: str | None) -> set[str]:
        """Machine types with a ready instance, plus turtle machine types some swarm turtle qualifies for."""
        out = {m.type for m in self.machines.list(swarm_id=swarm_id) if m.status in ("ready", "busy")}
        turtles = [t for t in self.fleet.all() if swarm_id is None or t.swarm_id == swarm_id]
        for mt in self.registry.machine_types().values():
            if mt.kind == "turtle" and any(mt.requires_capabilities <= set(t.capabilities) for t in turtles):
                out.add(mt.id)
        return out

    def planner(self, swarm_id: str | None) -> ProductionPlanner:
        return ProductionPlanner(
            StoreData(self.content.store()),
            self.registry,
            self.available_machine_types(swarm_id),
            self.settings,
        )

    async def plan(
        self, targets: dict[str, int], swarm_id: str | None = None, *, use_stock: bool = True
    ) -> ProductionPlan:
        stock = await self.stock.for_swarm(swarm_id, include_turtles=False) if use_stock else {}
        planner = self.planner(swarm_id)
        return await self.content.run(planner.plan, targets, stock)

    async def cheapest(self, items: list[str], swarm_id: str | None = None) -> str | None:
        """The item that is cheapest to obtain (stock not counted), e.g. for a tag a quest asks for."""
        if not items:
            return None
        planner = self.planner(swarm_id)

        def costs() -> dict[str, float]:
            return {i: planner.unit_cost(i)[0] for i in items}

        c = await self.content.run(costs)
        return min(items, key=lambda i: (c[i], i))

    def nearest_machine(self, type_ids: list[str], swarm_id: str | None, near: Vec3 | None) -> str | None:
        m = self.machines.ready(type_ids, swarm_id, near)
        return m.id if m else None
