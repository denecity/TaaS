"""`/api/content/*`, `/api/progression/*`, machines, process types and `/api/plan`."""

from __future__ import annotations

from tests.api.conftest import Api
from tests.support.production import SNAP_ID, write_snapshot


async def activate(api: Api) -> None:
    write_snapshot(api.services.config.data_dir / "content")
    r = await api.client.post(f"/api/content/snapshots/{SNAP_ID}/activate")
    assert r.status_code == 200, r.text
    assert r.json()["active"]["id"] == SNAP_ID


async def test_without_content(api: Api) -> None:
    c = api.client
    status = (await c.get("/api/content")).json()
    assert status["active"] is None and status["importing"] is False
    assert (await c.get("/api/content/snapshots")).json() == []
    assert (await c.post("/api/content/snapshots/nope/activate")).status_code == 404
    r = await c.get("/api/content/items", params={"q": "torch"})
    assert r.status_code == 404  # no active snapshot to search
    r = await c.post("/api/content/import", json={"force": False, "activate": True})
    assert r.status_code == 202 and r.json()["importing"] is True  # runs in the background (and fails: no client)


async def test_items_recipes_and_tags(api: Api) -> None:
    c = api.client
    await activate(api)
    assert [s["id"] for s in (await c.get("/api/content/snapshots")).json()] == [SNAP_ID]
    found = (await c.get("/api/content/items", params={"q": "torch"})).json()
    assert "minecraft:torch" in [i["id"] for i in found]
    detail = (await c.get("/api/content/items/minecraft:torch")).json()
    assert detail["item"]["id"] == "minecraft:torch" and detail["recipes"]
    rid = detail["recipes"][0]["id"]
    assert (await c.get(f"/api/content/recipes/{rid}")).json()["id"] == rid
    uses = (await c.get("/api/content/uses/minecraft:stick")).json()
    assert any(r["id"] == rid for r in uses)
    types = (await c.get("/api/content/recipe-types")).json()
    assert types.get("minecraft:crafting_shaped", 0) + types.get("minecraft:crafting_shapeless", 0) > 0
    assert (await c.get("/api/content/recipes", params={"limit": 2})).status_code == 200
    planks = (await c.get("/api/content/tags/minecraft:planks")).json()
    assert "minecraft:oak_planks" in planks
    assert (await c.get("/api/content/items/minecraft:nope")).status_code == 404
    assert (await c.get("/api/content/recipes/nope:nope")).status_code == 404
    assert isinstance((await c.get("/api/content/report")).json(), list)
    assert isinstance((await c.get("/api/content/mods")).json(), list)


async def test_progression_machines_and_plan(api: Api) -> None:
    c = api.client
    await activate(api)
    swarm = await api.services.swarms.create("makers")
    nodes = (await c.get("/api/progression/nodes")).json()
    assert isinstance(nodes, list)
    if nodes:
        nid = nodes[0]["id"]
        assert (await c.get(f"/api/progression/nodes/{nid}")).json()["id"] == nid
        r = await c.put(f"/api/swarms/{swarm.id}/progression/{nid}", json={"status": "done"})
        assert r.status_code == 200
    assert isinstance((await c.get(f"/api/swarms/{swarm.id}/progression")).json(), list)
    assert (await c.get("/api/progression/nodes/nope")).status_code == 404

    types = (await c.get("/api/machine-types")).json()
    assert types, "the minecraft plugin registers machine types"
    assert isinstance((await c.get("/api/process-types")).json(), list)
    furnace = next(t["id"] for t in types if t["id"].endswith("furnace"))
    body = {"type": furnace, "x": 3, "y": 64, "z": 3, "swarm_id": swarm.id, "label": "m1"}
    r = await c.post("/api/machines", json=body)
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    assert (await c.get("/api/machines", params={"swarm_id": swarm.id})).json()[0]["id"] == mid
    assert (await c.patch(f"/api/machines/{mid}", json={"label": "m2"})).json()["label"] == "m2"
    assert (await c.post("/api/machines", json={**body, "type": "nope:nope"})).status_code in (404, 422)
    assert (await c.delete(f"/api/machines/{mid}")).status_code == 204
    assert (await c.get(f"/api/machines/{mid}")).status_code == 404

    plan = (await c.post("/api/plan", json={"items": {"minecraft:torch": 4}, "swarm_id": swarm.id})).json()
    assert plan["targets"] == {"minecraft:torch": 4} and plan["steps"]
    assert plan["unresolved"] == []
    assert (await c.post("/api/plan", json={"items": {}})).status_code == 422
    assert (await c.post("/api/plan", json={"items": {"minecraft:torch": 1}, "swarm_id": "x"})).status_code == 404
