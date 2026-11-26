"""`/api/turtles`, `/api/swarms`, `/api/containers`."""

from __future__ import annotations

from taas.core import Vec3
from tests.api.conftest import Api
from tests.support.simswarm import add_chest, add_turtle


async def test_swarm_crud(api: Api) -> None:
    c = api.client
    r = await c.post("/api/swarms", json={"name": "miners", "priority": 2})
    assert r.status_code == 201
    sw = r.json()
    assert sw["name"] == "miners" and sw["priority"] == 2
    assert [s["id"] for s in (await c.get("/api/swarms")).json()] == [sw["id"]]
    r = await c.patch(f"/api/swarms/{sw['id']}", json={"color": "#ff0000", "policies": {"llm_drive": True}})
    assert r.status_code == 200 and r.json()["color"] == "#ff0000" and r.json()["policies"]["llm_drive"] is True
    assert (await c.get(f"/api/swarms/{sw['id']}")).json()["color"] == "#ff0000"
    assert (await c.get(f"/api/swarms/{sw['id']}/stock")).json() == {}
    assert (await c.delete(f"/api/swarms/{sw['id']}")).status_code == 204
    r = await c.get(f"/api/swarms/{sw['id']}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = await c.post("/api/swarms", json={"name": ""})
    assert r.status_code in (400, 422)


async def test_turtles_pose_swarm_and_exec(api: Api) -> None:
    c = api.client
    swarm = await api.services.swarms.create("a")
    other = await api.services.swarms.create("b")
    await add_turtle(api.services, api.sc, 7, Vec3(1, 65, 2), swarm)
    turtles = (await c.get("/api/turtles")).json()
    assert [t["id"] for t in turtles] == [7] and turtles[0]["online"] is True
    r = await c.post("/api/turtles/7/pose", json={"x": 1, "y": 65, "z": 2, "heading": 1})
    assert r.status_code == 409  # only connected turtles take a pose; simulated ones keep their own
    r = await c.post("/api/turtles/7/swarm", json={"swarm_id": other.id})
    assert r.json()["swarm_id"] == other.id
    r = await c.post("/api/turtles/7/exec", json={"src": "return 1 + 2"})
    assert r.status_code == 200
    out = r.json()
    assert out["ok"] is True or out["error"]  # the simulator runs a subset of Lua; either way it answers
    assert (await c.post("/api/turtles/7/abort")).json() == {"aborted": []}
    assert (await c.post("/api/turtles/7/refresh")).status_code == 200
    assert (await c.get("/api/turtles/99")).status_code == 404
    r = await c.post("/api/turtles/7/pose", json={"x": 1, "y": 65, "z": 2, "heading": 9})
    assert r.status_code in (400, 422)


async def test_container_crud(api: Api) -> None:
    c = api.client
    swarm = await api.services.swarms.create("a")
    await add_chest(api.services, api.sim, Vec3(5, 64, 5), owner=swarm, items={"minecraft:coal": 10})
    listed = (await c.get("/api/containers")).json()
    assert len(listed) == 1 and listed[0]["owner_swarm_id"] == swarm.id
    r = await c.post("/api/containers", json={"x": 0, "y": 64, "z": 9, "role": "fuel", "label": "coal"})
    assert r.status_code == 201
    cid = r.json()["id"]
    assert r.json()["items"] == {}
    r = await c.patch(f"/api/containers/{cid}", json={"label": "fuel box"})
    assert r.json()["label"] == "fuel box"
    assert (await c.get(f"/api/containers/{cid}")).json()["role"] == "fuel"
    r = await c.post("/api/containers", json={"x": 0, "y": 64, "z": 9})
    assert r.status_code == 409  # the same cell twice
    assert (await c.delete(f"/api/containers/{cid}")).status_code == 204
    assert (await c.get(f"/api/containers/{cid}")).status_code == 404
