"""Plugin manifests (`plugin.toml`, IMPLEMENTATION_PLAN 4.1)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from pydantic import Field, field_validator

from taas.core import PluginError, TaasModel

SUPPORTED_API = frozenset({1})

_ID_RE = re.compile(r"^[a-z0-9_][a-z0-9_.-]*$")


class PluginManifest(TaasModel):
    """Parsed `plugin.toml`. `path` is the plugin directory, `module` the importable module name."""

    id: str
    name: str
    version: str = "0.0.0"
    api: int
    requires_mods: list[str] = Field(default_factory=list)
    after: list[str] = Field(default_factory=list)
    description: str = ""
    builtin: bool = False
    path: Path | None = None
    module: str | None = None

    @field_validator("id")
    @classmethod
    def _valid_id(cls, v: str) -> str:
        if not _ID_RE.match(v):
            raise ValueError(f"invalid plugin id {v!r}")
        return v


def read_manifest(plugin_dir: Path, *, builtin: bool = False, module: str | None = None) -> PluginManifest:
    file = plugin_dir / "plugin.toml"
    if not file.exists():
        raise PluginError(f"{plugin_dir} has no plugin.toml", details={"path": str(plugin_dir)})
    try:
        with file.open("rb") as f:
            data = tomllib.load(f)
        manifest = PluginManifest.model_validate({**data, "builtin": builtin, "path": plugin_dir, "module": module})
    except (tomllib.TOMLDecodeError, ValueError) as e:
        raise PluginError(f"invalid manifest {file}: {e}", details={"path": str(file)}) from e
    return manifest
