"""One repository per aggregate (IMPLEMENTATION_PLAN 3.9).

Repositories store and load JSON documents plus the indexed columns queries filter on. They contain no business
logic: services turn the dicts into models (upgrading old `schema_version`s on read) and back.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from taas.db.database import Database, Row, Tx, from_json, to_json

Doc = dict[str, Any]


class _JsonRepo:
    table: str
    key: str = "id"
    columns: tuple[str, ...] = ()

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row_values(self, key: Any, doc: Doc, cols: dict[str, Any], t: int) -> list[Any]:
        return [key, *[cols.get(c) for c in self.columns], t, to_json(doc)]

    def _upsert_sql(self) -> str:
        names = [self.key, *self.columns, "updated_at", "data"]
        sets = ", ".join(f"{n}=excluded.{n}" for n in names[1:])
        return (
            f"INSERT INTO {self.table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
            f"ON CONFLICT({self.key}) DO UPDATE SET {sets}"
        )

    async def put(self, key: Any, doc: Doc, *, t: int, tx: Tx | None = None, **cols: Any) -> None:
        values = self._row_values(key, doc, cols, t)
        if tx is not None:
            await tx.execute(self._upsert_sql(), values)
        else:
            await self.db.execute(self._upsert_sql(), values)

    async def put_many(self, items: Iterable[tuple[Any, Doc, dict[str, Any]]], *, t: int, tx: Tx) -> None:
        await tx.executemany(self._upsert_sql(), [self._row_values(k, d, c, t) for k, d, c in items])

    async def get(self, key: Any) -> Doc | None:
        row = await self.db.fetch_one(f"SELECT data FROM {self.table} WHERE {self.key} = ?", (key,))
        return None if row is None else from_json(row["data"])

    async def all(self, where: str = "", params: Sequence[Any] = (), order: str | None = None) -> list[Doc]:
        sql = f"SELECT data FROM {self.table}"
        if where:
            sql += f" WHERE {where}"
        sql += f" ORDER BY {order or self.key}"
        return [from_json(r["data"]) for r in await self.db.fetch_all(sql, params)]

    async def delete(self, key: Any, *, tx: Tx | None = None) -> None:
        sql = f"DELETE FROM {self.table} WHERE {self.key} = ?"
        if tx is not None:
            await tx.execute(sql, (key,))
        else:
            await self.db.execute(sql, (key,))

    async def count(self, where: str = "", params: Sequence[Any] = ()) -> int:
        sql = f"SELECT COUNT(*) AS n FROM {self.table}" + (f" WHERE {where}" if where else "")
        return int(await self.db.fetch_value(sql, params) or 0)


class TurtleRepo(_JsonRepo):
    table = "turtles"
    columns = ("swarm_id",)


class SwarmRepo(_JsonRepo):
    table = "swarms"
    columns = ("name",)


class ContainerRepo(_JsonRepo):
    table = "containers"
    columns = ("swarm_id", "dim", "x", "y", "z")


class GoalRepo(_JsonRepo):
    table = "goals"
    columns = ("swarm_id", "kind", "status", "created_at")


class GraphRepo(_JsonRepo):
    table = "graphs"
    columns = ("goal_id", "swarm_id", "version")


class TaskRepo(_JsonRepo):
    table = "tasks"
    columns = ("graph_id", "swarm_id", "status", "assigned_turtle")

    async def for_graph(self, graph_id: str) -> list[Doc]:
        return await self.all("graph_id = ?", (graph_id,))

    async def delete_graph(self, graph_id: str, *, tx: Tx) -> None:
        await tx.execute("DELETE FROM tasks WHERE graph_id = ?", (graph_id,))


class ContainerStockRepo(_JsonRepo):
    """Known contents of a container: `{"items": {name: count}}`."""

    table = "container_stock"


class MachineRepo(_JsonRepo):
    table = "machines"
    columns = ("swarm_id", "type", "status")


class SimRunRepo(_JsonRepo):
    table = "sim_runs"
    columns = ("created_at", "status")

    def _upsert_sql(self) -> str:
        return (
            "INSERT INTO sim_runs (id, created_at, status, data) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data"
        )

    def _row_values(self, key: Any, doc: Doc, cols: dict[str, Any], t: int) -> list[Any]:
        return [key, cols.get("created_at", t), cols.get("status"), to_json(doc)]


class GraphVersionRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(self, graph_id: str, version: int, *, t: int, author: str, patch: Doc, tx: Tx | None = None) -> None:
        sql = "INSERT OR REPLACE INTO graph_versions (graph_id, version, t, author, patch) VALUES (?, ?, ?, ?, ?)"
        params = (graph_id, version, t, author, to_json(patch))
        if tx is not None:
            await tx.execute(sql, params)
        else:
            await self.db.execute(sql, params)

    async def list(self, graph_id: str) -> list[Doc]:
        rows = await self.db.fetch_all(
            "SELECT version, t, author, patch FROM graph_versions WHERE graph_id = ? ORDER BY version", (graph_id,)
        )
        return [
            {"version": r["version"], "t": r["t"], "author": r["author"], "patch": from_json(r["patch"])} for r in rows
        ]


class WorldSectionRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, dim: str, sx: int, sy: int, sz: int) -> bytes | None:
        row = await self.db.fetch_one(
            "SELECT data FROM world_sections WHERE dim = ? AND sx = ? AND sy = ? AND sz = ?", (dim, sx, sy, sz)
        )
        return None if row is None else bytes(row["data"])

    async def put_many(self, items: Iterable[tuple[str, int, int, int, bytes]], *, t: int) -> None:
        rows = [(d, x, y, z, t, blob) for d, x, y, z, blob in items]
        if not rows:
            return
        async with self.db.transaction() as tx:
            await tx.executemany(
                "INSERT INTO world_sections (dim, sx, sy, sz, updated_at, data) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(dim, sx, sy, sz) DO UPDATE SET updated_at=excluded.updated_at, data=excluded.data",
                rows,
            )

    async def keys_in(self, dim: str, lo: tuple[int, int, int], hi: tuple[int, int, int]) -> list[tuple[int, int, int]]:
        rows = await self.db.fetch_all(
            "SELECT sx, sy, sz FROM world_sections WHERE dim = ? AND sx BETWEEN ? AND ? AND sy BETWEEN ? AND ? "
            "AND sz BETWEEN ? AND ?",
            (dim, lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]),
        )
        return [(r["sx"], r["sy"], r["sz"]) for r in rows]

    async def all_keys(self) -> list[tuple[str, int, int, int]]:
        rows = await self.db.fetch_all("SELECT dim, sx, sy, sz FROM world_sections")
        return [(r["dim"], r["sx"], r["sy"], r["sz"]) for r in rows]

    async def delete_all(self) -> None:
        await self.db.execute("DELETE FROM world_sections")


class ObservedRegistryRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def put_many(self, entries: Iterable[tuple[str, str, Doc]], *, t: int) -> None:
        rows = [(kind, name, t, to_json(doc)) for kind, name, doc in entries]
        if not rows:
            return
        async with self.db.transaction() as tx:
            await tx.executemany(
                "INSERT INTO registry (kind, name, updated_at, data) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(kind, name) DO UPDATE SET updated_at=excluded.updated_at, data=excluded.data",
                rows,
            )

    async def all(self) -> list[Doc]:
        return [from_json(r["data"]) for r in await self.db.fetch_all("SELECT data FROM registry ORDER BY kind, name")]


class BlueprintRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def put(self, bp_id: str, *, name: str, created_at: int, meta: Doc, data: bytes) -> None:
        await self.db.execute(
            "INSERT OR REPLACE INTO blueprints (id, name, created_at, meta, data) VALUES (?, ?, ?, ?, ?)",
            (bp_id, name, created_at, to_json(meta), data),
        )

    async def get_meta(self, bp_id: str) -> Doc | None:
        row = await self.db.fetch_one("SELECT meta FROM blueprints WHERE id = ?", (bp_id,))
        return None if row is None else from_json(row["meta"])

    async def get_data(self, bp_id: str) -> bytes | None:
        row = await self.db.fetch_one("SELECT data FROM blueprints WHERE id = ?", (bp_id,))
        return None if row is None else bytes(row["data"])

    async def list_meta(self) -> list[Doc]:
        return [
            from_json(r["meta"]) for r in await self.db.fetch_all("SELECT meta FROM blueprints ORDER BY created_at")
        ]

    async def delete(self, bp_id: str) -> None:
        await self.db.execute("DELETE FROM blueprints WHERE id = ?", (bp_id,))


class AppStateRepo:
    """Small key/value store for process-wide state (active snapshot, runtime settings)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, key: str, default: Any = None) -> Any:
        row = await self.db.fetch_one("SELECT value FROM app_state WHERE key = ?", (key,))
        return default if row is None else from_json(row["value"])

    async def set(self, key: str, value: Any) -> None:
        await self.db.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, to_json(value)),
        )

    async def delete(self, key: str) -> None:
        await self.db.execute("DELETE FROM app_state WHERE key = ?", (key,))


class ProgressionStatusRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def set(self, swarm_id: str, node_id: str, status: str, *, t: int) -> None:
        await self.db.execute(
            "INSERT INTO progression_status (swarm_id, node_id, status, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(swarm_id, node_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at",
            (swarm_id, node_id, status, t),
        )

    async def clear(self, swarm_id: str, node_id: str) -> None:
        await self.db.execute("DELETE FROM progression_status WHERE swarm_id = ? AND node_id = ?", (swarm_id, node_id))

    async def for_swarm(self, swarm_id: str) -> dict[str, str]:
        rows = await self.db.fetch_all("SELECT node_id, status FROM progression_status WHERE swarm_id = ?", (swarm_id,))
        return {r["node_id"]: r["status"] for r in rows}


class TaskLogRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(self, task_id: str, graph_id: str | None, *, t: int, event: str, data: Doc) -> None:
        await self.db.execute(
            "INSERT INTO task_log (task_id, graph_id, t, event, data) VALUES (?, ?, ?, ?, ?)",
            (task_id, graph_id, t, event, to_json(data)),
        )

    async def for_task(self, task_id: str, limit: int = 500) -> list[Doc]:
        rows = await self.db.fetch_all(
            "SELECT t, event, data FROM task_log WHERE task_id = ? ORDER BY id DESC LIMIT ?", (task_id, limit)
        )
        return [{"t": r["t"], "event": r["event"], "data": from_json(r["data"])} for r in reversed(rows)]


class CommandLogRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add_many(self, rows: Iterable[tuple[int, str, int, str, str, bool, int, Doc]]) -> None:
        values = [(tid, rid, t, kind, src, int(ok), ms, to_json(data)) for tid, rid, t, kind, src, ok, ms, data in rows]
        if not values:
            return
        async with self.db.transaction() as tx:
            await tx.executemany(
                "INSERT INTO command_log (turtle_id, request_id, t, kind, src, ok, ms, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                values,
            )

    async def for_turtle(self, turtle_id: int, limit: int = 200) -> list[Doc]:
        rows = await self.db.fetch_all(
            "SELECT request_id, t, kind, src, ok, ms, data FROM command_log WHERE turtle_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (turtle_id, limit),
        )
        return [
            {
                "request_id": r["request_id"],
                "t": r["t"],
                "kind": r["kind"],
                "src": r["src"],
                "ok": bool(r["ok"]),
                "ms": r["ms"],
                "data": from_json(r["data"]),
            }
            for r in rows
        ]

    async def prune(self, older_than_ms: int) -> None:
        await self.db.execute("DELETE FROM command_log WHERE t < ?", (older_than_ms,))


class Repositories:
    """Every repository, constructed over one database."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.turtles = TurtleRepo(db)
        self.swarms = SwarmRepo(db)
        self.containers = ContainerRepo(db)
        self.goals = GoalRepo(db)
        self.graphs = GraphRepo(db)
        self.graph_versions = GraphVersionRepo(db)
        self.tasks = TaskRepo(db)
        self.machines = MachineRepo(db)
        self.container_stock = ContainerStockRepo(db)
        self.sim_runs = SimRunRepo(db)
        self.world_sections = WorldSectionRepo(db)
        self.registry = ObservedRegistryRepo(db)
        self.blueprints = BlueprintRepo(db)
        self.app_state = AppStateRepo(db)
        self.progression = ProgressionStatusRepo(db)
        self.task_log = TaskLogRepo(db)
        self.command_log = CommandLogRepo(db)


__all__ = [
    "AppStateRepo",
    "BlueprintRepo",
    "CommandLogRepo",
    "ContainerRepo",
    "Doc",
    "GoalRepo",
    "GraphRepo",
    "GraphVersionRepo",
    "MachineRepo",
    "ObservedRegistryRepo",
    "ProgressionStatusRepo",
    "Repositories",
    "Row",
    "SimRunRepo",
    "SwarmRepo",
    "TaskLogRepo",
    "TaskRepo",
    "TurtleRepo",
    "WorldSectionRepo",
]
