"""Blockstates: block → state properties and values, and the model each state uses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from taas.content.models import rl
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import VirtualFS


@dataclass
class ModelRef:
    model: str
    x: int = 0
    y: int = 0
    uvlock: bool = False


@dataclass
class BlockStates:
    block: str
    properties: dict[str, list[str]] = field(default_factory=dict)
    variants: dict[str, list[ModelRef]] = field(default_factory=dict)
    """`"facing=north,half=top"` (sorted props; `""` for the single variant) → weighted model choices."""
    multipart: list[tuple[dict[str, Any], list[ModelRef]]] = field(default_factory=list)

    def model_for(self, state: dict[str, str]) -> list[ModelRef]:
        """The models drawn for a state (first variant choice; every matching multipart part)."""
        if self.variants:
            for key, refs in self.variants.items():
                if all(state.get(k) == v for k, v in parse_variant(key).items()):
                    return refs[:1]
            return []
        out: list[ModelRef] = []
        for when, refs in self.multipart:
            if not when or _when(when, state):
                out.extend(refs[:1])
        return out


def parse_variant(key: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in key.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _when(when: dict[str, Any], state: dict[str, str]) -> bool:
    if "OR" in when:
        return any(_when(as_dict(w), state) for w in as_list(when["OR"]))
    if "AND" in when:
        return all(_when(as_dict(w), state) for w in as_list(when["AND"]))
    return all(state.get(k) in str(v).split("|") for k, v in when.items())


def _refs(v: Any) -> list[ModelRef]:
    out: list[ModelRef] = []
    for r in as_list(v):
        d = as_dict(r)
        if isinstance(d.get("model"), str):
            out.append(
                ModelRef(rl(str(d["model"])), int(d.get("x", 0) or 0), int(d.get("y", 0) or 0), bool(d.get("uvlock")))
            )
    return out


def parse_blockstates(block: str, doc: dict[str, Any]) -> BlockStates:
    bs = BlockStates(block)
    props: dict[str, set[str]] = {}
    for key, v in as_dict(doc.get("variants")).items():
        parsed = parse_variant(key)
        for k, val in parsed.items():
            props.setdefault(k, set()).add(val)
        bs.variants[",".join(f"{k}={parsed[k]}" for k in sorted(parsed))] = _refs(v)
    for part in as_list(doc.get("multipart")):
        pd = as_dict(part)
        when = as_dict(pd.get("when"))
        for cond in [when] + [as_dict(w) for w in as_list(when.get("OR")) + as_list(when.get("AND"))]:
            for k, v in cond.items():
                if k not in ("OR", "AND"):
                    props.setdefault(k, set()).update(str(v).split("|"))
        bs.multipart.append((when, _refs(pd.get("apply"))))
    bs.properties = {k: sorted(v, key=_natural) for k, v in sorted(props.items())}
    return bs


def _natural(s: str) -> tuple[int, int | str]:
    return (0, int(s)) if s.isdigit() else (1, s)


def read_blockstates(vfs: VirtualFS, issues: list[str]) -> dict[str, BlockStates]:
    out: dict[str, BlockStates] = {}
    for path in vfs.files("assets/", ".json"):
        parts = path.split("/", 2)
        if len(parts) != 3 or not parts[2].startswith("blockstates/"):
            continue
        block = f"{parts[1]}:{parts[2][len('blockstates/') : -5]}"
        try:
            out[block] = parse_blockstates(block, as_dict(load_json(vfs.read(path), path)))
        except ReadIssue as e:
            issues.append(str(e))
    return out
