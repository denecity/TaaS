"""One content snapshot on disk: `data/content/<snap_id>.sqlite` plus `data/content/<snap_id>/assets/`
(IMPLEMENTATION_PLAN 5.3).

Synchronous sqlite3: the builder writes from a worker process, and `ContentService` reads through
`clock.run_sync`. A snapshot is read-only once complete.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from taas.content.models import (
    BlockInfo,
    ItemInfo,
    LootDrop,
    ModInfo,
    ProgressionNode,
    Recipe,
    ReportEntry,
    SnapshotInfo,
)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stages (name TEXT PRIMARY KEY, finished_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mods (id TEXT PRIMARY KEY, doc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS translations (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, name TEXT NOT NULL, mod TEXT NOT NULL, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS items_name ON items (name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS blocks (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, mod TEXT NOT NULL, item TEXT, doc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS block_states (
    block TEXT NOT NULL, state TEXT NOT NULL, models TEXT NOT NULL, PRIMARY KEY (block, state)
);
CREATE TABLE IF NOT EXISTS tags (registry TEXT NOT NULL, tag TEXT NOT NULL, PRIMARY KEY (registry, tag));
CREATE TABLE IF NOT EXISTS tag_members (
    registry TEXT NOT NULL, tag TEXT NOT NULL, member TEXT NOT NULL, PRIMARY KEY (registry, tag, member)
);
CREATE INDEX IF NOT EXISTS tag_members_member ON tag_members (registry, member);
CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, process_type TEXT NOT NULL, source TEXT NOT NULL,
    confidence TEXT NOT NULL, plannable INTEGER NOT NULL, doc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recipes_type ON recipes (type);
CREATE TABLE IF NOT EXISTS recipe_inputs (recipe TEXT NOT NULL, slot INTEGER NOT NULL, ref TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recipe_inputs_ref ON recipe_inputs (ref);
CREATE INDEX IF NOT EXISTS recipe_inputs_recipe ON recipe_inputs (recipe);
CREATE TABLE IF NOT EXISTS recipe_outputs (
    recipe TEXT NOT NULL, item TEXT NOT NULL, count INTEGER NOT NULL, chance REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS recipe_outputs_item ON recipe_outputs (item);
CREATE INDEX IF NOT EXISTS recipe_outputs_recipe ON recipe_outputs (recipe);
CREATE TABLE IF NOT EXISTS loot_drops (block TEXT NOT NULL, item TEXT NOT NULL, doc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS loot_drops_block ON loot_drops (block);
CREATE INDEX IF NOT EXISTS loot_drops_item ON loot_drops (item);
CREATE TABLE IF NOT EXISTS models_resolved (
    block TEXT NOT NULL, state TEXT NOT NULL, descriptor TEXT NOT NULL, PRIMARY KEY (block, state)
);
CREATE TABLE IF NOT EXISTS textures (
    id TEXT PRIMARY KEY, page INTEGER NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
    w INTEGER NOT NULL, h INTEGER NOT NULL, frames INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS icons (item TEXT PRIMARY KEY, file TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS progression_nodes (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, chapter TEXT, doc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS progression_edges (
    node TEXT NOT NULL, depends_on TEXT NOT NULL, PRIMARY KEY (node, depends_on)
);
CREATE TABLE IF NOT EXISTS import_report (
    level TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, path TEXT, count INTEGER NOT NULL
);
"""


def _dumps(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), sort_keys=True)


class SnapshotStore:
    """A snapshot database. Thread-safe for the single-connection use we make of it."""

    def __init__(self, path: Path, *, readonly: bool = False) -> None:
        self.path = path
        self.readonly = readonly
        uri = f"file:{path.as_posix()}?mode=ro" if readonly else f"file:{path.as_posix()}"
        if not readonly:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._lock = threading.Lock()
        if not readonly:
            self._conn.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;")
            self._conn.executescript(SCHEMA)

    @property
    def assets_dir(self) -> Path:
        return self.path.with_suffix("") / "assets"

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Generator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def _all(self, sql: str, args: Iterable[Any] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._conn.execute(sql, tuple(args)).fetchall()

    def _one(self, sql: str, args: Iterable[Any] = ()) -> tuple[Any, ...] | None:
        with self._lock:
            row: tuple[Any, ...] | None = self._conn.execute(sql, tuple(args)).fetchone()
            return row

    # -- meta and stages
    def get_meta(self, key: str) -> Any:
        row = self._one("SELECT value FROM meta WHERE key = ?", (key,))
        return None if row is None else json.loads(row[0])

    def set_meta(self, conn: sqlite3.Connection, key: str, value: Any) -> None:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, _dumps(value)),
        )

    def info(self) -> SnapshotInfo | None:
        raw = self.get_meta("info")
        return None if raw is None else SnapshotInfo.model_validate(raw)

    def stages_done(self) -> set[str]:
        return {r[0] for r in self._all("SELECT name FROM stages")}

    def mark_stage(self, conn: sqlite3.Connection, name: str, t: int) -> None:
        conn.execute("INSERT OR REPLACE INTO stages (name, finished_at) VALUES (?, ?)", (name, t))

    @staticmethod
    def clear(conn: sqlite3.Connection, *tables: str) -> None:
        for t in tables:
            conn.execute(f"DELETE FROM {t}")

    # -- writes (inside `tx`)
    @staticmethod
    def put_mods(conn: sqlite3.Connection, mods: Iterable[ModInfo]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO mods (id, doc) VALUES (?, ?)", [(m.id, m.model_dump_json()) for m in mods]
        )

    @staticmethod
    def put_translations(conn: sqlite3.Connection, lang: dict[str, str]) -> None:
        conn.executemany("INSERT OR REPLACE INTO translations (key, value) VALUES (?, ?)", list(lang.items()))

    @staticmethod
    def put_tags(conn: sqlite3.Connection, tags: dict[str, dict[str, list[str]]]) -> None:
        for registry, by_tag in tags.items():
            conn.executemany(
                "INSERT OR REPLACE INTO tags (registry, tag) VALUES (?, ?)", [(registry, t) for t in by_tag]
            )
            conn.executemany(
                "INSERT OR IGNORE INTO tag_members (registry, tag, member) VALUES (?, ?, ?)",
                [(registry, t, m) for t, members in by_tag.items() for m in members],
            )

    @staticmethod
    def put_recipes(conn: sqlite3.Connection, recipes: Iterable[Recipe]) -> None:
        for r in recipes:
            conn.execute("DELETE FROM recipe_inputs WHERE recipe = ?", (r.id,))
            conn.execute("DELETE FROM recipe_outputs WHERE recipe = ?", (r.id,))
            conn.execute(
                "INSERT OR REPLACE INTO recipes (id, type, process_type, source, confidence, plannable, doc) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r.id, r.type, r.process_type, r.source, r.confidence, int(r.plannable), r.model_dump_json()),
            )
            conn.executemany(
                "INSERT INTO recipe_inputs (recipe, slot, ref) VALUES (?, ?, ?)",
                [(r.id, i, ref) for i, ing in enumerate(r.inputs) for ref in ing.refs()],
            )
            conn.executemany(
                "INSERT INTO recipe_outputs (recipe, item, count, chance) VALUES (?, ?, ?, ?)",
                [(r.id, o.item, o.count, o.chance) for o in r.outputs],
            )

    @staticmethod
    def put_items(conn: sqlite3.Connection, items: Iterable[ItemInfo]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO items (id, name, mod, doc) VALUES (?, ?, ?, ?)",
            [(i.id, i.name, i.mod, i.model_dump_json()) for i in items],
        )

    @staticmethod
    def put_blocks(conn: sqlite3.Connection, blocks: Iterable[BlockInfo]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO blocks (id, name, mod, item, doc) VALUES (?, ?, ?, ?, ?)",
            [(b.id, b.name, b.mod, b.item, b.model_dump_json()) for b in blocks],
        )

    @staticmethod
    def put_block_states(conn: sqlite3.Connection, rows: Iterable[tuple[str, str, list[dict[str, Any]]]]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO block_states (block, state, models) VALUES (?, ?, ?)",
            [(b, s, _dumps(m)) for b, s, m in rows],
        )

    @staticmethod
    def put_loot(conn: sqlite3.Connection, drops: Iterable[LootDrop]) -> None:
        conn.executemany(
            "INSERT INTO loot_drops (block, item, doc) VALUES (?, ?, ?)",
            [(d.block, d.item, d.model_dump_json()) for d in drops],
        )

    @staticmethod
    def put_descriptors(conn: sqlite3.Connection, rows: Iterable[tuple[str, str, dict[str, Any]]]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO models_resolved (block, state, descriptor) VALUES (?, ?, ?)",
            [(b, s, _dumps(d)) for b, s, d in rows],
        )

    @staticmethod
    def put_textures(conn: sqlite3.Connection, rows: Iterable[tuple[str, int, int, int, int, int, int]]) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO textures (id, page, x, y, w, h, frames) VALUES (?, ?, ?, ?, ?, ?, ?)", list(rows)
        )

    @staticmethod
    def put_icon(conn: sqlite3.Connection, item: str, file: str, kind: str) -> None:
        conn.execute("INSERT OR REPLACE INTO icons (item, file, kind) VALUES (?, ?, ?)", (item, file, kind))

    @staticmethod
    def put_nodes(conn: sqlite3.Connection, nodes: Iterable[ProgressionNode]) -> None:
        for n in nodes:
            conn.execute(
                "INSERT OR REPLACE INTO progression_nodes (id, source, chapter, doc) VALUES (?, ?, ?, ?)",
                (n.id, n.source, n.chapter, n.model_dump_json()),
            )
            conn.executemany(
                "INSERT OR IGNORE INTO progression_edges (node, depends_on) VALUES (?, ?)",
                [(n.id, d) for d in n.dependencies],
            )

    @staticmethod
    def put_report(conn: sqlite3.Connection, entries: Iterable[ReportEntry]) -> None:
        conn.executemany(
            "INSERT INTO import_report (level, kind, message, path, count) VALUES (?, ?, ?, ?, ?)",
            [(e.level, e.kind, e.message, e.path, e.count) for e in entries],
        )

    # -- reads
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for t in ("mods", "items", "blocks", "tags", "recipes", "loot_drops", "textures", "icons", "progression_nodes"):
            row = self._one(f"SELECT COUNT(*) FROM {t}")
            out[t] = int(row[0]) if row else 0
        return out

    def mods(self) -> list[ModInfo]:
        return [ModInfo.model_validate_json(r[0]) for r in self._all("SELECT doc FROM mods ORDER BY id")]

    def mod_ids(self) -> set[str]:
        return {r[0] for r in self._all("SELECT id FROM mods")}

    def translations(self) -> dict[str, str]:
        return {r[0]: r[1] for r in self._all("SELECT key, value FROM translations")}

    def translate(self, key: str) -> str | None:
        row = self._one("SELECT value FROM translations WHERE key = ?", (key,))
        return None if row is None else str(row[0])

    def item(self, item_id: str) -> ItemInfo | None:
        row = self._one("SELECT doc FROM items WHERE id = ?", (item_id,))
        return None if row is None else ItemInfo.model_validate_json(row[0])

    def items(self, ids: Iterable[str] | None = None) -> list[ItemInfo]:
        if ids is None:
            rows = self._all("SELECT doc FROM items ORDER BY id")
        else:
            wanted = list(ids)
            rows = [r for i in wanted if (r := self._one("SELECT doc FROM items WHERE id = ?", (i,))) is not None]
        return [ItemInfo.model_validate_json(r[0]) for r in rows]

    def item_ids(self) -> set[str]:
        return {r[0] for r in self._all("SELECT id FROM items")}

    def search_items(self, query: str, limit: int = 50, mod: str | None = None) -> list[ItemInfo]:
        """Name or id contains the words; `@mod` keeps one mod's items, `#tag` (or `#ns:tag`) one tag's members."""
        words: list[str] = []
        tags: list[str] = []
        for w in query.split():
            if w.startswith("@") and len(w) > 1:
                mod = w[1:]
            elif w.startswith("#") and len(w) > 1:
                tags.append(w[1:] if ":" in w else f"minecraft:{w[1:]}")
            else:
                words.append(w)
        text = " ".join(words)
        q = f"%{text}%"
        args: list[Any] = [q, q]
        sql = "SELECT doc FROM items WHERE (name LIKE ? COLLATE NOCASE OR id LIKE ?)"
        if mod:
            sql += " AND (mod = ? OR id LIKE ?)"
            args += [mod, f"{mod}:%"]
        for tag in tags:
            sql += " AND id IN (SELECT member FROM tag_members WHERE registry = 'item' AND tag = ?)"
            args.append(tag)
        sql += " ORDER BY CASE WHEN name LIKE ? COLLATE NOCASE THEN 0 ELSE 1 END, length(name), id LIMIT ?"
        args += [f"{text}%", limit]
        return [ItemInfo.model_validate_json(r[0]) for r in self._all(sql, args)]

    def block(self, block_id: str) -> BlockInfo | None:
        row = self._one("SELECT doc FROM blocks WHERE id = ?", (block_id,))
        return None if row is None else BlockInfo.model_validate_json(row[0])

    def blocks(self) -> list[BlockInfo]:
        return [BlockInfo.model_validate_json(r[0]) for r in self._all("SELECT doc FROM blocks ORDER BY id")]

    def block_states(self, block_id: str) -> dict[str, list[dict[str, Any]]]:
        return {
            r[0]: json.loads(r[1])
            for r in self._all("SELECT state, models FROM block_states WHERE block = ?", (block_id,))
        }

    def descriptors(self, block_id: str) -> dict[str, dict[str, Any]]:
        rows = self._all("SELECT state, descriptor FROM models_resolved WHERE block = ?", (block_id,))
        return {r[0]: json.loads(r[1]) for r in rows}

    def tags_of(self, registry: str, member: str) -> list[str]:
        rows = self._all(
            "SELECT tag FROM tag_members WHERE registry = ? AND member = ? ORDER BY tag", (registry, member)
        )
        return [r[0] for r in rows]

    def tag_members(self, registry: str, tag: str) -> list[str]:
        rows = self._all(
            "SELECT member FROM tag_members WHERE registry = ? AND tag = ? ORDER BY member", (registry, tag)
        )
        return [r[0] for r in rows]

    def tags(self, registry: str | None = None) -> dict[str, dict[str, list[str]]]:
        out: dict[str, dict[str, list[str]]] = {}
        sql = "SELECT t.registry, t.tag, m.member FROM tags t LEFT JOIN tag_members m USING (registry, tag)"
        rows = self._all(sql + (" WHERE t.registry = ?" if registry else ""), (registry,) if registry else ())
        for reg, tag, member in rows:
            lst = out.setdefault(reg, {}).setdefault(tag, [])
            if member is not None:
                lst.append(member)
        return out

    def recipe(self, recipe_id: str) -> Recipe | None:
        row = self._one("SELECT doc FROM recipes WHERE id = ?", (recipe_id,))
        return None if row is None else Recipe.model_validate_json(row[0])

    def recipes(self, *, type_: str | None = None, limit: int | None = None) -> list[Recipe]:
        sql = "SELECT doc FROM recipes" + (" WHERE type = ?" if type_ else "") + " ORDER BY id"
        args: list[Any] = [type_] if type_ else []
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        return [Recipe.model_validate_json(r[0]) for r in self._all(sql, args)]

    def recipes_for(self, item: str) -> list[Recipe]:
        """Recipes producing `item`."""
        rows = self._all(
            "SELECT DISTINCT r.doc FROM recipe_outputs o JOIN recipes r ON r.id = o.recipe WHERE o.item = ? "
            "ORDER BY r.id",
            (item,),
        )
        return [Recipe.model_validate_json(r[0]) for r in rows]

    def uses_of(self, item: str) -> list[Recipe]:
        """Recipes consuming `item`, directly or through one of its item tags."""
        refs = [item, *(f"#{t}" for t in self.tags_of("item", item))]
        marks = ",".join("?" for _ in refs)
        rows = self._all(
            f"SELECT DISTINCT r.doc FROM recipe_inputs i JOIN recipes r ON r.id = i.recipe WHERE i.ref IN ({marks}) "
            "ORDER BY r.id",
            refs,
        )
        return [Recipe.model_validate_json(r[0]) for r in rows]

    def recipe_types(self) -> dict[str, int]:
        return {r[0]: int(r[1]) for r in self._all("SELECT type, COUNT(*) FROM recipes GROUP BY type ORDER BY 2 DESC")}

    def drops_of(self, block: str) -> list[LootDrop]:
        return [
            LootDrop.model_validate_json(r[0])
            for r in self._all("SELECT doc FROM loot_drops WHERE block = ?", (block,))
        ]

    def dropped_by(self, item: str) -> list[LootDrop]:
        return [
            LootDrop.model_validate_json(r[0]) for r in self._all("SELECT doc FROM loot_drops WHERE item = ?", (item,))
        ]

    def all_drops(self) -> list[LootDrop]:
        return [LootDrop.model_validate_json(r[0]) for r in self._all("SELECT doc FROM loot_drops")]

    def texture(self, tex_id: str) -> dict[str, int] | None:
        row = self._one("SELECT page, x, y, w, h, frames FROM textures WHERE id = ?", (tex_id,))
        if row is None:
            return None
        return dict(zip(("page", "x", "y", "w", "h", "frames"), (int(v) for v in row), strict=True))

    def icon(self, item: str) -> tuple[str, str] | None:
        row = self._one("SELECT file, kind FROM icons WHERE item = ?", (item,))
        return None if row is None else (str(row[0]), str(row[1]))

    def icon_items(self) -> set[str]:
        return {r[0] for r in self._all("SELECT item FROM icons")}

    def nodes(self, source: str | None = None) -> list[ProgressionNode]:
        sql = "SELECT doc FROM progression_nodes" + (" WHERE source = ?" if source else "") + " ORDER BY id"
        return [ProgressionNode.model_validate_json(r[0]) for r in self._all(sql, (source,) if source else ())]

    def node(self, node_id: str) -> ProgressionNode | None:
        row = self._one("SELECT doc FROM progression_nodes WHERE id = ?", (node_id,))
        return None if row is None else ProgressionNode.model_validate_json(row[0])

    def report(self) -> list[ReportEntry]:
        rows = self._all("SELECT level, kind, message, path, count FROM import_report ORDER BY rowid")
        return [ReportEntry(level=r[0], kind=r[1], message=r[2], path=r[3], count=int(r[4])) for r in rows]
