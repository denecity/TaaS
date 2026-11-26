"""Recipe normalisation: adapters per recipe type, shared parsing helpers and the generic fallback
(IMPLEMENTATION_PLAN 5.5).

An adapter is `(recipe_id, json, ctx) -> Recipe | list[Recipe] | None`. Plugins register them per recipe type
(`PluginContext.register_recipe_adapter`). Unknown types go through `generic_recipe`, marked `heuristic`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from taas.content.models import FluidStack, Ingredient, ItemRef, Output, Recipe, RecipeSource, TagRef, rl
from taas.content.readers.common import as_dict, as_list


@dataclass
class AdapterContext:
    source: RecipeSource = "jar"
    tags: dict[str, list[str]] = field(default_factory=dict)
    """Item tags (resolved), for adapters that need to look inside a tag."""


RecipeAdapter = Callable[[str, dict[str, Any], AdapterContext], "Recipe | list[Recipe] | None"]


class RecipeError(ValueError):
    """The recipe JSON doesn't have the shape its adapter expects."""


# -- parsing helpers (for adapters, including plugins')


def parse_ingredient(v: Any, count: int | None = None) -> Ingredient:
    """Every ingredient shape we know: `{"item"}`, `{"tag"}`, a list of those, a string id or `#tag` (1.21.2+),
    NeoForge compound/`neoforge:` typed ingredients, `{"ingredient": ..., "count": n}` wrappers."""
    opts: list[ItemRef | TagRef] = []
    n = count
    for x in as_list(v):
        if isinstance(x, str):
            opts.append(TagRef(tag=rl(x)) if x.startswith("#") else ItemRef(item=rl(x)))
            continue
        d = as_dict(x)
        if not d:
            continue
        if n is None:
            c = d.get("count") or d.get("amount")
            if isinstance(c, int):
                n = c
        t = str(d.get("type", ""))
        if "item" in d and isinstance(d["item"], str):
            opts.append(ItemRef(item=rl(d["item"])))
        elif "tag" in d and isinstance(d["tag"], str):
            opts.append(TagRef(tag=rl(d["tag"])))
        elif "items" in d and isinstance(d["items"], (list, str)):
            opts.extend(parse_ingredient(d["items"]).options)
        elif t.endswith("compound") or "children" in d:
            opts.extend(parse_ingredient(d.get("children") or d.get("ingredients")).options)
        elif "ingredient" in d:
            inner = parse_ingredient(d["ingredient"])
            opts.extend(inner.options)
            if n is None and inner.count != 1:
                n = inner.count
        elif "basePredicate" in d or "base" in d:
            opts.extend(parse_ingredient(d.get("basePredicate") or d.get("base")).options)
        elif isinstance(d.get("id"), str):
            opts.append(ItemRef(item=rl(str(d["id"]))))
    if not opts:
        raise RecipeError(f"unreadable ingredient: {str(v)[:120]}")
    return Ingredient(options=opts, count=n or 1)


def parse_output(v: Any, default_count: int = 1) -> Output:
    if isinstance(v, str):
        return Output(item=rl(v), count=default_count)
    d = as_dict(v)
    item = d.get("id") or d.get("item")
    if isinstance(item, dict):
        inner = parse_output(item)
        return Output(item=inner.item, count=int(d.get("count", inner.count) or 1), chance=float(d.get("chance", 1.0)))
    if not isinstance(item, str):
        raise RecipeError(f"unreadable result: {str(v)[:120]}")
    count = d.get("count", d.get("amount", default_count))
    return Output(
        item=rl(item), count=int(count) if isinstance(count, (int, float)) else 1, chance=float(d.get("chance", 1.0))
    )


def parse_fluid(v: Any) -> FluidStack | None:
    d = as_dict(v)
    fluid = d.get("fluid") or d.get("id") or d.get("fluidTag") or d.get("tag")
    amount = d.get("amount", d.get("amount_mb", 1000))
    if isinstance(fluid, str) and isinstance(amount, (int, float)):
        return FluidStack(fluid=rl(fluid), amount_mb=int(amount))
    return None


def _is_fluid(d: dict[str, Any]) -> bool:
    return "fluid" in d or "fluidTag" in d or (str(d.get("type", "")).endswith("fluid") and "amount" in d)


# -- the generic fallback

INPUT_KEYS = ("ingredients", "ingredient", "inputs", "input", "items")
OUTPUT_KEYS = ("results", "result", "outputs", "output")


def generic_recipe(rid: str, doc: dict[str, Any], ctx: AdapterContext) -> Recipe | None:
    """Looks for well-known keys. Returns None if nothing usable is found."""
    inputs: list[Ingredient] = []
    fluid_in: list[FluidStack] = []
    for key in INPUT_KEYS:
        if key in doc:
            for x in as_list(doc[key]):
                xd = as_dict(x)
                if xd and _is_fluid(xd):
                    f = parse_fluid(xd)
                    if f:
                        fluid_in.append(f)
                    continue
                try:
                    inputs.append(parse_ingredient(x))
                except RecipeError:
                    continue
            break
    outputs: list[Output] = []
    fluid_out: list[FluidStack] = []
    for key in OUTPUT_KEYS:
        if key in doc:
            for x in as_list(doc[key]):
                xd = as_dict(x)
                if xd and _is_fluid(xd):
                    f = parse_fluid(xd)
                    if f:
                        fluid_out.append(f)
                    continue
                try:
                    outputs.append(parse_output(x))
                except RecipeError:
                    continue
            break
    if not outputs and not fluid_out:
        return None
    t = rl(str(doc.get("type", "unknown")))
    duration = doc.get("processingTime") or doc.get("processing_time") or doc.get("time") or doc.get("duration")
    energy = doc.get("energy")
    return Recipe(
        id=rid,
        type=t,
        inputs=inputs,
        fluid_inputs=fluid_in,
        outputs=outputs,
        fluid_outputs=fluid_out,
        duration_ticks=int(duration) if isinstance(duration, (int, float)) else None,
        energy=int(energy) if isinstance(energy, (int, float)) else None,
        process_type=t,
        source=ctx.source,
        confidence="heuristic",
        raw=doc,
    )


@dataclass
class NormalizeResult:
    recipes: list[Recipe] = field(default_factory=list)
    unknown_type: str | None = None
    error: str | None = None


def normalize(
    rid: str, doc: dict[str, Any], adapters: Mapping[str, RecipeAdapter], ctx: AdapterContext
) -> NormalizeResult:
    t = rl(str(doc.get("type", "")))
    adapter = adapters.get(t)
    out = NormalizeResult()
    try:
        if adapter is None:
            out.unknown_type = t
            r = generic_recipe(rid, doc, ctx)
        else:
            r = adapter(rid, doc, ctx)
    except (RecipeError, KeyError, TypeError, ValueError) as e:
        out.error = f"{rid} ({t}): {e}"
        return out
    rs = [] if r is None else r if isinstance(r, list) else [r]
    for x in rs:
        x.source = ctx.source
        x.raw = x.raw or doc
        x.process_type = x.process_type or x.type
    out.recipes = rs
    return out
