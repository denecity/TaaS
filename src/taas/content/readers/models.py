"""Block and item models: parent resolution, texture variables, `elements`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from taas.content.models import rl
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import VirtualFS

BUILTIN = {"builtin/generated", "builtin/entity", "minecraft:builtin/generated", "minecraft:builtin/entity"}
MAX_DEPTH = 32


@dataclass
class ResolvedModel:
    id: str
    parents: list[str] = field(default_factory=list)
    """The parent chain, nearest first (e.g. `minecraft:block/cube_all`, `minecraft:block/cube`, ...)."""
    textures: dict[str, str] = field(default_factory=dict)
    """Texture variables resolved to texture ids (`minecraft:block/stone`); unresolvable ones are dropped."""
    elements: list[dict[str, Any]] = field(default_factory=list)
    builtin: str | None = None
    """`generated` (flat item from layers) or `entity` (rendered by code)."""
    missing: bool = False

    def is_a(self, *names: str) -> bool:
        wanted = {rl(n) for n in names}
        return any(p in wanted for p in self.parents) or self.id in wanted


class ModelResolver:
    def __init__(self, vfs: VirtualFS, issues: list[str]) -> None:
        self.vfs = vfs
        self.issues = issues
        self._raw: dict[str, dict[str, Any] | None] = {}
        self._resolved: dict[str, ResolvedModel] = {}

    def raw(self, model_id: str) -> dict[str, Any] | None:
        if model_id not in self._raw:
            ns, _, path = rl(model_id).partition(":")
            file = f"assets/{ns}/models/{path}.json"
            try:
                self._raw[model_id] = as_dict(load_json(self.vfs.read(file), file)) if self.vfs.exists(file) else None
            except ReadIssue as e:
                self.issues.append(str(e))
                self._raw[model_id] = None
        return self._raw[model_id]

    def resolve(self, model_id: str) -> ResolvedModel:
        model_id = rl(model_id)
        if model_id in self._resolved:
            return self._resolved[model_id]
        out = ResolvedModel(model_id)
        chain: list[dict[str, Any]] = []
        cur: str | None = model_id
        seen: set[str] = set()
        while cur is not None and len(chain) < MAX_DEPTH:
            if cur in BUILTIN:
                out.builtin = cur.rsplit("/", 1)[-1]
                break
            if cur in seen:
                self.issues.append(f"model parent cycle at {cur}")
                break
            seen.add(cur)
            raw = self.raw(cur)
            if raw is None:
                if cur == model_id:
                    out.missing = True
                else:
                    self.issues.append(f"model {model_id}: missing parent {cur}")
                break
            chain.append(raw)
            if cur != model_id:
                out.parents.append(cur)
            parent = raw.get("parent")
            cur = None if not isinstance(parent, str) else (parent if parent in BUILTIN else rl(parent))
        variables: dict[str, str] = {}
        for raw in reversed(chain):  # farthest parent first, so children override
            variables.update({str(k): str(v) for k, v in as_dict(raw.get("textures")).items() if isinstance(v, str)})
            if "elements" in raw:
                out.elements = [as_dict(e) for e in as_list(raw.get("elements"))]
        out.textures = {k: t for k in variables if (t := _resolve_var(k, variables)) is not None}
        self._resolved[model_id] = out
        return out


def _resolve_var(name: str, variables: dict[str, str]) -> str | None:
    seen: set[str] = set()
    v: str | None = variables.get(name)
    while v is not None and v.startswith("#"):
        key = v[1:]
        if key in seen:
            return None
        seen.add(key)
        v = variables.get(key)
    return rl(v) if v else None
