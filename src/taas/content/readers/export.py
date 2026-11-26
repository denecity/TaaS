"""The runtime export (`taas-export` v1, IMPLEMENTATION_PLAN 5.4): what the running game actually loaded.

Each list file may be JSON lines (`items.jsonl`) or a JSON array (`items.json`, also `{"values": [...]}`), because
the KubeJS exporter can only write whole JSON documents.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from taas.content.readers.common import as_dict, as_list

FORMAT = "taas-export"
VERSION = 1


@dataclass
class RuntimeExport:
    path: Path
    manifest: dict[str, Any]
    items: list[dict[str, Any]] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    tags: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    recipes: list[dict[str, Any]] = field(default_factory=list)
    progression: list[dict[str, Any]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def mods(self) -> dict[str, str]:
        return {
            str(as_dict(m).get("id")): str(as_dict(m).get("version", "")) for m in as_list(self.manifest.get("mods"))
        }

    def fingerprint(self) -> str:
        return json.dumps(self.manifest, sort_keys=True)


def _records(root: Path, name: str, issues: list[str]) -> list[dict[str, Any]]:
    jl = root / f"{name}.jsonl"
    js = root / f"{name}.json"
    out: list[dict[str, Any]] = []
    if jl.is_file():
        for i, line in enumerate(jl.read_text(encoding="utf-8-sig").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                out.append(as_dict(json.loads(line)))
            except json.JSONDecodeError as e:
                issues.append(f"{jl.name}:{i}: {e.msg}")
    elif js.is_file():
        try:
            doc: Any = json.loads(js.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as e:
            issues.append(f"{js.name}: {e.msg}")
            return []
        if isinstance(doc, dict):
            doc = as_dict(doc).get("values", [])
        out = [as_dict(x) for x in as_list(doc)]
    return out


def read_export(root: Path | None) -> RuntimeExport | None:
    """The export in `root`, or None if there is none (or it isn't a `taas-export` v1)."""
    if root is None or not (root / "manifest.json").is_file():
        return None
    try:
        manifest = as_dict(json.loads((root / "manifest.json").read_text(encoding="utf-8-sig")))
    except json.JSONDecodeError:
        return None
    if manifest.get("format") != FORMAT or int(manifest.get("version", 0) or 0) != VERSION:
        return None
    ex = RuntimeExport(root, manifest)
    ex.items = _records(root, "items", ex.issues)
    ex.blocks = _records(root, "blocks", ex.issues)
    ex.recipes = _records(root, "recipes", ex.issues)
    ex.progression = _records(root, "progression", ex.issues)
    tags_file = root / "tags.json"
    if tags_file.is_file():
        try:
            raw = as_dict(json.loads(tags_file.read_text(encoding="utf-8-sig")))
            ex.tags = {
                str(reg): {str(t): [str(i) for i in as_list(ids)] for t, ids in as_dict(tags).items()}
                for reg, tags in raw.items()
            }
        except json.JSONDecodeError as e:
            ex.issues.append(f"tags.json: {e.msg}")
    return ex
