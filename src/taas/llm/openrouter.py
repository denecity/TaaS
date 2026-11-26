"""OpenRouter chat with tool calling (ARCHITECTURE 16.2): an OpenAI-compatible `/chat/completions` client and the
loop that runs tool calls until the model answers, with a step budget.

Each message (the model's text, its tool calls, the tool results) is published on `llm.message` as it happens, so
the console sees the conversation while it runs.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from typing import Any, Literal

import httpx
from pydantic import Field

from taas.core import Bus, Clock, TaasError, TaasModel
from taas.db import LlmSettings
from taas.llm.tools import ToolDef

log = logging.getLogger("taas.llm")
REQUEST_TIMEOUT_S = 120.0
MAX_TOOL_RESULT_CHARS = 24_000


class LlmUnavailable(TaasError):
    default_code = "llm_unavailable"
    http_status = 503


class LlmError(TaasError):
    default_code = "llm_error"
    http_status = 502


class ChatMessage(TaasModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    def wire(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class LlmMessage(TaasModel):
    """Published on `llm.message`."""

    session_id: str
    role: str
    message: ChatMessage
    step: int = 0


LLM_TOPICS: dict[str, type[TaasModel]] = {"llm.message": LlmMessage}


class ChatResult(TaasModel):
    session_id: str
    messages: list[ChatMessage]
    steps: int
    stopped: Literal["answered", "step_budget", "error"] = "answered"
    answer: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    """Every call made: `{"name", "arguments", "result"}`."""


class OpenRouterClient:
    """`POST {base_url}/chat/completions`. `transport` replaces the network in tests."""

    def __init__(
        self, settings: Callable[[], LlmSettings], *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self.transport = transport

    async def complete(self, messages: Sequence[ChatMessage], tools: Sequence[ToolDef]) -> ChatMessage:
        s = self.settings()
        if not s.api_key:
            raise LlmUnavailable("no OpenRouter API key is set (Settings → LLM)")
        body: dict[str, Any] = {"model": s.model, "messages": [m.wire() for m in messages]}
        if tools:
            body["tools"] = [t.openai() for t in tools]
            body["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {s.api_key}", "X-Title": "TaaS"}
        async with httpx.AsyncClient(transport=self.transport, timeout=REQUEST_TIMEOUT_S) as http:
            try:
                r = await http.post(f"{s.base_url.rstrip('/')}/chat/completions", json=body, headers=headers)
            except httpx.HTTPError as e:
                raise LlmError(f"OpenRouter request failed: {e}") from None
        if r.status_code != 200:
            raise LlmError(f"OpenRouter answered {r.status_code}: {r.text[:500]}", details={"status": r.status_code})
        data = r.json()
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LlmError("OpenRouter sent no message", details={"body": str(data)[:500]}) from None
        return ChatMessage(role="assistant", content=msg.get("content"), tool_calls=msg.get("tool_calls") or None)


class ChatLoop:
    def __init__(self, client: OpenRouterClient, bus: Bus, clock: Clock) -> None:
        self.client = client
        self.bus = bus
        self.clock = clock

    def _emit(self, session_id: str, m: ChatMessage, step: int) -> None:
        self.bus.publish("llm.message", LlmMessage(session_id=session_id, role=m.role, message=m, step=step))

    async def run(
        self,
        session_id: str,
        messages: list[ChatMessage],
        tools: Sequence[ToolDef],
        svc: Any,
        *,
        max_steps: int,
    ) -> ChatResult:
        """Sends the conversation, runs every tool call the model makes, and repeats until it answers without
        tool calls or `max_steps` model calls were made."""
        by_name = {t.name: t for t in tools}
        msgs = list(messages)
        calls: list[dict[str, Any]] = []
        for m in msgs:
            if m.role == "user":
                self._emit(session_id, m, 0)
        for step in range(1, max_steps + 1):
            reply = await self.client.complete(msgs, tools)
            msgs.append(reply)
            self._emit(session_id, reply, step)
            if not reply.tool_calls:
                return ChatResult(
                    session_id=session_id, messages=msgs, steps=step, answer=reply.content, tool_calls=calls
                )
            for tc in reply.tool_calls:
                fn = tc.get("function") or {}
                name = str(fn.get("name", ""))
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError as e:
                    args, result = {}, {"error": {"code": "bad_arguments", "message": str(e)}}
                else:
                    t = by_name.get(name)
                    if t is None:
                        result = {"error": {"code": "unknown_tool", "message": f"no tool {name!r}"}}
                    else:
                        result = await t.call(svc, args if isinstance(args, dict) else {})
                calls.append({"name": name, "arguments": args, "result": result})
                text = json.dumps(result, default=str)
                if len(text) > MAX_TOOL_RESULT_CHARS:
                    text = text[:MAX_TOOL_RESULT_CHARS] + "...(truncated)"
                tm = ChatMessage(role="tool", tool_call_id=str(tc.get("id", "")), name=name, content=text)
                msgs.append(tm)
                self._emit(session_id, tm, step)
        return ChatResult(
            session_id=session_id, messages=msgs, steps=max_steps, stopped="step_budget", tool_calls=calls
        )


__all__ = [
    "LLM_TOPICS",
    "ChatLoop",
    "ChatMessage",
    "ChatResult",
    "LlmError",
    "LlmMessage",
    "LlmUnavailable",
    "OpenRouterClient",
]
