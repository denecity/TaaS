"""`/api/world/*`, `/api/registry`, `/api/profiles`, `/api/reservations`."""

from __future__ import annotations

import base64

import numpy as np

from taas.core import OVERWORLD, BlockPos, Box, Vec3
from taas.world import BlockObservation
from tests.api.conftest import Api
from tests.support.simswarm import add_turtle
from tests.support.worldhooks import reveal


async def test_sections_block_and_stats(api: Api) -> None:
    c = api.client
    reveal(api.services.world, api.sim, Box(Vec3(0, 60, 0), Vec3(3, 63, 3)))
    r = await c.get("/api/world/sections", params={"x1": 0, "y1": 60, "z1": 0, "x2": 3, "y2": 63, "z2": 3})
    assert r.status_code == 200
    out = r.json()
    assert out["truncated"] is False and len(out["sections"]) == 1
    s = out["sections"][0]
    assert s["key"] == [0, 3, 0] and s["known"] == 64
    blocks = np.frombuffer(base64.b64decode(s["blocks"]), dtype="<u2")
    assert blocks.shape == (4096,)
    names = [p[0] for p in s["palette"]]
    local = ((63 - 48) * 16 + 1) * 16 + 1  # (y*16 + z)*16 + x inside section (0, 3, 0)
    assert names[blocks[local]] == api.sim.name(Vec3(1, 63, 1))
    cell = (await c.get("/api/world/block", params={"x": 1, "y": 63, "z": 1})).json()
    assert cell["block"] == api.sim.name(Vec3(1, 63, 1)) and cell["category"]
    unknown = (await c.get("/api/world/block", params={"x": 100, "y": 0, "z": 100})).json()
    assert unknown["source"] == "unknown"
    stats = (await c.get("/api/world/stats")).json()
    assert stats["loaded_sections"] >= 1
    r = await c.get("/api/world/sections", params={"x1": 0, "y1": 0, "z1": 0, "x2": 4000, "y2": 300, "z2": 4000})
    assert r.status_code == 422  # too large a region
    name = api.sim.name(Vec3(1, 63, 1))
    found = (await c.get("/api/world/find", params={"block": name, "limit": 5})).json()
    assert 1 <= len(found) <= 5 and all(f["dim"] == OVERWORLD for f in found)
    assert all(api.sim.name(Vec3(f["x"], f["y"], f["z"])) == name for f in found)
    assert (await c.get("/api/world/find", params={"block": "nope:nope"})).json() == []
    assert OVERWORLD in (await c.get("/api/world/dims")).json()


async def test_registry_and_profiles(api: Api) -> None:
    c = api.client
    name = api.sim.name(Vec3(0, 63, 0))
    api.services.hooks.observe([BlockObservation(BlockPos(OVERWORLD, 0, 63, 0), name, "inspect", 0)])
    entries = (await c.get("/api/registry", params={"kind": "block"})).json()
    names = {e["name"] for e in entries}
    assert name in names
    r = await c.patch(f"/api/registry/block/{name}", json={"category": "protected"})
    assert r.status_code == 200 and r.json()["category"] == "protected"
    r = await c.put("/api/registry/placements", json={"item": "minecraft:wheat_seeds", "block": "minecraft:wheat"})
    assert r.status_code == 404  # an item nobody has seen yet
    profiles = (await c.get("/api/profiles")).json()
    assert any(p["active"] for p in profiles)
    target = profiles[0]["name"]
    after = (await c.post("/api/profiles/active", json={"name": target})).json()
    assert next(p for p in after if p["name"] == target)["active"] is True
    assert (await c.post("/api/profiles/active", json={"name": "nope"})).status_code == 404
    assert (await c.post("/api/profiles/reload")).status_code == 200
    diff = (await c.get("/api/registry/diff")).json()
    assert diff["snapshot_id"] is None and diff["observed"]["block"] >= 1 and diff["unknown_to_content"] == {}


async def test_reservations(api: Api) -> None:
    swarm = await api.services.swarms.create("a")
    await add_turtle(api.services, api.sc, 3, Vec3(0, 64, 0), swarm)
    api.services.reservations.try_reserve(3, swarm.id, [("minecraft:overworld", 0, 64, 0)], "occupy", 60)
    out = (await api.client.get("/api/reservations", params={"turtle_id": 3})).json()
    assert any(r["x"] == 0 and r["y"] == 64 and r["kind"] == "occupy" for r in out)
    assert (await api.client.get("/api/reservations", params={"turtle_id": 99})).json() == []
