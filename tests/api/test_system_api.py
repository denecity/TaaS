"""`/api/sim/*`, `/api/plugins`, `/api/settings`, `/api/topics`, `/firmware/*`, the frontend fallback."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import FastAPI

from taas.api import install_frontend, installer, ws_url
from taas.api.errors import install_error_handlers
from taas.core import Box, Vec3
from taas.simulation import SimRunRequest
from tests.api.conftest import Api
from tests.support.simswarm import add_turtle
from tests.support.worldhooks import reveal


async def test_settings_hide_the_key_and_persist(api: Api) -> None:
    c = api.client
    s = (await c.get("/api/settings")).json()
    assert s["llm"]["api_key_set"] is False and s["public_url"] == "http://testserver"
    r = await c.patch("/api/settings", json={"openrouter_api_key": "sk-test", "model": "m/x", "auto_repair": True})
    assert r.status_code == 200
    s = r.json()
    assert s["llm"] == {
        "api_key_set": True,
        "model": "m/x",
        "max_steps": s["llm"]["max_steps"],
        "auto_repair": True,
        "base_url": s["llm"]["base_url"],
    }
    assert "sk-test" not in r.text
    assert api.services.settings.llm.api_key == "sk-test"
    assert (await c.get("/api/llm/status")).json()["enabled"] is True
    r = await c.patch("/api/settings", json={"openrouter_api_key": ""})
    assert r.json()["llm"]["api_key_set"] is False
    assert (await c.patch("/api/settings", json={"sim_default_world": "nope"})).status_code == 422
    assert (await c.patch("/api/settings", json={"max_steps": 0})).status_code == 422


async def test_plugins_and_topics(api: Api) -> None:
    plugins = (await api.client.get("/api/plugins")).json()
    assert any(p["id"] == "minecraft" and p["builtin"] and p["active"] for p in plugins), plugins
    topics = {t["topic"]: t["payload"] for t in (await api.client.get("/api/topics")).json()}
    assert topics["task.updated"] == "TaskUpdated" and topics["llm.message"] == "LlmMessage"
    assert {"sim.run", "sim.live", "settings.updated", "llm.proposal", "world.delta"} <= set(topics)


async def test_openapi_has_every_topic_payload(api: Api) -> None:
    doc = (await api.client.get("/openapi.json")).json()
    schemas = doc["components"]["schemas"]
    for topic, model in doc["x-topics"].items():
        assert model in schemas, topic
    assert "/api/llm/chat" in doc["paths"] and "/api/sim/runs" in doc["paths"]


async def test_dry_run_leaves_the_real_world_alone(api: Api) -> None:
    c = api.client
    svc = api.services
    swarm = await svc.swarms.create("miners")
    await add_turtle(svc, api.sc, 1, Vec3(-2, 64, 0), swarm)
    reveal(svc.world, api.sim, Box(Vec3(-4, 58, -2), Vec3(4, 66, 4)))
    body = {
        "swarm_id": swarm.id,
        "kind": "mine_region",
        "params": {"x1": 0, "y1": 61, "z1": 0, "x2": 2, "y2": 63, "z2": 2},
    }
    goal = (await c.post("/api/goals", json=body)).json()["goal"]
    before = svc.world.cell_at(Vec3(1, 62, 1)).block.name

    run = await svc.simulations.run(SimRunRequest(goal_id=goal["id"]))
    assert run.status == "done", run
    assert [t.status for t in run.tasks] == ["done"]
    assert run.changed_cells >= 27
    assert run.turtles and run.turtles[0].moves > 0
    # nothing real changed: the goal is still a draft, the world model and the turtle are as they were
    assert svc.tasks.goal(goal["id"]).status == "draft"
    assert svc.world.cell_at(Vec3(1, 62, 1)).block.name == before
    assert api.sim.name(Vec3(1, 62, 1)) == before
    p = svc.fleet.get(1).pose
    assert p is not None and (p.x, p.y, p.z) == (-2, 64, 0)
    assert len([s for s in svc.swarms.all() if s.name == "miners"]) == 1

    listed = (await c.get("/api/sim/runs")).json()
    assert [r["id"] for r in listed] == [run.id]
    assert (await c.get(f"/api/sim/runs/{run.id}")).json()["status"] == "done"
    assert (await c.get("/api/sim/runs/nope")).status_code == 404
    r = await c.post("/api/sim/runs", json={"goal_id": "nope"})
    assert r.status_code == 404


async def test_dry_run_needs_turtles(api: Api) -> None:
    swarm = await api.services.swarms.create("empty")
    body = {
        "swarm_id": swarm.id,
        "kind": "mine_region",
        "params": {"x1": 0, "y1": 61, "z1": 0, "x2": 1, "y2": 63, "z2": 1},
    }
    goal = (await api.client.post("/api/goals", json=body)).json()["goal"]
    r = await api.client.post("/api/sim/runs", json={"goal_id": goal["id"]})
    assert r.status_code == 422 and "turtles" in r.json()["error"]["message"]


async def test_live_simulated_swarm(api: Api) -> None:
    c = api.client
    assert "flat" in (await c.get("/api/sim/worlds")).json()
    r = await c.post("/api/sim/live", json={"name": "demo", "turtles": 2, "world": "flat"})
    assert r.status_code == 201, r.text
    live = r.json()
    sid = live["swarm_id"]
    turtles = [t for t in (await c.get("/api/turtles")).json() if t["swarm_id"] == sid]
    assert len(turtles) == 2 and all(t["online"] and t["pose"] for t in turtles)
    assert {t["dim"] for t in turtles} == {"taas:sim_1"}  # apart from the real world model
    assert (await c.get(f"/api/swarms/{sid}")).json()["storage"]
    assert [s["swarm_id"] for s in (await c.get("/api/sim/live")).json()] == [sid]
    assert (await c.post("/api/sim/live", json={"world": "nope"})).status_code == 422
    assert (await c.delete(f"/api/sim/live/{sid}")).status_code == 204
    assert (await c.get("/api/sim/live")).json() == []
    assert (await c.get(f"/api/swarms/{sid}")).status_code == 404
    assert not [t for t in (await c.get("/api/turtles")).json() if t["id"] in live["turtle_ids"]]
    assert (await c.get("/api/containers")).json() == []
    assert (await c.delete(f"/api/sim/live/{sid}")).status_code == 404


async def test_firmware_installer(api: Api) -> None:
    r = await api.client.get("/firmware/install.lua")
    assert r.status_code == 200
    assert "{{PUBLIC_URL}}" not in r.text and "http://testserver" in r.text and "ws://testserver/ws/turtle" in r.text
    r = await api.client.get("/firmware/kinsky_turtle.lua")
    assert r.status_code == 200 and "PROTOCOL" in r.text
    assert (await api.client.get("/firmware/..%2Ftaas.toml")).status_code == 404
    assert (await api.client.get("/firmware/secret.lua")).status_code == 404
    assert ws_url("https://a.example/") == "wss://a.example/ws/turtle"
    assert ws_url("http://10.0.0.2:8000") == "ws://10.0.0.2:8000/ws/turtle"


def test_installer_template(tmp_path: Path) -> None:
    (tmp_path / "install.lua").write_text('local U = "{{PUBLIC_URL}}"\nlocal W = "{{WS_URL}}"\n', encoding="utf-8")
    out = installer("https://taas.example/", tmp_path)
    assert out == 'local U = "https://taas.example"\nlocal W = "wss://taas.example/ws/turtle"\n'


async def test_frontend_fallback(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "assets" / "a.js").write_text("x", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    app = FastAPI()
    install_error_handlers(app)
    install_frontend(app, dist)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/")).text == "<html>app</html>"
        assert (await c.get("/fleet/turtle/3")).text == "<html>app</html>"  # client-side route
        r = await c.get("/assets/a.js")
        assert r.text == "x" and "immutable" in r.headers["cache-control"]
        assert (await c.get("/../secret.txt")).text != "no"
        assert (await c.get("/api/nope")).status_code == 404
        assert (await c.get("/mcp")).status_code == 404
    empty = FastAPI()
    install_frontend(empty, tmp_path / "missing")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=empty), base_url="http://t") as c:
        r = await c.get("/")
        assert r.status_code == 404 and "isn't built" in r.text
