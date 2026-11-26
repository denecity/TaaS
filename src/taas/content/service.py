"""ContentService: imports snapshots (in a worker process), keeps the active one and answers queries
(IMPLEMENTATION_PLAN 5.3, 5.7).

Queries run on a worker thread through `clock.run_sync`, so the event loop never waits on SQLite. Switching the
active snapshot publishes `content.snapshot_changed`, and the app re-activates plugins for the new mod set.
"""

from __future__ import annotations

import asyncio
import logging
import multiprocessing
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx

from taas.content.builder import ImportRequest, build_snapshot, child_main, store_path
from taas.content.models import (
    CONTENT_TOPICS,
    BlockInfo,
    ImportProgress,
    ItemInfo,
    LootDrop,
    ModInfo,
    ProgressionNode,
    Recipe,
    ReportEntry,
    SnapshotChanged,
    SnapshotInfo,
)
from taas.content.mojang import fetch_client_jar
from taas.content.sources import detect_pack
from taas.content.store import SnapshotStore
from taas.core import Bus, Clock, Config, Conflict, ContentImportError, NotFound
from taas.db import Repositories

log = logging.getLogger("taas.content")
T = TypeVar("T")
ACTIVE_KEY = "active_snapshot_id"


class ContentService:
    def __init__(
        self,
        clock: Clock,
        bus: Bus,
        repos: Repositories,
        config: Config,
        *,
        http: Callable[[], httpx.AsyncClient] | None = None,
        in_process: bool = False,
    ) -> None:
        self.clock = clock
        self.bus = bus
        self.repos = repos
        self.config = config
        self.content_dir = config.data_dir / "content"
        self._http = http or (lambda: httpx.AsyncClient(timeout=120, follow_redirects=True))
        self.in_process = in_process
        """Run imports in this process (tests). The default is a spawned worker process."""
        self._store: SnapshotStore | None = None
        self._info: SnapshotInfo | None = None
        self._import_lock = asyncio.Lock()
        self.last_progress: ImportProgress | None = None
        bus.register_topics(CONTENT_TOPICS)

    # -- lifecycle
    async def start(self) -> None:
        snap = await self.repos.app_state.get(ACTIVE_KEY)
        if isinstance(snap, str):
            try:
                await self._open(snap)
            except NotFound:
                log.warning("active content snapshot %s is missing; no snapshot is active", snap)
                await self.repos.app_state.delete(ACTIVE_KEY)

    async def stop(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    # -- snapshots
    @property
    def active_id(self) -> str | None:
        return self._info.id if self._info else None

    @property
    def active(self) -> SnapshotInfo | None:
        return self._info

    def mod_ids(self) -> set[str] | None:
        """Mods of the active snapshot (for plugin activation), or None without one."""
        return None if self._store is None else self._store.mod_ids()

    async def _open(self, snap_id: str) -> None:
        path = store_path(self.content_dir, snap_id)
        if not path.is_file():
            raise NotFound(f"content snapshot {snap_id} not found")
        store = await self.clock.run_sync(lambda: SnapshotStore(path, readonly=True))
        info = await self.clock.run_sync(store.info)
        if info is None or not info.complete:
            store.close()
            raise NotFound(f"content snapshot {snap_id} is incomplete")
        if self._store is not None:
            self._store.close()
        self._store, self._info = store, info

    async def snapshots(self) -> list[SnapshotInfo]:
        def scan() -> list[SnapshotInfo]:
            out: list[SnapshotInfo] = []
            for p in sorted(self.content_dir.glob("snap_*.sqlite")):
                st = SnapshotStore(p, readonly=True)
                try:
                    info = st.info()
                finally:
                    st.close()
                out.append(info or SnapshotInfo(id=p.stem, complete=False))
            return out

        return await self.clock.run_sync(scan) if self.content_dir.is_dir() else []

    async def set_active(self, snap_id: str | None) -> SnapshotInfo | None:
        previous = self.active_id
        if snap_id is None:
            if self._store is not None:
                self._store.close()
            self._store, self._info = None, None
            await self.repos.app_state.delete(ACTIVE_KEY)
        else:
            await self._open(snap_id)
            await self.repos.app_state.set(ACTIVE_KEY, snap_id)
        if previous != snap_id:
            self.bus.publish("content.snapshot_changed", SnapshotChanged(snapshot_id=snap_id, previous=previous))
        return self._info

    async def delete_snapshot(self, snap_id: str) -> None:
        if snap_id == self.active_id:
            raise Conflict("the active snapshot can't be deleted; activate another one first")
        path = store_path(self.content_dir, snap_id)
        if not path.is_file():
            raise NotFound(f"content snapshot {snap_id} not found")

        def remove() -> None:
            import shutil

            for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
                p.unlink(missing_ok=True)
            shutil.rmtree(path.with_suffix(""), ignore_errors=True)

        await self.clock.run_sync(remove)

    # -- import
    @property
    def importing(self) -> bool:
        return self._import_lock.locked()

    async def import_content(self, *, force: bool = False, activate: bool = True) -> SnapshotInfo:
        """Imports the configured client folder. Re-importing an unchanged client reuses the snapshot."""
        if self._import_lock.locked():
            raise Conflict("a content import is already running")
        async with self._import_lock:
            req = await self._request(force)
            info = await (self._run_in_process(req) if self.in_process else self._run_in_worker(req))
            if activate:
                await self.set_active(info.id)
            return info

    async def _request(self, force: bool) -> ImportRequest:
        cfg = self.config
        client = cfg.client_path
        if not client.is_dir():
            raise ContentImportError(f"client folder not found: {client}")
        pack = await self.clock.run_sync(detect_pack, client, cfg.content.minecraft_version)
        warnings: list[str] = []
        jar: Path | None = None
        if pack.minecraft is None:
            warnings.append("Minecraft version unknown: set content.minecraft_version; vanilla content is missing")
        else:
            try:
                async with self._http() as http:
                    jar = await fetch_client_jar(pack.minecraft, cfg.data_dir / "cache", http)
            except ContentImportError as e:
                warnings.append(f"{e.message}; vanilla content is missing")
        return ImportRequest(
            client_path=client,
            content_dir=self.content_dir,
            export_path=cfg.export_path,
            vanilla_jar=jar,
            language=cfg.content.language,
            minecraft_version=cfg.content.minecraft_version,
            plugin_paths=[cfg.resolve(p) for p in cfg.plugins.paths],
            disabled_plugins=list(cfg.plugins.disabled),
            force=force,
            now_ms=self.clock.now_ms(),
            warnings=warnings,
        )

    def _publish(self, p: ImportProgress) -> None:
        self.last_progress = p
        self.bus.publish("content.import_progress", p)

    async def _run_in_process(self, req: ImportRequest) -> SnapshotInfo:
        loop = asyncio.get_running_loop()

        def progress(p: ImportProgress) -> None:
            loop.call_soon_threadsafe(self._publish, p)

        try:
            info = await self.clock.run_sync(build_snapshot, req, progress)
        except ContentImportError as e:
            self._publish(ImportProgress(snapshot_id="", stage="failed", finished=True, error=e.message))
            raise
        self._publish(ImportProgress(snapshot_id=info.id, stage="finish", finished=True))
        return info

    async def _run_in_worker(self, req: ImportRequest) -> SnapshotInfo:
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=child_main, args=(req, child), name="taas-content-import", daemon=True)
        proc.start()
        child.close()
        result: dict[str, Any] | None = None
        error: str | None = None
        try:
            while True:
                try:
                    msg: dict[str, Any] = await self.clock.run_sync(parent.recv)
                except EOFError:
                    break
                if "progress" in msg:
                    self._publish(ImportProgress.model_validate(msg["progress"]))
                elif "result" in msg:
                    result = msg["result"]
                elif "error" in msg:
                    error = str(msg["error"])
        finally:
            parent.close()
            await self.clock.run_sync(proc.join, 30)
            if proc.is_alive():
                proc.kill()
        if result is None:
            error = error or f"the import worker exited with code {proc.exitcode}"
            self._publish(ImportProgress(snapshot_id="", stage="failed", finished=True, error=error))
            raise ContentImportError(error)
        info = SnapshotInfo.model_validate(result)
        self._publish(ImportProgress(snapshot_id=info.id, stage="finish", finished=True))
        return info

    # -- queries
    def _need(self) -> SnapshotStore:
        if self._store is None:
            raise NotFound("no active content snapshot; import content first")
        return self._store

    def store(self) -> SnapshotStore:
        """The active snapshot store, for synchronous readers on a worker thread (the production planner)."""
        return self._need()

    async def run(self, fn: Callable[..., T], *args: Any) -> T:
        """Runs a blocking reader on a worker thread."""
        return await self.clock.run_sync(fn, *args)

    async def _q(self, fn: Callable[..., T], *args: Any) -> T:
        return await self.clock.run_sync(fn, *args)

    async def search(self, query: str, limit: int = 50, mod: str | None = None) -> list[ItemInfo]:
        return await self._q(self._need().search_items, query, limit, mod)

    async def item(self, item_id: str) -> ItemInfo:
        it = await self._q(self._need().item, item_id)
        if it is None:
            raise NotFound(f"unknown item {item_id}")
        return it

    async def items(self, ids: list[str] | None = None) -> list[ItemInfo]:
        return await self._q(self._need().items, ids)

    async def item_ids(self) -> set[str]:
        return await self._q(self._need().item_ids)

    async def block(self, block_id: str) -> BlockInfo:
        b = await self._q(self._need().block, block_id)
        if b is None:
            raise NotFound(f"unknown block {block_id}")
        return b

    async def blocks(self) -> list[BlockInfo]:
        return await self._q(self._need().blocks)

    async def descriptors(self, block_id: str) -> dict[str, dict[str, Any]]:
        return await self._q(self._need().descriptors, block_id)

    async def recipe(self, recipe_id: str) -> Recipe:
        r = await self._q(self._need().recipe, recipe_id)
        if r is None:
            raise NotFound(f"unknown recipe {recipe_id}")
        return r

    async def recipes(self, type_: str | None = None, limit: int | None = None) -> list[Recipe]:
        return await self._q(lambda: self._need().recipes(type_=type_, limit=limit))

    async def recipes_for(self, item: str) -> list[Recipe]:
        return await self._q(self._need().recipes_for, item)

    async def uses_of(self, item: str) -> list[Recipe]:
        return await self._q(self._need().uses_of, item)

    async def recipe_types(self) -> dict[str, int]:
        return await self._q(self._need().recipe_types)

    async def drops_of(self, block: str) -> list[LootDrop]:
        return await self._q(self._need().drops_of, block)

    async def dropped_by(self, item: str) -> list[LootDrop]:
        return await self._q(self._need().dropped_by, item)

    async def all_drops(self) -> list[LootDrop]:
        return await self._q(self._need().all_drops)

    async def tags_of(self, member: str, registry: str = "item") -> list[str]:
        return await self._q(self._need().tags_of, registry, member)

    async def tag_members(self, tag: str, registry: str = "item") -> list[str]:
        return await self._q(self._need().tag_members, registry, tag.lstrip("#"))

    async def mods(self) -> list[ModInfo]:
        return await self._q(self._need().mods)

    async def report(self) -> list[ReportEntry]:
        return await self._q(self._need().report)

    async def nodes(self, source: str | None = None) -> list[ProgressionNode]:
        return await self._q(self._need().nodes, source)

    async def node(self, node_id: str) -> ProgressionNode:
        n = await self._q(self._need().node, node_id)
        if n is None:
            raise NotFound(f"unknown progression node {node_id}")
        return n

    async def texture(self, tex_id: str) -> dict[str, int]:
        t = await self._q(self._need().texture, tex_id)
        if t is None:
            raise NotFound(f"texture {tex_id} is not in the atlas")
        return t

    def asset_path(self, rel: str) -> Path:
        """A file under the active snapshot's asset folder (atlas pages, `atlas.json`, icons)."""
        root = self._need().assets_dir.resolve()
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            raise NotFound(f"asset {rel} not found")
        return p

    async def icon_path(self, item: str) -> Path:
        found = await self._q(self._need().icon, item)
        if found is None:
            raise NotFound(f"no pre-rendered icon for {item}")
        return self.asset_path(found[0])
