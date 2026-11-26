"""`/api/goals`, `/api/graphs`, `/api/tasks`, `/api/skills`, `/api/goal-kinds`."""

from __future__ import annotations

from typing import Any

from taas.core import Vec3
from tests.api.conftest import Api
from tests.support.simswarm import add_turtle


def mine(lo: Vec3, hi: Vec3) -> dict[str, Any]:
    return {"x1": lo.x, "y1": lo.y, "z1": lo.z, "x2": hi.x, "y2": hi.y, "z2": hi.z}


async def test_goal_lifecycle_runs_to_done(api: Api) -> None:
    c = api.client
    swarm = await api.services.swarms.create("miners")
    await add_turtle(api.services, api.sc, 1, Vec3(-2, 64, 0), swarm)
    r = await c.post(
        "/api/goals", json={"swarm_id": swarm.id, "kind": "mine_region", "params": mine(Vec3(0, 61, 0), Vec3(2, 63, 2))}
    )
    assert r.status_code == 201, r.text
    view = r.json()
    goal, graph = view["goal"], view["graph"]
    assert goal["status"] == "draft" and goal["created_by"] == "operator"
    (task_id,) = graph["tasks"]
    assert [g["id"] for g in (await c.get("/api/goals", params={"swarm_id": swarm.id})).json()] == [goal["id"]]
    assert (await c.get(f"/api/goals/{goal['id']}")).json()["graph"]["id"] == graph["id"]

    patch = {"base_version": graph["version"], "ops": [{"op": "update_task", "task_id": task_id, "title": "dig it"}]}
    r = await c.patch(f"/api/graphs/{graph['id']}", json=patch)
    assert r.status_code == 200 and r.json()["updated"] == [task_id]
    r = await c.patch(f"/api/graphs/{graph['id']}", json=patch)
    assert r.status_code == 409  # stale base_version
    assert (await c.get(f"/api/tasks/{task_id}")).json()["title"] == "dig it"
    versions = (await c.get(f"/api/graphs/{graph['id']}/versions")).json()
    assert [v["version"] for v in versions] == [graph["version"], graph["version"] + 1]
    assert versions[-1]["patch"]["ops"][0]["title"] == "dig it" and versions[-1]["author"] == "operator"
    assert (await c.get("/api/graphs/nope/versions")).status_code == 404

    assert (await c.post(f"/api/goals/{goal['id']}/commit")).json()["status"] in ("planned", "running")
    await api.sc.run_until(lambda: api.services.tasks.goal(goal["id"]).status == "done", timeout_s=3600, poll_s=5)
    task = (await c.get(f"/api/tasks/{task_id}")).json()
    assert task["status"] == "done" and task["last_turtle"] == 1
    events = [e["event"] for e in (await c.get(f"/api/tasks/{task_id}/log")).json()]
    assert "created" in events and "done" in events
    r = await c.post(f"/api/tasks/{task_id}/retry", json={"reset_checkpoint": True})
    assert r.status_code == 200 and r.json()["status"] != "done"  # a done task can run again
    r = await c.post(f"/api/tasks/{task_id}/retry")
    assert r.status_code == 409  # but not while it is still queued


async def test_pause_resume_cancel_delete(api: Api) -> None:
    c = api.client
    swarm = await api.services.swarms.create("miners")
    body = {"swarm_id": swarm.id, "kind": "mine_region", "params": mine(Vec3(0, 60, 0), Vec3(3, 63, 3))}
    view = (await c.post("/api/goals", json=body)).json()
    gid = view["goal"]["id"]
    (task_id,) = view["graph"]["tasks"]
    await c.post(f"/api/goals/{gid}/commit")
    assert (await c.post(f"/api/goals/{gid}/pause")).json()["status"] == "paused"
    assert (await c.post(f"/api/goals/{gid}/resume")).json()["status"] != "paused"
    r = await c.post(f"/api/tasks/{task_id}/assign", json={"turtle_id": None})
    assert r.status_code == 200
    assert (await c.post(f"/api/tasks/{task_id}/pause")).json()["status"] == "paused"
    assert (await c.post(f"/api/tasks/{task_id}/resume")).json()["status"] != "paused"
    assert (await c.post(f"/api/goals/{gid}/cancel")).json()["status"] == "cancelled"
    assert (await c.delete(f"/api/goals/{gid}")).status_code == 204
    assert (await c.get(f"/api/goals/{gid}")).status_code == 404
    assert (await c.get(f"/api/tasks/{task_id}")).status_code == 404


async def test_goal_errors(api: Api) -> None:
    c = api.client
    swarm = await api.services.swarms.create("miners")
    r = await c.post("/api/goals", json={"swarm_id": swarm.id, "kind": "nope"})
    assert r.status_code in (404, 422) and r.json()["error"]["code"]
    r = await c.post("/api/goals", json={"swarm_id": swarm.id, "kind": "mine_region", "params": {"x1": "a"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_failed"
    r = await c.post("/api/goals", json={"swarm_id": "missing", "kind": "mine_region", "params": {}})
    assert r.status_code == 404
    assert (await c.get("/api/graphs/missing")).status_code == 404


async def test_skills_and_goal_kinds(api: Api) -> None:
    skills = {s["name"]: s for s in (await api.client.get("/api/skills")).json()}
    assert {"mine_region", "build_layer", "llm_drive", "move_to"} <= set(skills)
    assert skills["llm_drive"]["sim_supported"] is False
    assert "instruction" in skills["llm_drive"]["params_schema"]["properties"]
    assert "can_dig" in skills["mine_region"]["requires"]
    kinds = {k["kind"]: k for k in (await api.client.get("/api/goal-kinds")).json()}
    assert {"mine_region", "build_blueprint", "obtain_items", "custom"} <= set(kinds)
    assert "x1" in kinds["mine_region"]["params_schema"]["properties"]
