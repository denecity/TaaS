"""SQLite access through aiosqlite: one writer connection and a small reader pool, WAL mode (plan 3.9).

Every database call is wrapped in `clock.busy()`, so a virtual clock never advances while SQLite works in its
thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncGenerator, Iterable, Sequence
from pathlib import Path
from typing import Any

import aiosqlite

from taas.core import Clock

log = logging.getLogger("taas.db")

Row = dict[str, Any]
Params = Sequence[Any] | dict[str, Any]

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
)


def to_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def from_json(text: str | bytes | None) -> Any:
    return None if text is None else json.loads(text)


class Tx:
    """A write transaction. Created by `Database.transaction()`."""

    def __init__(self, conn: aiosqlite.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    async def execute(self, sql: str, params: Params = ()) -> int:
        """Runs one statement. Returns `lastrowid`."""
        with self._clock.busy():
            cur = await self._conn.execute(sql, params)
            rowid = cur.lastrowid or 0
            await cur.close()
            return rowid

    async def executemany(self, sql: str, rows: Iterable[Params]) -> None:
        with self._clock.busy():
            await self._conn.executemany(sql, rows)

    async def fetch_all(self, sql: str, params: Params = ()) -> list[Row]:
        with self._clock.busy():
            async with self._conn.execute(sql, params) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def fetch_one(self, sql: str, params: Params = ()) -> Row | None:
        with self._clock.busy():
            async with self._conn.execute(sql, params) as cur:
                r = await cur.fetchone()
                return dict(r) if r is not None else None


class Database:
    """Async SQLite database. `open()` before use, `close()` at shutdown."""

    def __init__(self, path: Path | str, clock: Clock, readers: int = 3) -> None:
        self.path = str(path)
        self._clock = clock
        self._n_readers = 0 if self.path == ":memory:" else readers
        self._writer: aiosqlite.Connection | None = None
        self._readers: asyncio.Queue[aiosqlite.Connection] = asyncio.Queue()
        self._reader_conns: list[aiosqlite.Connection] = []
        self._write_lock = asyncio.Lock()

    async def _connect(self, *, read_only: bool) -> aiosqlite.Connection:
        with self._clock.busy():
            conn = await aiosqlite.connect(self.path, isolation_level=None)
            conn.row_factory = aiosqlite.Row
            for pragma in _PRAGMAS:
                await conn.execute(pragma)
            if read_only:
                await conn.execute("PRAGMA query_only=ON")
        return conn

    async def open(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._writer = await self._connect(read_only=False)
        for _ in range(self._n_readers):
            conn = await self._connect(read_only=True)
            self._reader_conns.append(conn)
            self._readers.put_nowait(conn)

    async def close(self) -> None:
        with self._clock.busy():
            for conn in self._reader_conns:
                await conn.close()
            if self._writer is not None:
                await self._writer.close()
        self._reader_conns.clear()
        self._writer = None

    @property
    def writer(self) -> aiosqlite.Connection:
        if self._writer is None:
            raise RuntimeError("database is not open")
        return self._writer

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncGenerator[Tx]:
        """One write transaction (BEGIN IMMEDIATE ... COMMIT, rolled back on error)."""
        async with self._write_lock:
            tx = Tx(self.writer, self._clock)
            # Every phase rolls back when it fails or is cancelled: a cancelled await doesn't stop the statement in
            # aiosqlite's thread, and a connection left inside a transaction breaks every later write.
            try:
                await tx.execute("BEGIN IMMEDIATE")
                yield tx
                await tx.execute("COMMIT")
            except BaseException:
                await self._rollback()
                raise

    async def _rollback(self) -> None:
        with self._clock.busy():
            try:
                await self.writer.rollback()  # queued after the cancelled statement; a no-op outside a transaction
            except Exception:
                log.warning("rollback failed", exc_info=True)

    async def execute(self, sql: str, params: Params = ()) -> int:
        """A single-statement write transaction."""
        async with self.transaction() as tx:
            return await tx.execute(sql, params)

    async def executescript(self, script: str) -> None:
        async with self._write_lock:
            with self._clock.busy():
                await self.writer.executescript(script)

    @contextlib.asynccontextmanager
    async def _reader(self) -> AsyncGenerator[aiosqlite.Connection]:
        if self._n_readers == 0:
            async with self._write_lock:
                yield self.writer
            return
        conn = await self._readers.get()
        try:
            yield conn
        finally:
            self._readers.put_nowait(conn)

    async def fetch_all(self, sql: str, params: Params = ()) -> list[Row]:
        async with self._reader() as conn:
            with self._clock.busy():
                async with conn.execute(sql, params) as cur:
                    return [dict(r) for r in await cur.fetchall()]

    async def fetch_one(self, sql: str, params: Params = ()) -> Row | None:
        async with self._reader() as conn:
            with self._clock.busy():
                async with conn.execute(sql, params) as cur:
                    r = await cur.fetchone()
                    return dict(r) if r is not None else None

    async def fetch_value(self, sql: str, params: Params = ()) -> Any:
        row = await self.fetch_one(sql, params)
        return None if row is None else next(iter(row.values()))
