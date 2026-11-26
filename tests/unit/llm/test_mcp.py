"""The MCP server: the tool listing, a call, and the `/mcp` endpoint."""

from __future__ import annotations

import json

from starlette.testclient import TestClient

from taas.app import build_services, create_app
from taas.core import Config, VirtualClock
from taas.llm import build_mcp, tools_for


async def test_every_mcp_tool_is_listed_with_its_schema(config: Config, vclock: VirtualClock) -> None:
    services = await build_services(config, vclock, configure_logging=False)
    async with services.running():
        server = build_mcp(lambda: services)
        listed = {t.name: t for t in await server.list_tools()}
        assert set(listed) == {t.name for t in tools_for("mcp")}
        cg = listed["create_goal"].input_schema
        assert {"swarm_id", "kind"} <= set(cg["required"]) and "params" in cg["properties"]
        assert "radius" in listed["world_summary"].input_schema["properties"]
        assert listed["exec_lua"].description

        await services.swarms.create("alpha")
        res = await server.call_tool("list_swarms", {})
        text = res.content[0].text  # type: ignore[union-attr]
        assert json.loads(text)[0]["name"] == "alpha"
        res = await server.call_tool("get_task", {"task_id": "missing"})
        assert json.loads(res.content[0].text)["error"]["code"] == "not_found"  # type: ignore[union-attr]


def test_the_http_endpoint_answers_initialize(config: Config) -> None:
    with TestClient(create_app(config=config)) as client:
        r = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            headers={"Accept": "application/json, text/event-stream", "Host": "192.168.1.20:8000"},
        )
        assert r.status_code == 200, r.text
        assert '"serverInfo"' in r.text and '"taas"' in r.text
