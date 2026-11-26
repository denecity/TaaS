"""FTB Quests reader (IMPLEMENTATION_PLAN 5.6): `<client_path>/config/ftbquests/quests/`.

- `chapters/*.snbt` hold the quests (id, x, y, dependencies, tasks, rewards), parsed with the tolerant SNBT
  parser.
- `chapter_groups.snbt` names the groups.
- Titles and descriptions are inline (older packs) or in language files: `lang/<lang>.snbt`, or a folder
  `lang/<lang>/` (packs with a lang-splitter mod). Language files win, then `en_us`, then inline text.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from taas.content import (
    AdvancementTask,
    CustomTask,
    ItemTask,
    ProgressionNode,
    ProgressionSourceContext,
    ProgressionTask,
    SNBTError,
    rl,
    snbt_loads,
)

QUESTS_DIR = Path("config/ftbquests/quests")
_TAG_FILTER = re.compile(r"item_tag\(([^)]+)\)")
_FORMAT = re.compile(r"&[0-9a-fk-or]|§[0-9a-fk-or]")


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else [] if v is None else [v]  # pyright: ignore[reportUnknownVariableType]


def _plain(text: str) -> str:
    """Strips FTB colour codes (`&a`, `§b`)."""
    return _FORMAT.sub("", text).strip()


def _text(v: Any) -> str:
    if isinstance(v, list):
        return "\n".join(_plain(str(x)) for x in v if str(x).strip())  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return _plain(str(v)) if v is not None else ""


def _read(path: Path, issues: list[str]) -> dict[str, Any]:
    try:
        return _dict(snbt_loads(path.read_text(encoding="utf-8-sig", errors="replace")))
    except SNBTError as e:
        issues.append(f"{path.name}: {e}")
    except OSError as e:
        issues.append(f"{path.name}: {e}")
    return {}


def read_lang(quests: Path, language: str, issues: list[str]) -> dict[str, Any]:
    """Translation keys (`quest.<id>.title`, `quest.<id>.quest_desc`, `chapter.<id>.title`, ...)."""
    out: dict[str, Any] = {}
    for lang in dict.fromkeys(["en_us", language]):
        single = quests / "lang" / f"{lang}.snbt"
        if single.is_file():
            out.update(_read(single, issues))
        folder = quests / "lang" / lang
        if folder.is_dir():
            for f in sorted(folder.rglob("*.snbt")):
                out.update(_read(f, issues))
    return out


def _item_task(t: dict[str, Any]) -> ProgressionTask:
    item = t.get("item")
    count = int(t.get("count", 1) or 1)
    consume = bool(t.get("consume_items", False))
    item_id: str | None = None
    tag: str | None = None
    if isinstance(item, str):
        item_id = item
    else:
        d = _dict(item)
        item_id = str(d.get("id") or d.get("item") or "") or None
        if item_id in ("itemfilters:tag", "ftbfiltersystem:smart_filter"):
            nbt = _dict(d.get("tag")) or _dict(d.get("components"))
            value = nbt.get("value") or nbt.get("ftbfiltersystem:filter") or ""
            m = _TAG_FILTER.search(str(value))
            tag = rl(m.group(1)) if m else (rl(str(value)) if value and "(" not in str(value) else None)
            item_id = None
    if item_id is None and tag is None:
        return CustomTask(type="item", raw=t)
    return ItemTask(item=rl(item_id) if item_id else None, tag=tag, count=count, consume=consume)


def _task(t: dict[str, Any]) -> ProgressionTask:
    kind = str(t.get("type", "")).split(":")[-1]
    if kind == "item":
        return _item_task(t)
    if kind == "advancement" and isinstance(t.get("advancement"), str):
        return AdvancementTask(advancement=rl(str(t["advancement"])))
    return CustomTask(type=kind, raw=t)


def read_ftbquests(ctx: ProgressionSourceContext) -> list[ProgressionNode]:
    quests = ctx.client_path / QUESTS_DIR
    chapters_dir = quests / "chapters"
    if not chapters_dir.is_dir():
        return []
    lang = read_lang(quests, ctx.language, ctx.issues)

    def tr(kind: str, oid: str, field: str, inline: Any) -> str:
        v = lang.get(f"{kind}.{oid}.{field}")
        return _text(v) if v is not None else _text(inline)

    nodes: dict[str, ProgressionNode] = {}
    for f in sorted(chapters_dir.glob("*.snbt")):
        ch = _read(f, ctx.issues)
        chapter_id = str(ch.get("id") or f.stem)
        chapter_title = tr("chapter", chapter_id, "title", ch.get("title")) or str(ch.get("filename") or f.stem)
        for q in _list(ch.get("quests")):
            qd = _dict(q)
            qid = str(qd.get("id") or "")
            if not qid:
                continue
            tasks = [_task(_dict(t)) for t in _list(qd.get("tasks"))]
            title = tr("quest", qid, "title", qd.get("title"))
            if not title:
                first_task = next((t for t in _list(qd.get("tasks")) if _dict(t).get("id")), None)
                tid = str(_dict(first_task).get("id", ""))
                title = tr("task", tid, "title", _dict(first_task).get("title")) if tid else ""
            if not title and tasks and isinstance(tasks[0], ItemTask):
                title = tasks[0].item or f"#{tasks[0].tag}"
            icon = qd.get("icon")
            icon_item = icon if isinstance(icon, str) else _dict(icon).get("id")
            if icon_item is None and tasks and isinstance(tasks[0], ItemTask):
                icon_item = tasks[0].item
            nodes[f"ftbquests:{qid}"] = ProgressionNode(
                id=f"ftbquests:{qid}",
                source="ftbquests",
                title=title or qid,
                description=tr("quest", qid, "quest_desc", qd.get("description"))
                or tr("quest", qid, "quest_subtitle", qd.get("subtitle")),
                icon_item=rl(str(icon_item)) if isinstance(icon_item, str) and icon_item else None,
                tasks=tasks,
                rewards=[_dict(r) for r in _list(qd.get("rewards"))],
                dependencies=[f"ftbquests:{d}" for d in _list(qd.get("dependencies")) if isinstance(d, str)],
                optional=bool(qd.get("optional", False)),
                chapter=chapter_title,
                x=float(qd["x"]) if isinstance(qd.get("x"), (int, float)) else None,
                y=float(qd["y"]) if isinstance(qd.get("y"), (int, float)) else None,
            )
    for n in nodes.values():
        n.dependencies = [d for d in n.dependencies if d in nodes]
    return list(nodes.values())
