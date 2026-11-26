"""Mod metadata: `neoforge.mods.toml`, `mods.toml`, `fabric.mod.json`, `quilt.mod.json`."""

from __future__ import annotations

import tomllib
from typing import Any

from taas.content.models import ModInfo
from taas.content.readers.common import ReadIssue, as_dict, as_list, load_json
from taas.content.vfs import FileTree

TOML_FILES = (("META-INF/neoforge.mods.toml", "neoforge"), ("META-INF/mods.toml", "forge"))


def read_mods(tree: FileTree, jar: str) -> list[ModInfo]:
    """Every mod a jar declares (a jar can hold several). Raises `ReadIssue` for unparseable metadata."""
    names = set(tree.names())
    for path, loader in TOML_FILES:
        if path in names:
            return _from_toml(tree.read(path), path, loader, jar)
    if "fabric.mod.json" in names:
        d = as_dict(load_json(tree.read("fabric.mod.json"), "fabric.mod.json"))
        return [_fabric(d, "fabric", jar)] if d.get("id") else []
    if "quilt.mod.json" in names:
        d = as_dict(as_dict(load_json(tree.read("quilt.mod.json"), "quilt.mod.json")).get("quilt_loader"))
        meta = as_dict(d.get("metadata"))
        return [_fabric({**meta, "id": d.get("id"), "version": d.get("version")}, "quilt", jar)] if d.get("id") else []
    return []


def _from_toml(data: bytes, path: str, loader: str, jar: str) -> list[ModInfo]:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ReadIssue(f"{jar}/{path}: {e}") from None
    out: list[ModInfo] = []
    for raw in as_list(doc.get("mods")):
        m = as_dict(raw)
        mod_id = str(m.get("modId") or "")
        if not mod_id:
            continue
        version = str(m.get("version") or "")
        if version.startswith("${"):
            version = _version_from_name(jar)
        authors: Any = m.get("authors") or doc.get("authors") or ""
        out.append(
            ModInfo(
                id=mod_id,
                name=str(m.get("displayName") or mod_id),
                version=version,
                authors=", ".join(map(str, as_list(authors))),
                description=str(m.get("description") or "").strip(),
                icon_path=str(m.get("logoFile")) if m.get("logoFile") else None,
                loader=loader,
                jar=jar,
            )
        )
    return out


def _version_from_name(jar: str) -> str:
    stem = jar.rsplit(".", 1)[0]
    parts = [p for p in stem.replace("_", "-").split("-") if p[:1].isdigit()]
    return parts[-1] if parts else ""


def _fabric(d: dict[str, Any], loader: str, jar: str) -> ModInfo:
    authors = [a if isinstance(a, str) else as_dict(a).get("name", "") for a in as_list(d.get("authors"))]
    icon = d.get("icon")
    return ModInfo(
        id=str(d["id"]),
        name=str(d.get("name") or d["id"]),
        version=str(d.get("version") or ""),
        authors=", ".join(str(a) for a in authors if a),
        description=str(d.get("description") or ""),
        icon_path=icon if isinstance(icon, str) else None,
        loader=loader,
        jar=jar,
    )
