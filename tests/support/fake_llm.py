"""A scripted OpenRouter: `httpx.MockTransport` answering `/chat/completions` from a list of replies."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

Reply = dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]]


def call(name: str, args: dict[str, Any] | None = None, *, call_id: str | None = None) -> dict[str, Any]:
    """An assistant message with one tool call."""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id or f"call_{name}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args or {})},
            }
        ],
    }


def say(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


class FakeOpenRouter:
    def __init__(self, replies: list[Reply]) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions"), request.url
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(request.headers)
        if not self.replies:
            return httpx.Response(500, json={"error": "the script ran out"})
        r = self.replies.pop(0)
        msg = r(body) if callable(r) else r
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    def tool_results(self, i: int) -> list[dict[str, Any]]:
        """The tool messages request `i` sent back (the results of the previous reply's calls)."""
        return [m for m in self.requests[i]["messages"] if m["role"] == "tool"]


__all__ = ["FakeOpenRouter", "call", "say"]
