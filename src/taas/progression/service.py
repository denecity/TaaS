"""ProgressionService: per-swarm status of progression nodes (IMPLEMENTATION_PLAN 5.6).

A node is `done` when set manually, or (for nodes whose tasks are all item tasks) when the swarm's stock covers
every task. Stock comes from a provider hook that `processes.StockService` fills (storage contents plus turtle
inventories). A node is `available` when every dependency is done, otherwise `locked`. Quest data is read-only.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import Field

from taas.content import ContentService, ItemTask, ProgressionNode
from taas.core import Bus, Clock, NotFound, TaasModel
from taas.db import Repositories

NodeState = Literal["done", "available", "locked"]
ManualStatus = Literal["done", "not_done"]
StockProvider = Callable[[str], Awaitable[dict[str, int]]]
"""swarm id → item id → count."""


class TaskProgress(TaasModel):
    item: str | None = None
    tag: str | None = None
    have: int = 0
    need: int = 1


class NodeStatus(TaasModel):
    node_id: str
    state: NodeState
    manual: ManualStatus | None = None
    inferred_done: bool = False
    items: list[TaskProgress] = Field(default_factory=list)


class ProgressionStatusChanged(TaasModel):
    swarm_id: str
    node_id: str
    manual: ManualStatus | None


PROGRESSION_TOPICS = {"progression.status_changed": ProgressionStatusChanged}


class ProgressionService:
    def __init__(self, clock: Clock, bus: Bus, repos: Repositories, content: ContentService) -> None:
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.content = content
        self.stock_provider: StockProvider | None = None
        bus.register_topics(PROGRESSION_TOPICS)

    async def nodes(self, source: str | None = None) -> list[ProgressionNode]:
        return await self.content.nodes(source)

    async def set_status(self, swarm_id: str, node_id: str, status: ManualStatus | None) -> None:
        await self.content.node(node_id)  # NotFound for unknown nodes
        if status is None:
            await self.repos.progression.clear(swarm_id, node_id)
        else:
            await self.repos.progression.set(swarm_id, node_id, status, t=self.clock.now_ms())
        self.bus.publish(
            "progression.status_changed", ProgressionStatusChanged(swarm_id=swarm_id, node_id=node_id, manual=status)
        )

    async def _have(self, stock: dict[str, int], task: ItemTask) -> int:
        if task.item:
            return stock.get(task.item, 0)
        if task.tag:
            members = await self.content.tag_members(task.tag)
            return sum(stock.get(m, 0) for m in members)
        return 0

    async def status(self, swarm_id: str, source: str | None = None) -> list[NodeStatus]:
        nodes = await self.content.nodes(source)
        manual = await self.repos.progression.for_swarm(swarm_id)
        stock = await self.stock_provider(swarm_id) if self.stock_provider is not None else {}
        out: dict[str, NodeStatus] = {}
        for n in nodes:
            items: list[TaskProgress] = []
            item_tasks = [t for t in n.tasks if isinstance(t, ItemTask)]
            for t in item_tasks:
                items.append(TaskProgress(item=t.item, tag=t.tag, have=await self._have(stock, t), need=t.count))
            inferred = bool(n.tasks) and len(item_tasks) == len(n.tasks) and all(p.have >= p.need for p in items)
            m = manual.get(n.id)
            ms: ManualStatus | None = m if m in ("done", "not_done") else None  # pyright: ignore[reportAssignmentType]
            out[n.id] = NodeStatus(node_id=n.id, state="locked", manual=ms, inferred_done=inferred, items=items)
        for n in nodes:
            st = out[n.id]
            if st.manual == "done" or (st.manual is None and st.inferred_done):
                st.state = "done"
        for n in nodes:
            st = out[n.id]
            if st.state != "done" and all(out[d].state == "done" for d in n.dependencies if d in out):
                st.state = "available"
        return [out[n.id] for n in nodes]

    async def node_status(self, swarm_id: str, node_id: str) -> NodeStatus:
        node = await self.content.node(node_id)
        for st in await self.status(swarm_id, node.source):
            if st.node_id == node_id:
                return st
        raise NotFound(f"unknown progression node {node_id}")
