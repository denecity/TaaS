"""ContentService (import, activation, queries, assets), the Mojang jar fetcher, and the progression service."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from taas.app import build_services
from taas.content import MANIFEST_URL, ContentService, SnapshotChanged, fetch_client_jar
from taas.core import Bus, Config, Conflict, ContentImportError, Envelope, NotFound, VirtualClock
from taas.db import Database, Repositories, migrate
from taas.progression import ProgressionService
from tests.conftest import make_config
from tests.support.contentpack import VANILLA, build_client, zip_bytes

JAR = zip_bytes(VANILLA)


def mojang(jar: bytes = JAR, *, sha1: str | None = None, calls: list[str] | None = None) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        if str(req.url) == MANIFEST_URL:
            return httpx.Response(200, json={"versions": [{"id": "1.21.1", "url": "https://meta.test/1.21.1.json"}]})
        if str(req.url) == "https://meta.test/1.21.1.json":
            digest = sha1 or hashlib.sha1(jar, usedforsecurity=False).hexdigest()
            return httpx.Response(
                200, json={"downloads": {"client": {"url": "https://jars.test/client.jar", "sha1": digest}}}
            )
        if str(req.url) == "https://jars.test/client.jar":
            return httpx.Response(200, content=jar)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


async def test_fetch_client_jar_checks_sha_and_caches(tmp_path: Path) -> None:
    calls: list[str] = []
    async with httpx.AsyncClient(transport=mojang(calls=calls)) as c:
        p = await fetch_client_jar("1.21.1", tmp_path, c)
        assert p == tmp_path / "minecraft" / "1.21.1" / "client.jar" and p.read_bytes() == JAR
        n = len(calls)
        assert await fetch_client_jar("1.21.1", tmp_path, c) == p
        assert len(calls) == n  # cached
        with pytest.raises(ContentImportError, match="not in Mojang"):
            await fetch_client_jar("0.0.1", tmp_path, c)
    async with httpx.AsyncClient(transport=mojang(sha1="0" * 40)) as c:
        with pytest.raises(ContentImportError, match="SHA-1"):
            await fetch_client_jar("1.21.1", tmp_path / "other", c)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as c:
        with pytest.raises(ContentImportError, match="could not download"):
            await fetch_client_jar("1.21.1", tmp_path / "x", c)


class Rig:
    def __init__(self, clock: VirtualClock, config: Config, db: Database, *, in_process: bool = True) -> None:
        self.bus = Bus(clock)
        self.repos = Repositories(db)
        self.content = ContentService(
            clock,
            self.bus,
            self.repos,
            config,
            http=lambda: httpx.AsyncClient(transport=mojang()),
            in_process=in_process,
        )
        self.progression = ProgressionService(clock, self.bus, self.repos, self.content)
        self.events: list[Envelope] = []
        self.bus.subscribe_callback("content.*", self.events.append)
        self.bus.subscribe_callback("progression.*", self.events.append)


@pytest.fixture
async def db(vclock: VirtualClock, tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "data" / "taas.sqlite", vclock)
    await database.open()
    await migrate(database)
    yield database
    await database.close()


async def test_import_activate_and_query(vclock: VirtualClock, tmp_path: Path, db: Database) -> None:
    build_client(tmp_path)
    config = make_config(tmp_path)
    rig = Rig(vclock, config, db)
    svc = rig.content
    await svc.start()
    assert svc.active is None and svc.mod_ids() is None
    with pytest.raises(NotFound):
        await svc.search("stone")
    info = await svc.import_content()
    assert svc.active_id == info.id and info.complete
    assert (config.data_dir / "cache" / "minecraft" / "1.21.1" / "client.jar").is_file()
    changed = [e.payload for e in rig.events if e.topic == "content.snapshot_changed"]
    assert changed == [SnapshotChanged(snapshot_id=info.id, previous=None)]
    progress = [e.payload for e in rig.events if e.topic == "content.import_progress"]
    assert progress[-1].finished and progress[-1].error is None  # pyright: ignore[reportAttributeAccessIssue]
    assert await rig.repos.app_state.get("active_snapshot_id") == info.id
    assert svc.mod_ids() == {"minecraft", "fakemod", "innerlib", "ftbquests"}

    assert [i.id for i in await svc.search("stone")][:1] == ["minecraft:stone"]
    assert [i.id for i in await svc.search("dust", mod="fakemod")] == ["fakemod:coal_dust", "fakemod:iron_dust"]
    assert [i.id for i in await svc.search("dust @fakemod")] == ["fakemod:coal_dust", "fakemod:iron_dust"]
    assert [i.id for i in await svc.search("@fakemod iron")] == ["fakemod:iron_dust"]
    assert "minecraft:coal" in [i.id for i in await svc.search("#coals")]
    assert "minecraft:stone" not in [i.id for i in await svc.search("#minecraft:coals")]
    assert (await svc.item("minecraft:torch")).name == "Torch"
    with pytest.raises(NotFound):
        await svc.item("minecraft:nope")
    assert [r.id for r in await svc.recipes_for("minecraft:torch")] == ["minecraft:torch"]
    assert {r.id for r in await svc.uses_of("minecraft:coal")} == {"minecraft:torch", "fakemod:grind_coal"}
    assert len(await svc.recipes(type_="minecraft:smelting")) == 2
    assert (await svc.recipe("minecraft:stick")).outputs[0].count == 8
    assert {d.item for d in await svc.drops_of("minecraft:stone")} == {"minecraft:stone", "minecraft:cobblestone"}
    assert "minecraft:coals" in await svc.tags_of("minecraft:coal")
    assert "minecraft:coal" in await svc.tag_members("#minecraft:coals")
    assert {m.id for m in await svc.mods()} >= {"fakemod"}
    assert any(e.kind == "unknown_recipe_type" for e in await svc.report())
    assert (await svc.block("minecraft:stone")).item == "minecraft:stone"
    assert (await svc.descriptors("minecraft:stone"))[""]["kind"] == "cube"
    assert (await svc.texture("minecraft:block/stone"))["w"] == 16
    assert (await svc.icon_path("minecraft:stick")).is_file()
    assert svc.asset_path("atlas/atlas.json").is_file()
    with pytest.raises(NotFound):
        svc.asset_path("../../taas.sqlite")
    assert (await svc.node("ftbquests:0000000000000AAA")).title == "Rock Solid"

    # re-import: same snapshot, no change event
    n_changed = len([e for e in rig.events if e.topic == "content.snapshot_changed"])
    assert (await svc.import_content()).id == info.id
    assert len([e for e in rig.events if e.topic == "content.snapshot_changed"]) == n_changed
    assert [s.id for s in await svc.snapshots()] == [info.id]
    with pytest.raises(Conflict):
        await svc.delete_snapshot(info.id)

    # a restart reopens the active snapshot
    await svc.stop()
    again = ContentService(vclock, Bus(vclock), rig.repos, config, in_process=True)
    await again.start()
    assert again.active_id == info.id
    await again.set_active(None)
    assert again.active_id is None and await rig.repos.app_state.get("active_snapshot_id") is None
    await again.delete_snapshot(info.id)
    assert await again.snapshots() == []
    await again.stop()


async def test_import_without_client_folder(vclock: VirtualClock, tmp_path: Path, db: Database) -> None:
    rig = Rig(vclock, make_config(tmp_path), db)
    with pytest.raises(ContentImportError, match="client folder"):
        await rig.content.import_content()


async def test_concurrent_import_is_refused(vclock: VirtualClock, tmp_path: Path, db: Database) -> None:
    import asyncio

    build_client(tmp_path)
    rig = Rig(vclock, make_config(tmp_path), db)
    first = asyncio.ensure_future(rig.content.import_content())
    await asyncio.sleep(0)  # let it take the lock
    with pytest.raises(Conflict):
        await rig.content.import_content()
    await first


@pytest.mark.slow
async def test_import_in_a_worker_process(vclock: VirtualClock, tmp_path: Path, db: Database) -> None:
    build_client(tmp_path)
    rig = Rig(vclock, make_config(tmp_path), db, in_process=False)
    info = await rig.content.import_content()
    assert info.complete and rig.content.active_id == info.id
    stages = {e.payload.stage for e in rig.events if e.topic == "content.import_progress"}  # pyright: ignore[reportAttributeAccessIssue]
    assert {"mods", "recipes", "icons", "finish"} <= stages


async def test_progression_status(vclock: VirtualClock, tmp_path: Path, db: Database) -> None:
    build_client(tmp_path)
    rig = Rig(vclock, make_config(tmp_path), db)
    await rig.content.import_content()
    prog = rig.progression
    stock: dict[str, dict[str, int]] = {"swarm_a": {}}

    async def provider(swarm_id: str) -> dict[str, int]:
        return stock.get(swarm_id, {})

    prog.stock_provider = provider
    st = {s.node_id: s for s in await prog.status("swarm_a", "ftbquests")}
    assert st["ftbquests:0000000000000AAA"].state == "available"
    assert st["ftbquests:0000000000000BBB"].state == "locked"
    assert st["ftbquests:0000000000000CCC"].state == "available"  # no dependencies, a checkmark task

    stock["swarm_a"] = {"minecraft:stone": 5, "minecraft:torch": 16, "minecraft:charcoal": 1}
    st = {s.node_id: s for s in await prog.status("swarm_a", "ftbquests")}
    assert st["ftbquests:0000000000000AAA"].state == "done" and st["ftbquests:0000000000000AAA"].inferred_done
    bbb = st["ftbquests:0000000000000BBB"]
    assert bbb.state == "done"  # torches plus one item of #minecraft:coals
    assert [(p.item, p.tag, p.have, p.need) for p in bbb.items] == [
        ("minecraft:torch", None, 16, 16),
        (None, "minecraft:coals", 1, 1),
    ]
    await prog.set_status("swarm_a", "ftbquests:0000000000000AAA", "not_done")
    st = {s.node_id: s for s in await prog.status("swarm_a", "ftbquests")}
    assert (
        st["ftbquests:0000000000000AAA"].state == "available" and st["ftbquests:0000000000000AAA"].manual == "not_done"
    )
    assert (
        st["ftbquests:0000000000000BBB"].state == "done"
    )  # its own tasks are met; a dependency only gates `available`
    await prog.set_status("swarm_a", "ftbquests:0000000000000CCC", "done")
    assert (await prog.node_status("swarm_a", "ftbquests:0000000000000CCC")).state == "done"
    assert (await prog.node_status("swarm_b", "ftbquests:0000000000000CCC")).state == "available"  # per swarm
    await prog.set_status("swarm_a", "ftbquests:0000000000000CCC", None)
    assert (await prog.node_status("swarm_a", "ftbquests:0000000000000CCC")).manual is None
    with pytest.raises(NotFound):
        await prog.set_status("swarm_a", "ftbquests:nope", "done")
    assert any(e.topic == "progression.status_changed" for e in rig.events)


async def test_ftbquests_reader_details(tmp_path: Path) -> None:
    from taas.content import VirtualFS
    from taas.content.builder import ProgressionSourceContext
    from taas.progression import read_ftbquests

    build_client(tmp_path)
    ctx = ProgressionSourceContext(tmp_path / "client", "en_us", {}, VirtualFS(), [])
    nodes = {n.id: n for n in read_ftbquests(ctx)}
    assert ctx.issues == []
    bbb = nodes["ftbquests:0000000000000BBB"]
    assert bbb.title == "Let there be light" and bbb.description == "Craft 16 torches."
    assert bbb.chapter == "Getting Started" and (bbb.x, bbb.y) == (1.5, 0.0)
    assert bbb.rewards[0]["type"] == "xp"
    assert bbb.tasks[0].kind == "item" and bbb.tasks[1].tag == "minecraft:coals"  # pyright: ignore[reportAttributeAccessIssue]
    assert nodes["ftbquests:0000000000000AAA"].icon_item == "minecraft:stone"
    assert nodes["ftbquests:0000000000000CCC"].tasks[0].kind == "custom"
    # inline text and colour codes when there is no language file
    (tmp_path / "client" / "config" / "ftbquests" / "quests" / "lang" / "en_us.snbt").unlink()
    nodes = {n.id: n for n in read_ftbquests(ctx)}
    assert nodes["ftbquests:0000000000000BBB"].title == "Inline title"
    assert nodes["ftbquests:0000000000000BBB"].description == "Make some torches"
    assert nodes["ftbquests:0000000000000AAA"].chapter == "Fallback chapter"
    # a lang folder (lang-splitter style)
    folder = tmp_path / "client" / "config" / "ftbquests" / "quests" / "lang" / "en_us" / "chapters"
    folder.mkdir(parents=True)
    (folder / "x.snbt").write_text('{ quest.0000000000000CCC.title: "Checked" }', encoding="utf-8")
    assert {n.id: n for n in read_ftbquests(ctx)}["ftbquests:0000000000000CCC"].title == "Checked"


async def test_app_reactivates_plugins_on_snapshot_change(vclock: VirtualClock, tmp_path: Path) -> None:
    build_client(tmp_path)
    services = await build_services(make_config(tmp_path), vclock, configure_logging=False)
    object.__setattr__(services.content, "_http", lambda: httpx.AsyncClient(transport=mojang()))
    services.content.in_process = True
    async with services.running():
        status: dict[str, Any] = {s.id: s for s in services.plugins.statuses}
        assert status["ftbquests"].active  # no snapshot yet: everything is active
        await services.content.import_content()
        status = {s.id: s for s in services.plugins.statuses}
        assert status["ftbquests"].active and not status["advancedperipherals"].active
        assert "mods not in the active content snapshot" in (status["advancedperipherals"].reason or "")
        assert services.plugins.registries.recipe_adapters.owner("minecraft:smelting") == "minecraft"
    json.dumps([s.model_dump() for s in services.plugins.statuses])
