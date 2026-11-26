"""The item and block lists when there is no runtime export: derived from item models and item definitions, lang
keys, blockstates, loot tables and recipe outputs."""

from __future__ import annotations

from taas.content.models import BlockInfo, ItemInfo, namespace, rl
from taas.content.readers.blockstates import BlockStates
from taas.content.readers.common import ReadIssue, as_dict, load_json
from taas.content.readers.lang import display_name
from taas.content.vfs import VirtualFS


def template_models(vfs: VirtualFS) -> set[str]:
    """Item models used as a parent by other item models (`item/generated`, `item/handheld`, ...)."""
    out: set[str] = set()
    for path in vfs.files("assets/", ".json"):
        if "/models/item/" not in path:
            continue
        try:
            parent = as_dict(load_json(vfs.read(path), path)).get("parent")
        except ReadIssue:
            continue
        if isinstance(parent, str) and "item/" in parent:
            out.add(rl(parent))
    return out


def item_ids_from_assets(vfs: VirtualFS) -> dict[str, str | None]:
    """Item id → its model id, from `models/item/` and (1.21.4+) `items/` definitions."""
    out: dict[str, str | None] = {}
    for path in vfs.files("assets/", ".json"):
        parts = path.split("/", 2)
        if len(parts) != 3:
            continue
        ns, rest = parts[1], parts[2]
        if rest.startswith("models/item/"):
            name = rest[len("models/item/") : -5]
            out.setdefault(f"{ns}:{name}", f"{ns}:item/{name}")
        elif rest.startswith("items/"):
            out.setdefault(f"{ns}:{rest[len('items/') : -5]}", None)
    return out


def derive_items(
    vfs: VirtualFS,
    lang: dict[str, str],
    blockstates: dict[str, BlockStates],
    recipe_outputs: set[str],
    mod_ids: set[str],
) -> tuple[dict[str, ItemInfo], dict[str, BlockInfo]]:
    assets = item_ids_from_assets(vfs)
    templates = template_models(vfs)
    items: dict[str, ItemInfo] = {}
    for item_id, model in assets.items():
        named = f"item.{item_id.replace(':', '.')}" in lang or f"block.{item_id.replace(':', '.')}" in lang
        if model in templates and not named:
            continue  # a parent template such as item/generated, not an item
        items[item_id] = ItemInfo(id=item_id, model=model)
    for key in lang:
        if key.startswith("item.") and key.count(".") == 2:
            _, ns, name = key.split(".")
            items.setdefault(f"{ns}:{name}", ItemInfo(id=f"{ns}:{name}"))
    for out in recipe_outputs:
        items.setdefault(rl(out), ItemInfo(id=rl(out)))
    blocks: dict[str, BlockInfo] = {}
    for block_id, bs in blockstates.items():
        default = {k: v[0] for k, v in bs.properties.items()}
        blocks[block_id] = BlockInfo(
            id=block_id,
            name=display_name(lang, "block", block_id),
            mod=namespace(block_id),
            states=bs.properties,
            default_state=default,
            item=block_id if block_id in items else None,
        )
        if block_id in items:
            items[block_id].block = block_id
    for item in items.values():
        item.name = display_name(lang, "item", item.id)
        item.mod = namespace(item.id)
    known = mod_ids | {"minecraft"}
    return (
        {k: v for k, v in items.items() if namespace(k) in known or not mod_ids},
        {k: v for k, v in blocks.items() if namespace(k) in known or not mod_ids},
    )
