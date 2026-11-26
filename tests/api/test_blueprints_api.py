"""`/api/blueprints/*`."""

from __future__ import annotations

import base64

from taas.core import Vec3
from tests.api.conftest import Api
from tests.support.schematics import HOUSE_SIZE, house, write_schem
from tests.support.simswarm import add_chest


async def test_upload_preview_place_delete(api: Api) -> None:
    c = api.client
    data = write_schem(house(), HOUSE_SIZE)
    r = await c.post("/api/blueprints", files={"file": ("house.schem", data)}, data={"name": "House"})
    assert r.status_code == 201, r.text
    bp = r.json()
    assert bp["name"] == "House" and bp["size"] == {"x": HOUSE_SIZE.x, "y": HOUSE_SIZE.y, "z": HOUSE_SIZE.z}
    assert [b["id"] for b in (await c.get("/api/blueprints")).json()] == [bp["id"]]
    assert (await c.get(f"/api/blueprints/{bp['id']}")).json()["id"] == bp["id"]

    blocks = (await c.get(f"/api/blueprints/{bp['id']}/blocks")).json()
    grid = base64.b64decode(blocks["blocks"])
    assert len(grid) == 2 * HOUSE_SIZE.x * HOUSE_SIZE.y * HOUSE_SIZE.z  # uint16 per cell
    assert "minecraft:oak_planks" in blocks["palette"]

    r = await c.put(
        f"/api/blueprints/{bp['id']}/mapping", json={"mapping": {"minecraft:oak_planks": "minecraft:spruce_planks"}}
    )
    assert r.status_code == 200
    preview = (await c.post(f"/api/blueprints/{bp['id']}/preview", json={"x": 0, "y": 64, "z": 0})).json()
    assert preview["bom"].get("minecraft:spruce_planks", 0) > 0 and "minecraft:oak_planks" not in preview["bom"]

    swarm = await api.services.swarms.create("builders")
    place = {"swarm_id": swarm.id, "x": 0, "y": 64, "z": 0}
    r = await c.post(f"/api/blueprints/{bp['id']}/place", json=place)
    assert r.status_code == 422 and "storage" in r.json()["error"]["message"]
    chest = await add_chest(api.services, api.sim, Vec3(-3, 64, 0), owner=swarm)
    await api.services.swarms.update(swarm.id, storage=[chest.id])
    r = await c.post(f"/api/blueprints/{bp['id']}/place", json=place)
    assert r.status_code == 201, r.text
    view = r.json()
    assert view["goal"]["kind"] == "build_blueprint" and view["goal"]["status"] == "draft"
    skills = {t["skill"] for t in view["graph"]["tasks"].values()}
    assert {"clear_area", "build_layer", "verify_build"} <= skills
    assert (await c.delete(f"/api/blueprints/{bp['id']}")).status_code == 204
    assert (await c.get(f"/api/blueprints/{bp['id']}")).status_code == 404


async def test_bad_upload(api: Api) -> None:
    r = await api.client.post("/api/blueprints", files={"file": ("x.schem", b"not nbt")})
    assert r.status_code == 422 and r.json()["error"]["code"]
    r = await api.client.post("/api/blueprints", files={"file": ("x.txt", b"hello")})
    assert r.status_code == 422
