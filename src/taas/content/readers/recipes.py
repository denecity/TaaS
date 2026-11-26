"""Raw recipe JSON by id, from `data/*/recipe/` (1.21) and the legacy `recipes/` folder. Load conditions
(`neoforge:conditions`, `forge:conditions`, `fabric:load_conditions`) are evaluated against the loaded mods."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from taas.content.models import RecipeSource
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import VirtualFS

CONDITION_KEYS = ("neoforge:conditions", "forge:conditions", "conditions", "fabric:load_conditions")


@dataclass
class RawRecipe:
    id: str
    json: dict[str, Any]
    source: RecipeSource
    path: str


def condition_ok(c: Any, mods: set[str], items: set[str] | None = None) -> bool:
    """Evaluates one load condition. Unknown condition types count as true (we can't evaluate them, and the game
    loads the recipe whenever they hold)."""
    d = as_dict(c)
    t = str(d.get("type") or d.get("condition") or "").split(":", 1)[-1]
    if t == "mod_loaded":
        return str(d.get("modid") or d.get("mod") or "") in mods
    if t == "all_mods_loaded":
        return all(str(m) in mods for m in as_list(d.get("values")))
    if t == "any_mods_loaded":
        return any(str(m) in mods for m in as_list(d.get("values")))
    if t == "not":
        return not condition_ok(d.get("value"), mods, items)
    if t in ("and", "all"):
        return all(condition_ok(x, mods, items) for x in as_list(d.get("values") or d.get("conditions")))
    if t in ("or", "any"):
        return any(condition_ok(x, mods, items) for x in as_list(d.get("values") or d.get("conditions")))
    if t == "false":
        return False
    if t == "item_exists" and items is not None:
        return str(d.get("item")) in items
    return True


def conditions_ok(doc: dict[str, Any], mods: set[str], items: set[str] | None = None) -> bool:
    for key in CONDITION_KEYS:
        if key in doc:
            conds: Any = doc[key]
            if not all(condition_ok(c, mods, items) for c in as_list(conds)):
                return False
    return True


def read_recipes(vfs: VirtualFS, mods: set[str], issues: list[str]) -> dict[str, RawRecipe]:
    out: dict[str, RawRecipe] = {}
    for folder in ("recipes", "recipe"):  # legacy first, so `recipe/` wins for the same id
        for ns, path, file in vfs.glob_data(folder):
            layer = vfs.layer_of(file)
            try:
                doc = load_json(vfs.read(file), file)
            except ReadIssue as e:
                issues.append(str(e))
                continue
            d = as_dict(doc)
            rid = f"{ns}:{path}"
            if not d or not conditions_ok(d, mods):
                out.pop(rid, None)
                continue
            if "type" not in d:
                continue
            source: RecipeSource = "jar" if layer is None or layer.kind in ("vanilla", "mod") else "datapack"
            out[rid] = RawRecipe(rid, d, source, file)
    return out
