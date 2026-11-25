from __future__ import annotations

from pathlib import Path

import pytest

from taas.core import RealClock
from taas.db import Database, Migration, Repositories, available_migrations, migrate


async def test_fresh_and_rerun(tmp_path: Path) -> None:
    db = Database(tmp_path / "t.sqlite", RealClock())
    await db.open()
    try:
        applied = await migrate(db)
        assert applied == [m.version for m in available_migrations()]
        assert await migrate(db) == []
        tables = {r["name"] for r in await db.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in (
            "turtles",
            "swarms",
            "goals",
            "graphs",
            "tasks",
            "world_sections",
            "registry",
            "blueprints",
            "containers",
            "machines",
            "sim_runs",
            "app_state",
            "task_log",
            "command_log",
        ):
            assert t in tables
    finally:
        await db.close()


async def test_failed_migration_rolls_back(tmp_path: Path) -> None:
    db = Database(tmp_path / "t.sqlite", RealClock())
    await db.open()
    try:
        await migrate(db)
        bad = Migration(9999, "broken", "CREATE TABLE half_done (x INTEGER);\nTHIS IS NOT SQL;")
        with pytest.raises(Exception, match="syntax"):
            await migrate(db, [*available_migrations(), bad])
        tables = {r["name"] for r in await db.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "half_done" not in tables
        assert 9999 not in {r["version"] for r in await db.fetch_all("SELECT version FROM schema_migrations")}
    finally:
        await db.close()


async def test_repositories_round_trip(tmp_path: Path) -> None:
    db = Database(tmp_path / "t.sqlite", RealClock())
    await db.open()
    try:
        await migrate(db)
        repos = Repositories(db)
        await repos.swarms.put("swarm_1", {"id": "swarm_1", "name": "miners"}, t=1, name="miners")
        assert await repos.swarms.get("swarm_1") == {"id": "swarm_1", "name": "miners"}
        await repos.app_state.set("active_snapshot_id", "snap_x")
        assert await repos.app_state.get("active_snapshot_id") == "snap_x"
        async with db.transaction() as tx:
            await repos.tasks.put("task_1", {"id": "task_1"}, t=2, tx=tx, graph_id="g", swarm_id="s", status="ready")
        assert await repos.tasks.count("status = ?", ("ready",)) == 1
        with pytest.raises(RuntimeError):
            async with db.transaction() as tx:
                await repos.tasks.put("task_2", {"id": "task_2"}, t=2, tx=tx, graph_id="g", swarm_id="s", status="x")
                raise RuntimeError("abort")
        assert await repos.tasks.get("task_2") is None
    finally:
        await db.close()
