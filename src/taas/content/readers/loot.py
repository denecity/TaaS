"""Block loot tables → possible drops, with what matters for turtles: silk touch, fortune, explosions, chance."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from taas.content.models import LootDrop, rl
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import VirtualFS


@dataclass(frozen=True)
class _Ctx:
    chance: float = 1.0
    silk: bool | None = None
    survives_explosion: bool = False


def _silk(cond: dict[str, Any]) -> bool | None:
    """True if the condition requires silk touch, False if it forbids it, None if it doesn't mention it."""
    t = str(cond.get("condition", "")).split(":", 1)[-1]
    if t == "inverted":
        inner = _silk(as_dict(cond.get("term")))
        return None if inner is None else not inner
    if t in ("any_of", "alternative"):
        found = [_silk(as_dict(x)) for x in as_list(cond.get("terms"))]
        return True if True in found else None
    if t == "match_tool":
        pred = as_dict(cond.get("predicate"))
        text = str(pred)
        if "silk_touch" in text:
            return True
        if "shears" in text:
            return True  # shears-only drops behave like silk touch for a pickaxe turtle
    return None


def _apply_conditions(ctx: _Ctx, conds: list[Any]) -> _Ctx | None:
    for c in conds:
        cd = as_dict(c)
        t = str(cd.get("condition", "")).split(":", 1)[-1]
        if t == "survives_explosion":
            ctx = replace(ctx, survives_explosion=True)
        elif t in ("random_chance", "random_chance_with_enchanted_bonus", "random_chance_with_looting"):
            chance = cd.get("chance")
            if isinstance(chance, (int, float)):
                ctx = replace(ctx, chance=ctx.chance * float(chance))
            else:
                ctx = replace(
                    ctx, chance=ctx.chance * float(as_dict(cd.get("unenchanted_chance")).get("value", 0.5) or 0.5)
                )
        elif t == "table_bonus":
            chances = as_list(cd.get("chances"))
            if chances and isinstance(chances[0], (int, float)):
                ctx = replace(ctx, chance=ctx.chance * float(chances[0]))
        else:
            s = _silk(cd)
            if s is not None:
                if ctx.silk is not None and ctx.silk != s:
                    return None  # contradictory
                ctx = replace(ctx, silk=s)
    return ctx


def _count(fn: dict[str, Any]) -> tuple[float, float] | None:
    c: Any = fn.get("count")
    if isinstance(c, (int, float)):
        return float(c), float(c)
    cd = as_dict(c)
    t = str(cd.get("type", "")).split(":", 1)[-1]
    if t == "uniform":
        lo, hi = cd.get("min"), cd.get("max")
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            return float(lo), float(hi)
    if t == "binomial":
        n, p = cd.get("n"), cd.get("p")
        if isinstance(n, (int, float)) and isinstance(p, (int, float)):
            return 0.0, float(n)
    if t == "constant" and isinstance(cd.get("value"), (int, float)):
        v = float(cd["value"])
        return v, v
    return None


def _entries(block: str, entries: list[Any], ctx: _Ctx, out: list[LootDrop], tags: dict[str, list[str]]) -> None:
    for raw in entries:
        e = as_dict(raw)
        t = str(e.get("type", "")).split(":", 1)[-1]
        ectx = _apply_conditions(ctx, as_list(e.get("conditions")))
        if ectx is None:
            continue
        if t in ("alternatives", "group", "sequence"):
            children = as_list(e.get("children"))
            if t == "alternatives":
                # the first child whose conditions hold wins: later ones only apply when earlier ones failed
                seen_silk: bool | None = None
                for child in children:
                    cctx = _apply_conditions(ectx, as_list(as_dict(child).get("conditions")))
                    if cctx is None:
                        continue
                    if seen_silk is True and cctx.silk is None:
                        cctx = replace(cctx, silk=False)
                    _entries(block, [{**as_dict(child), "conditions": []}], cctx, out, tags)
                    if cctx.silk is True:
                        seen_silk = True
                    elif cctx.silk is None:
                        break
            else:
                _entries(block, children, ectx, out, tags)
            continue
        names: list[str] = []
        if t == "item" and isinstance(e.get("name"), str):
            names = [rl(str(e["name"]))]
        elif t == "tag" and isinstance(e.get("name"), str):
            names = tags.get(rl(str(e["name"])), [])
        if not names:
            continue
        lo = hi = 1.0
        fortune = False
        for f in as_list(e.get("functions")):
            fd = as_dict(f)
            ft = str(fd.get("function", "")).split(":", 1)[-1]
            fctx = _apply_conditions(ectx, as_list(fd.get("conditions")))
            if fctx is None:
                continue
            if ft == "set_count":
                c = _count(fd)
                if c is not None:
                    lo, hi = c
            elif ft in {"apply_bonus", "enchanted_count_increase"}:
                if "fortune" in str(fd.get("enchantment", "")):
                    fortune = True
            elif ft == "explosion_decay":
                pass
        for n in names:
            out.append(
                LootDrop(
                    block=block,
                    item=n,
                    min=lo,
                    max=hi,
                    chance=round(ectx.chance, 6),
                    silk_touch=ectx.silk,
                    fortune=fortune,
                    survives_explosion=ectx.survives_explosion,
                )
            )


def parse_block_loot(block: str, doc: dict[str, Any], item_tags: dict[str, list[str]] | None = None) -> list[LootDrop]:
    out: list[LootDrop] = []
    for pool in as_list(doc.get("pools")):
        pd = as_dict(pool)
        ctx = _apply_conditions(_Ctx(), as_list(pd.get("conditions")))
        if ctx is not None:
            _entries(block, as_list(pd.get("entries")), ctx, out, item_tags or {})
    return out


def read_loot(vfs: VirtualFS, issues: list[str], item_tags: dict[str, list[str]] | None = None) -> list[LootDrop]:
    drops: dict[str, list[LootDrop]] = {}
    for folder in ("loot_tables/blocks", "loot_table/blocks"):
        for ns, path, file in vfs.glob_data(folder):
            try:
                doc = as_dict(load_json(vfs.read(file), file))
            except ReadIssue as e:
                issues.append(str(e))
                continue
            block = f"{ns}:{path}"
            drops[block] = parse_block_loot(block, doc, item_tags)
    return [d for lst in drops.values() for d in lst]
