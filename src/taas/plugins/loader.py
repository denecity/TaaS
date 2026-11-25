"""Plugin discovery, activation and ordering (IMPLEMENTATION_PLAN 4.2)."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from types import ModuleType
from typing import Any

from pydantic import Field

from taas.core import PluginError, TaasModel
from taas.plugins.api import PluginContext, PluginRegistries
from taas.plugins.manifest import SUPPORTED_API, PluginManifest, read_manifest

log = logging.getLogger("taas.plugins")


class PluginStatus(TaasModel):
    """What the UI shows per plugin: whether it is active and why not."""

    id: str
    name: str
    version: str
    builtin: bool
    active: bool
    reason: str | None = None
    requires_mods: list[str] = Field(default_factory=list)
    registrations: dict[str, int] = Field(default_factory=dict)
    path: str | None = None


def _topo_order(manifests: list[PluginManifest]) -> tuple[list[PluginManifest], list[PluginManifest]]:
    """Orders by `after`, then id. Returns (ordered, members of cycles)."""
    by_id = {m.id: m for m in manifests}
    deps = {m.id: {a for a in m.after if a in by_id and a != m.id} for m in manifests}
    ordered: list[PluginManifest] = []
    placed: set[str] = set()
    remaining = set(by_id)
    while remaining:
        ready = sorted(i for i in remaining if deps[i] <= placed)
        if not ready:
            return ordered, [by_id[i] for i in sorted(remaining)]
        for i in ready:
            ordered.append(by_id[i])
            placed.add(i)
            remaining.discard(i)
    return ordered, []


class PluginLoader:
    """Discovers built-in and external plugins and (re-)activates them for a mod set."""

    def __init__(
        self,
        *,
        builtin_package: str | None,
        paths: Iterable[Path] = (),
        disabled: Iterable[str] = (),
        services: Any = None,
    ) -> None:
        self._builtin_package = builtin_package
        self._paths = [Path(p) for p in paths]
        self._disabled = set(disabled)
        self.services = services
        self.registries = PluginRegistries()
        self.statuses: list[PluginStatus] = []
        self._manifests: list[PluginManifest] | None = None
        self._modules: dict[str, ModuleType] = {}
        self.discovery_errors: list[str] = []

    # -- discovery
    def discover(self) -> list[PluginManifest]:
        if self._manifests is not None:
            return self._manifests
        found: dict[str, PluginManifest] = {}
        if self._builtin_package:
            pkg_files = resources.files(self._builtin_package)
            for entry in sorted(pkg_files.iterdir(), key=lambda e: e.name):
                if entry.is_dir() and entry.joinpath("plugin.toml").is_file():
                    path = Path(str(entry))
                    m = read_manifest(path, builtin=True, module=f"{self._builtin_package}.{entry.name}")
                    found[m.id] = m
        for base in self._paths:
            if not base.is_dir():
                continue
            for d in sorted(base.iterdir()):
                if not (d / "plugin.toml").is_file():
                    continue
                try:
                    m = read_manifest(d)
                except PluginError as e:
                    self.discovery_errors.append(e.message)
                    log.error("%s", e.message)
                    continue
                if m.id in found:
                    self.discovery_errors.append(f"duplicate plugin id {m.id!r} at {d} (ignored)")
                    log.error("duplicate plugin id %r at %s (ignored)", m.id, d)
                    continue
                found[m.id] = m
        self._manifests = sorted(found.values(), key=lambda m: m.id)
        return self._manifests

    def _import(self, m: PluginManifest) -> ModuleType:
        if m.id in self._modules:
            return self._modules[m.id]
        if m.module:
            module = importlib.import_module(m.module)
        else:
            assert m.path is not None
            name = f"taas_plugin_{m.id.replace('-', '_').replace('.', '_')}"
            init = m.path / "__init__.py"
            spec = importlib.util.spec_from_file_location(name, init, submodule_search_locations=[str(m.path)])
            if spec is None or spec.loader is None:
                raise PluginError(f"cannot import plugin {m.id!r} from {m.path}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        self._modules[m.id] = module
        return module

    # -- activation
    def activate(self, mods: set[str] | None) -> PluginRegistries:
        """Recomputes the active set for `mods` (None = no content snapshot) and rebuilds every registry.

        Without an active content snapshot the installed mods are unknown, so every plugin is activated.
        """
        manifests = self.discover()
        registries = PluginRegistries()
        statuses: dict[str, PluginStatus] = {}
        candidates: list[PluginManifest] = []
        for m in manifests:
            st = PluginStatus(
                id=m.id,
                name=m.name,
                version=m.version,
                builtin=m.builtin,
                active=False,
                requires_mods=m.requires_mods,
                path=str(m.path) if m.path else None,
            )
            statuses[m.id] = st
            if m.id in self._disabled:
                st.reason = "disabled in config"
            elif m.api not in SUPPORTED_API:
                st.reason = f"targets plugin API {m.api}, supported: {sorted(SUPPORTED_API)}"
            elif mods is not None and (missing := [r for r in m.requires_mods if r not in mods]):
                st.reason = f"mods not in the active content snapshot: {', '.join(missing)}"
            else:
                candidates.append(m)

        ordered, cyclic = _topo_order(candidates)
        for m in cyclic:
            statuses[m.id].reason = "load-order cycle in `after`"
        for m in ordered:
            st = statuses[m.id]
            try:
                module = self._import(m)
                register = getattr(module, "register", None)
                if not callable(register):
                    raise PluginError(f"plugin {m.id!r} has no register(ctx) function")
                ctx = PluginContext(m.id, self.services, after=frozenset(m.after))
                register(ctx)
                ctx._apply(registries)
            except Exception as e:
                msg = e.message if isinstance(e, PluginError) else f"{type(e).__name__}: {e}"
                st.reason = f"register failed: {msg}"
                log.exception("plugin %s failed to register", m.id)
                continue
            st.active = True
            if mods is None and m.requires_mods:
                st.reason = "no content snapshot: activated without checking required mods"
        for st in statuses.values():
            st.registrations = registries.counts_for(st.id)
        self.registries = registries
        self.statuses = [statuses[m.id] for m in manifests]
        log.info("plugins active: %s", ", ".join(s.id for s in self.statuses if s.active) or "none")
        return registries

    def is_active(self, plugin_id: str) -> bool:
        return any(s.id == plugin_id and s.active for s in self.statuses)
