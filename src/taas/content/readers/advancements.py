"""Advancement trees as progression nodes (IMPLEMENTATION_PLAN 5.6). Advancements without a `display` (recipe
unlocks and other hidden ones) are skipped."""

from __future__ import annotations

from typing import Any

from taas.content.models import AdvancementTask, CustomTask, ItemTask, ProgressionNode, ProgressionTask, rl
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.readers.lang import text_component
from taas.content.vfs import VirtualFS


def _item_of(v: Any) -> str | None:
    d = as_dict(v)
    for k in ("id", "item"):
        if isinstance(d.get(k), str):
            return rl(str(d[k]))
    return None


def _tasks(criteria: dict[str, Any]) -> list[ProgressionTask]:
    out: list[ProgressionTask] = []
    for name, c in criteria.items():
        cd = as_dict(c)
        trigger = str(cd.get("trigger", "")).split(":", 1)[-1]
        cond = as_dict(cd.get("conditions"))
        if trigger == "inventory_changed":
            for pred in as_list(cond.get("items")):
                pd = as_dict(pred)
                items: Any = pd.get("items")
                count = as_dict(pd.get("count"))
                n = (
                    int(count.get("min", 1) or 1)
                    if count
                    else int(pd.get("count", 1) or 1)
                    if isinstance(pd.get("count"), int)
                    else 1
                )
                if isinstance(items, str):
                    if items.startswith("#"):
                        out.append(ItemTask(tag=rl(items), count=n))
                    else:
                        out.append(ItemTask(item=rl(items), count=n))
                elif isinstance(items, list):
                    for i in items:  # pyright: ignore[reportUnknownVariableType]
                        out.append(ItemTask(item=rl(str(i)), count=n))  # pyright: ignore[reportUnknownArgumentType]
                elif isinstance(pd.get("tag"), str):
                    out.append(ItemTask(tag=rl(str(pd["tag"])), count=n))
        else:
            out.append(CustomTask(type=f"advancement:{trigger}", raw={"criterion": name, **cd}))
    return out


def parse_advancement(adv_id: str, doc: dict[str, Any], lang: dict[str, str]) -> ProgressionNode | None:
    display = as_dict(doc.get("display"))
    if not display:
        return None
    parent = doc.get("parent")
    deps = [rl(parent)] if isinstance(parent, str) else []
    tasks = _tasks(as_dict(doc.get("criteria")))
    return ProgressionNode(
        id=f"advancement:{adv_id}",
        source="advancement",
        title=text_component(display.get("title"), lang) or adv_id,
        description=text_component(display.get("description"), lang),
        icon_item=_item_of(display.get("icon")),
        tasks=tasks,
        rewards=[as_dict(doc.get("rewards"))] if doc.get("rewards") else [],
        dependencies=[f"advancement:{d}" for d in deps],
        optional=bool(display.get("hidden", False)),
        chapter=adv_id.split("/", 1)[0] if "/" in adv_id else namespace_of(adv_id),
    )


def namespace_of(adv_id: str) -> str:
    return adv_id.split(":", 1)[0]


def read_advancements(vfs: VirtualFS, lang: dict[str, str], issues: list[str]) -> list[ProgressionNode]:
    nodes: dict[str, ProgressionNode] = {}
    for folder in ("advancements", "advancement"):
        for ns, path, file in vfs.glob_data(folder):
            if path.startswith("recipes/"):
                continue
            try:
                doc = as_dict(load_json(vfs.read(file), file))
            except ReadIssue as e:
                issues.append(str(e))
                continue
            node = parse_advancement(f"{ns}:{path}", doc, lang)
            if node is not None:
                nodes[node.id] = node
    ids = set(nodes)
    for n in nodes.values():
        n.dependencies = [d for d in n.dependencies if d in ids]
    return list(nodes.values())


__all__ = ["AdvancementTask", "parse_advancement", "read_advancements"]
