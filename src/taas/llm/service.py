"""LlmService (ARCHITECTURE 16.2): the operator chat, the planner (request → draft goal), repair proposals for
blocked tasks, and single model steps for `llm_drive`.

Repair runs on its own when `auto_repair` is on (Settings) for tasks that become `blocked` or fail their last
attempt, and whenever the operator asks. Its result is a `Proposal` (a graph patch with a reason), applied right
away only for swarms whose policy says so (`llm_repair_apply`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Literal

import httpx
from pydantic import Field

from taas.core import Bus, Clock, Envelope, NotFound, TaasModel, Vec3, new_id
from taas.db import SettingsService
from taas.llm import prompts
from taas.llm.openrouter import LLM_TOPICS, ChatLoop, ChatMessage, ChatResult, OpenRouterClient
from taas.llm.tools import ToolDef, tools_for
from taas.tasks import GraphPatch, TaskUpdated

log = logging.getLogger("taas.llm")

ProposalStatus = Literal["proposed", "applied", "rejected", "failed"]


class Proposal(TaasModel):
    id: str
    task_id: str
    graph_id: str
    goal_id: str
    swarm_id: str
    patch: GraphPatch
    reason: str = ""
    status: ProposalStatus = "proposed"
    created_at: int = 0
    error: str | None = None
    answer: str | None = None


class ProposalUpdated(TaasModel):
    proposal: Proposal


class LlmStatus(TaasModel):
    enabled: bool
    model: str
    auto_repair: bool
    max_steps: int
    tools: list[str]


class PlanResult(TaasModel):
    chat: ChatResult
    goal_ids: list[str] = Field(default_factory=list)


class _ProposeParams(TaasModel):
    patch: GraphPatch
    reason: str = ""


TOPICS: dict[str, type[TaasModel]] = {**LLM_TOPICS, "llm.proposal": ProposalUpdated}


class LlmService:
    def __init__(
        self, clock: Clock, bus: Bus, settings: SettingsService, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.clock = clock
        self.bus = bus
        self.settings = settings
        self.client = OpenRouterClient(lambda: settings.llm, transport=transport)
        self.loop = ChatLoop(self.client, bus, clock)
        self.svc: Any = None
        self.proposals: dict[str, Proposal] = {}  # TODO(BACKLOG-21): keep across restarts
        self._repairing: set[str] = set()
        self._jobs: set[asyncio.Task[Any]] = set()
        self._unsub: Any = None
        bus.register_topics(TOPICS)

    def bind(self, svc: Any) -> None:
        """The services tools call (set once everything is constructed)."""
        self.svc = svc

    async def start(self) -> None:
        self._unsub = self.bus.subscribe_callback("task.updated", self._on_task)

    async def stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
        for j in list(self._jobs):
            j.cancel()
        for j in list(self._jobs):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await j

    def status(self) -> LlmStatus:
        s = self.settings.llm
        return LlmStatus(
            enabled=s.enabled,
            model=s.model,
            auto_repair=s.auto_repair,
            max_steps=s.max_steps,
            tools=sorted(t.name for t in tools_for("chat")),
        )

    # -- roles

    async def chat(self, messages: list[ChatMessage], *, session_id: str | None = None) -> ChatResult:
        convo = [ChatMessage(role="system", content=prompts.CHAT), *[m for m in messages if m.role != "system"]]
        return await self.loop.run(
            session_id or new_id("chat"), convo, tools_for("chat"), self.svc, max_steps=self.settings.llm.max_steps
        )

    async def plan(self, prompt: str, swarm_id: str | None = None) -> PlanResult:
        user = prompt if swarm_id is None else f"Swarm: {swarm_id}\n\n{prompt}"
        convo = [ChatMessage(role="system", content=prompts.PLANNER), ChatMessage(role="user", content=user)]
        tools = [t for t in tools_for("planner") if not t.dangerous]
        res = await self.loop.run(new_id("plan"), convo, tools, self.svc, max_steps=self.settings.llm.max_steps)
        goals: list[str] = []
        for c in res.tool_calls:
            r = c.get("result")
            if c.get("name") == "create_goal" and isinstance(r, dict) and "goal" in r:
                goals.append(str(r["goal"]["id"]))  # pyright: ignore[reportUnknownArgumentType]
        return PlanResult(chat=res, goal_ids=goals)

    async def repair(self, task_id: str) -> Proposal:
        """Asks the model for a fix of a blocked or failed task; returns the proposal (applied if allowed)."""
        svc = self.svc
        task = svc.tasks.task(task_id)
        goal = svc.tasks.goal_of(task)
        graph = svc.tasks.graph(task.graph_id)
        proposal = Proposal(
            id=new_id("prop"),
            task_id=task.id,
            graph_id=graph.id,
            goal_id=goal.id,
            swarm_id=task.swarm_id,
            patch=GraphPatch(base_version=graph.version),
            created_at=self.clock.now_ms(),
        )
        captured: list[_ProposeParams] = []

        async def propose(_svc: Any, p: _ProposeParams) -> Any:
            captured.append(p)
            return {"ok": True, "note": "recorded; you can stop now"}

        tools = [t for t in tools_for("repair") if not t.dangerous]
        tools.append(
            ToolDef(
                name="propose_patch",
                description="Record the fix: a GraphPatch for the task's graph and a short reason.",
                params=_ProposeParams,
                fn=propose,
                roles=frozenset({"repair"}),
            )
        )
        turtle_id = task.assigned_turtle or task.last_turtle
        turtle = svc.fleet.find(turtle_id) if turtle_id is not None else None
        world = None
        hint = task.position_hint or ((turtle.pose.x, turtle.pose.y, turtle.pose.z) if turtle and turtle.pose else None)
        if hint is not None:
            world = await _world_near(svc, Vec3(*hint))
        context = prompts.repair_context(
            {**task.model_dump(mode="json"), "graph_version": graph.version, "goal": goal.title},
            turtle.model_dump(mode="json") if turtle else None,
            world,
        )
        convo = [ChatMessage(role="system", content=prompts.REPAIR), ChatMessage(role="user", content=context)]
        try:
            res = await self.loop.run(proposal.id, convo, tools, svc, max_steps=self.settings.llm.max_steps)
        except Exception as e:
            proposal = proposal.model_copy(update={"status": "failed", "error": str(e)})
            self._save(proposal)
            raise
        if not captured:
            proposal = proposal.model_copy(
                update={"status": "failed", "error": "the model proposed nothing", "answer": res.answer}
            )
            self._save(proposal)
            return proposal
        p = captured[-1]
        proposal = proposal.model_copy(update={"patch": p.patch, "reason": p.reason, "answer": res.answer})
        self._save(proposal)
        swarm = svc.swarms.find(task.swarm_id)
        if swarm is not None and swarm.policies.llm_repair_apply and p.patch.ops:
            proposal = await self.apply(proposal.id)
        return proposal

    # -- proposals

    def list_proposals(self, status: str | None = None) -> list[Proposal]:
        out = [p for p in self.proposals.values() if status is None or p.status == status]
        return sorted(out, key=lambda p: (p.created_at, p.id), reverse=True)

    def proposal(self, proposal_id: str) -> Proposal:
        p = self.proposals.get(proposal_id)
        if p is None:
            raise NotFound(f"proposal {proposal_id} not found")
        return p

    async def apply(self, proposal_id: str) -> Proposal:
        p = self.proposal(proposal_id)
        svc = self.svc
        try:
            if p.patch.ops:
                await svc.tasks.patch(p.graph_id, p.patch, author="llm", created_by="llm")
            t = svc.tasks.find_task(p.task_id)
            if t is not None and t.status in ("blocked", "failed"):
                await svc.tasks.retry_task(t.id)
        except Exception as e:
            p = p.model_copy(update={"status": "failed", "error": str(e)})
            self._save(p)
            return p
        p = p.model_copy(update={"status": "applied", "error": None})
        self._save(p)
        return p

    def reject(self, proposal_id: str) -> Proposal:
        p = self.proposal(proposal_id).model_copy(update={"status": "rejected"})
        self._save(p)
        return p

    def _save(self, p: Proposal) -> None:
        self.proposals[p.id] = p
        self.bus.publish("llm.proposal", ProposalUpdated(proposal=p))

    # -- auto repair

    def _on_task(self, env: Envelope) -> None:
        payload = env.payload
        if not isinstance(payload, TaskUpdated) or self.svc is None:
            return
        t = payload.task
        if not self.settings.llm.auto_repair or not self.settings.llm.enabled:
            return
        last_try = t.status == "failed" and t.attempts >= t.max_attempts
        if t.status != "blocked" and not last_try:
            return
        if payload.previous_status == t.status or t.id in self._repairing:
            return
        self._repairing.add(t.id)

        async def run() -> None:
            try:
                await self.repair(t.id)
            except Exception:
                log.warning("automatic repair of %s failed", t.id, exc_info=True)
            finally:
                self._repairing.discard(t.id)

        job = asyncio.get_running_loop().create_task(run(), name=f"llm-repair-{t.id}")
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    # -- llm_drive

    async def step(self, messages: list[ChatMessage], tools: list[ToolDef]) -> ChatMessage:
        """One model call (the `llm_drive` skill runs its own loop)."""
        return await self.client.complete(messages, tools)


async def _world_near(svc: Any, at: Vec3) -> dict[str, Any] | None:
    from taas.llm.tools import RegionParams, world_summary

    try:
        return await world_summary(svc, RegionParams(x=at.x, y=at.y, z=at.z, radius=4))
    except Exception:
        return None


__all__ = ["LlmService", "LlmStatus", "PlanResult", "Proposal", "ProposalUpdated"]
