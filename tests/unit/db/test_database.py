from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from taas.core import RealClock
from taas.db import Database


@pytest.mark.parametrize("ticks", [0, 1, 2, 3, 5, 8])
async def test_a_cancelled_write_leaves_no_open_transaction(tmp_path: Path, ticks: int) -> None:
    db = Database(tmp_path / "t.sqlite", RealClock())
    await db.open()
    try:
        await db.execute("CREATE TABLE t (v INTEGER)")

        async def write() -> None:
            async with db.transaction() as tx:
                await tx.execute("INSERT INTO t VALUES (1)")
                await tx.execute("INSERT INTO t VALUES (2)")

        job = asyncio.get_running_loop().create_task(write())
        for _ in range(ticks):
            await asyncio.sleep(0)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        await db.execute("INSERT INTO t VALUES (3)")  # failed with "cannot start a transaction within a transaction"
        values = [r["v"] for r in await db.fetch_all("SELECT v FROM t ORDER BY v")]
        assert values in ([3], [1, 2, 3])  # all or nothing of the cancelled write
    finally:
        await db.close()
