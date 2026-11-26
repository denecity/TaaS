"""The MCP server (ARCHITECTURE 16.1): every tool for the `mcp` role over streamable HTTP at `/mcp`.

The tools are the same definitions the OpenRouter chat uses. Each one gets a signature built from its parameter
model, so MCP clients see the real argument schema; the arguments are validated again by the tool itself.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

import taas
from taas.llm.tools import ToolDef, tools_for

INSTRUCTIONS = (
    "TaaS controls ComputerCraft turtle swarms. Look at turtles, swarms and the world model; create goals (they "
    "become draft task graphs), dry-run them in the simulator, commit them, and repair blocked tasks. Coordinates are "
    "Minecraft block coordinates; headings are 0 north, 1 east, 2 south, 3 west."
)


def _signature(t: ToolDef) -> inspect.Signature:
    params: list[inspect.Parameter] = []
    for name, f in t.params.model_fields.items():
        default = inspect.Parameter.empty if f.is_required() else f.get_default(call_default_factory=True)
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=f.annotation))
    return inspect.Signature(params, return_annotation=str)


def _wrap(t: ToolDef, services: Callable[[], Any]) -> Callable[..., Any]:
    async def run(**kwargs: Any) -> str:
        result = await t.call(services(), kwargs)
        return json.dumps(result, default=str)

    sig = _signature(t)
    run.__signature__ = sig  # type: ignore[attr-defined]
    run.__annotations__ = {p.name: p.annotation for p in sig.parameters.values()} | {"return": str}
    run.__name__ = t.name
    run.__doc__ = t.description
    return run


def build_mcp(services: Callable[[], Any]) -> MCPServer[Any]:
    server: MCPServer[Any] = MCPServer(name="taas", instructions=INSTRUCTIONS, version=taas.__version__)
    for t in tools_for("mcp"):
        server.add_tool(_wrap(t, services), name=t.name, description=t.description, structured_output=False)
    return server


def install_mcp(app: FastAPI, server: MCPServer[Any]) -> None:
    """Adds the streamable HTTP endpoint `/mcp` to the app (the app's lifespan runs `server.session_manager`).

    No authentication (TaaS has none by design), so no DNS-rebinding host check either: the server is reached by LAN
    addresses and tunnels."""
    inner = server.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.router.routes.extend(inner.routes)


__all__ = ["build_mcp", "install_mcp"]
