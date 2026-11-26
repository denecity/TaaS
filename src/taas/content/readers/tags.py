"""Tags for blocks, items, fluids and entity types: merged in precedence order, honouring `replace`, resolving
nested `#tag` references, detecting cycles."""

from __future__ import annotations

from typing import Any

from taas.content.models import rl
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import VirtualFS

REGISTRIES = {
    "block": "block",
    "blocks": "block",
    "item": "item",
    "items": "item",
    "fluid": "fluid",
    "fluids": "fluid",
    "entity_type": "entity_type",
    "entity_types": "entity_type",
}

RawTags = dict[str, dict[str, list[tuple[str, bool]]]]
"""registry → tag → entries (`#tag` or id, required)."""
Tags = dict[str, dict[str, list[str]]]
"""registry → tag → member ids (resolved)."""


def read_raw_tags(vfs: VirtualFS, issues: list[str]) -> RawTags:
    """Every layer's version of every tag file, merged lowest precedence first."""
    raw: RawTags = {}
    for path in vfs.files("data/", ".json"):
        parts = path.split("/")
        if len(parts) < 5 or parts[2] != "tags" or parts[3] not in REGISTRIES:
            continue
        registry = REGISTRIES[parts[3]]
        tag = f"{parts[1]}:{'/'.join(parts[4:])[:-5]}"
        entries = list(raw.get(registry, {}).get(tag, []))
        for _layer, data in vfs.versions(path):
            try:
                d = as_dict(load_json(data, path))
            except ReadIssue as e:
                issues.append(str(e))
                continue
            if d.get("replace") is True:
                entries = []
            for v in as_list(d.get("values")):
                if isinstance(v, str):
                    entries.append((v, True))
                elif isinstance(v, dict):
                    vd: dict[str, Any] = v  # pyright: ignore[reportUnknownVariableType]
                    if isinstance(vd.get("id"), str):
                        entries.append((str(vd["id"]), vd.get("required", True) is not False))
        raw.setdefault(registry, {})[tag] = entries
    return raw


def resolve_tags(raw: RawTags, issues: list[str], known: dict[str, set[str]] | None = None) -> Tags:
    """Expands nested references. A cycle or a missing required tag is reported and the reference dropped; optional
    entries for ids that don't exist are dropped."""
    out: Tags = {}
    for registry, tags in raw.items():
        done: dict[str, list[str]] = {}
        known_ids = (known or {}).get(registry)

        def expand(
            tag: str,
            stack: tuple[str, ...],
            *,
            tags: dict[str, list[tuple[str, bool]]] = tags,
            done: dict[str, list[str]] = done,
            known_ids: set[str] | None = known_ids,
            registry: str = registry,
        ) -> list[str]:
            if tag in done:
                return done[tag]
            if tag in stack:
                issues.append(f"tag cycle in {registry}: {' -> '.join((*stack, tag))}")
                return []
            members: list[str] = []
            for ref, required in tags.get(tag, []):
                if ref.startswith("#"):
                    sub = rl(ref)
                    if sub not in tags:
                        if required:
                            issues.append(f"{registry} tag #{tag} refers to missing tag #{sub}")
                        continue
                    members.extend(expand(sub, (*stack, tag)))
                else:
                    loc = rl(ref)
                    if known_ids is not None and loc not in known_ids and not required:
                        continue
                    members.append(loc)
            done[tag] = sorted(set(members))
            return done[tag]

        for t in tags:
            expand(t, ())
        out[registry] = done
    return out


def read_tags(vfs: VirtualFS, issues: list[str], known: dict[str, set[str]] | None = None) -> Tags:
    return resolve_tags(read_raw_tags(vfs, issues), issues, known)
