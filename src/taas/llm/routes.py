"""`/api/llm/*` (ARCHITECTURE 13.3): status, operator chat, the planner, repair proposals.

The llm package builds its own router (the api package sits beside it and can't import it); the app includes it
under `/api` with the others.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from taas.core import TaasModel
from taas.llm.openrouter import ChatMessage, ChatResult
from taas.llm.service import LlmService, LlmStatus, PlanResult, Proposal


def get_llm(request: Request) -> LlmService:
    svc: Any = request.app.state.services
    return svc.llm


Llm = Annotated[LlmService, Depends(get_llm)]


class ChatRequest(TaasModel):
    messages: list[ChatMessage] = Field(min_length=1)
    session_id: str | None = None


class PlanRequest(TaasModel):
    prompt: str = Field(min_length=1, max_length=8000)
    swarm_id: str | None = None


def build_llm_router() -> APIRouter:
    router = APIRouter(prefix="/llm", tags=["llm"])

    @router.get("/status")
    async def status(llm: Llm) -> LlmStatus:  # pyright: ignore[reportUnusedFunction]
        return llm.status()

    @router.post("/chat")
    async def chat(body: ChatRequest, llm: Llm) -> ChatResult:  # pyright: ignore[reportUnusedFunction]
        return await llm.chat(body.messages, session_id=body.session_id)

    @router.post("/plan")
    async def plan(body: PlanRequest, llm: Llm) -> PlanResult:  # pyright: ignore[reportUnusedFunction]
        return await llm.plan(body.prompt, body.swarm_id)

    @router.post("/repair/{task_id}")
    async def repair(task_id: str, llm: Llm) -> Proposal:  # pyright: ignore[reportUnusedFunction]
        return await llm.repair(task_id)

    @router.get("/proposals")
    async def proposals(llm: Llm, status: str | None = None) -> list[Proposal]:  # pyright: ignore[reportUnusedFunction]
        return llm.list_proposals(status)

    @router.get("/proposals/{proposal_id}")
    async def proposal(proposal_id: str, llm: Llm) -> Proposal:  # pyright: ignore[reportUnusedFunction]
        return llm.proposal(proposal_id)

    @router.post("/proposals/{proposal_id}/apply")
    async def apply(proposal_id: str, llm: Llm) -> Proposal:  # pyright: ignore[reportUnusedFunction]
        return await llm.apply(proposal_id)

    @router.post("/proposals/{proposal_id}/reject")
    async def reject(proposal_id: str, llm: Llm) -> Proposal:  # pyright: ignore[reportUnusedFunction]
        return llm.reject(proposal_id)

    return router


__all__ = ["ChatRequest", "PlanRequest", "build_llm_router", "get_llm"]
