"""Numbered SQL migrations (`migrations/0001_name.sql`, ...) tracked in `schema_migrations`."""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from importlib import resources

from taas.db.database import Database

log = logging.getLogger("taas.db")

_NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
_BLANK = "; \n\r\t"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def available_migrations() -> list[Migration]:
    """Migrations shipped with the package, in version order."""
    out: list[Migration] = []
    for entry in resources.files("taas.db").joinpath("migrations").iterdir():
        m = _NAME_RE.match(entry.name)
        if m:
            out.append(Migration(int(m.group(1)), m.group(2), entry.read_text(encoding="utf-8")))
    out.sort(key=lambda mig: mig.version)
    versions = [mig.version for mig in out]
    if len(set(versions)) != len(versions):
        raise RuntimeError(f"duplicate migration versions: {versions}")
    return out


def split_sql(script: str) -> list[str]:
    """Splits a SQL script into complete statements (handles `;` inside strings and trigger bodies)."""
    out: list[str] = []
    buf = ""
    for piece in script.split(";"):
        buf += piece + ";"
        if sqlite3.complete_statement(buf):
            if buf.strip(_BLANK):
                out.append(buf.strip())
            buf = ""
    if buf.strip(_BLANK):
        out.append(buf.strip())
    return out


async def migrate(db: Database, migrations: list[Migration] | None = None) -> list[int]:
    """Applies every migration not yet recorded. Each one runs in its own transaction. Returns applied versions."""
    await db.executescript(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    done = {r["version"] for r in await db.fetch_all("SELECT version FROM schema_migrations")}
    applied: list[int] = []
    for mig in migrations if migrations is not None else available_migrations():
        if mig.version in done:
            continue
        # Statements run one by one inside one transaction: DDL is transactional in SQLite, so a failing
        # migration leaves nothing behind (executescript would commit what ran before the error).
        async with db.transaction() as tx:
            for statement in split_sql(mig.sql):
                await tx.execute(statement)
            await tx.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (mig.version, mig.name))
        log.info("applied migration %04d_%s", mig.version, mig.name)
        applied.append(mig.version)
    return applied
