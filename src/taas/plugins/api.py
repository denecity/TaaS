"""Plugin API v1: `PluginContext` and the registries it fills (IMPLEMENTATION_PLAN 4.3).

The plugin layer sits below the modules that consume registrations (content, processes, skills, ...), so registry
values are typed loosely here. Each consumer validates the values it reads and raises `PluginError` with the
owning plugin id when one has the wrong shape.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from taas.core import PluginError

T = TypeVar("T")


@dataclass(frozen=True)
class Registration(Generic[T]):
    """One registered value and the plugin it came from."""

    plugin_id: str
    key: str
    value: T


class Registry(Generic[T]):
    """Append-only (during `register`) mapping from key to value, remembering the owning plugin."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: dict[str, Registration[T]] = {}

    def add(self, plugin_id: str, key: str, value: T, *, may_override: Callable[[str], bool] | None = None) -> None:
        existing = self._items.get(key)
        if (existing is not None and existing.plugin_id != plugin_id) and (
            may_override is None or not may_override(existing.plugin_id)
        ):
            raise PluginError(
                f"{self.kind} {key!r} is already registered by plugin {existing.plugin_id!r}",
                details={"kind": self.kind, "key": key, "owner": existing.plugin_id, "plugin": plugin_id},
            )
        self._items[key] = Registration(plugin_id, key, value)

    def get(self, key: str) -> T | None:
        reg = self._items.get(key)
        return None if reg is None else reg.value

    def owner(self, key: str) -> str | None:
        reg = self._items.get(key)
        return None if reg is None else reg.plugin_id

    def __contains__(self, key: object) -> bool:
        return key in self._items

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def keys(self) -> list[str]:
        return list(self._items)

    def values(self) -> list[T]:
        return [r.value for r in self._items.values()]

    def items(self) -> list[tuple[str, T]]:
        return [(k, r.value) for k, r in self._items.items()]

    def registrations(self) -> list[Registration[T]]:
        return list(self._items.values())

    def count_by_plugin(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self._items.values():
            out[r.plugin_id] = out.get(r.plugin_id, 0) + 1
        return out


@dataclass
class PluginRegistries:
    """Every registry a plugin can contribute to. Rebuilt from scratch on each (re-)activation."""

    recipe_adapters: Registry[Any] = field(default_factory=lambda: Registry("recipe adapter"))
    machine_types: Registry[Any] = field(default_factory=lambda: Registry("machine type"))
    process_types: Registry[Any] = field(default_factory=lambda: Registry("process type"))
    skills: Registry[Any] = field(default_factory=lambda: Registry("skill"))
    goal_expanders: Registry[Any] = field(default_factory=lambda: Registry("goal expander"))
    profile_rules: Registry[Any] = field(default_factory=lambda: Registry("profile rules"))
    placement_rules: Registry[Any] = field(default_factory=lambda: Registry("placement rules"))
    peripheral_types: Registry[Any] = field(default_factory=lambda: Registry("peripheral type"))
    capability_probes: Registry[Any] = field(default_factory=lambda: Registry("capability probe"))
    progression_sources: Registry[Any] = field(default_factory=lambda: Registry("progression source"))
    content_readers: Registry[Any] = field(default_factory=lambda: Registry("content reader"))
    icon_hints: Registry[Any] = field(default_factory=lambda: Registry("icon hint"))

    def all(self) -> dict[str, Registry[Any]]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    def counts_for(self, plugin_id: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, reg in self.all().items():
            n = reg.count_by_plugin().get(plugin_id, 0)
            if n:
                out[name] = n
        return out


def _key_of(value: Any, *attrs: str) -> str:
    for a in attrs:
        v = getattr(value, a, None)
        if isinstance(v, str) and v:
            return v
    raise PluginError(f"cannot determine a registration key for {value!r} (needs one of {attrs})")


class PluginContext:
    """Handed to `register(ctx)`. Every call records the plugin id, so the UI can show where things come from.

    Registrations are staged and only applied once `register` returns without error.
    """

    def __init__(self, plugin_id: str, services: Any, after: frozenset[str] = frozenset()) -> None:
        self.plugin_id = plugin_id
        self.services = services
        """Read-only service facades (content, world, registry). Plugins can't reach the database or gateway."""
        self.log = logging.getLogger(f"taas.plugin.{plugin_id}")
        self._after = after
        self._staged: list[tuple[str, str, Any]] = []

    def _stage(self, registry: str, key: str, value: Any) -> None:
        self._staged.append((registry, key, value))

    def register_recipe_adapter(self, recipe_type: str, adapter: Any) -> None:
        """Normalises one recipe type into the common recipe model."""
        self._stage("recipe_adapters", recipe_type, adapter)

    def register_machine_type(self, machine_type: Any) -> None:
        """A `processes.MachineType`."""
        self._stage("machine_types", _key_of(machine_type, "id"), machine_type)

    def register_process_type(self, process_type: Any) -> None:
        """A `processes.ProcessType`: how a recipe type is carried out."""
        self._stage("process_types", _key_of(process_type, "id"), process_type)

    def register_skill(self, skill: Any) -> None:
        """A skill created with the `taas.skills.skill` decorator."""
        self._stage("skills", _key_of(skill, "name"), skill)

    def register_goal_expander(self, kind: str, expander: Any) -> None:
        """A `tasks.GoalExpander` for a goal kind."""
        self._stage("goal_expanders", kind, expander)

    def register_profile_rules(self, rules: Any) -> None:
        """Default classification rules (a list of `world.ProfileRule`). The active profile's rules win over them."""
        self._stage("profile_rules", f"{self.plugin_id}#{len(self._staged)}", rules)

    def register_placement_rules(self, rules: Any) -> None:
        """Block-state placement rules for the blueprint engine (a list of `blueprints.PlacementRule`)."""
        self._stage("placement_rules", f"{self.plugin_id}#{len(self._staged)}", rules)

    def register_peripheral_type(self, type_name: str, wrapper_cls: Any) -> None:
        """A typed wrapper class for a peripheral type (driver layer)."""
        self._stage("peripheral_types", type_name, wrapper_cls)

    def register_capability_probe(self, probe: Any) -> None:
        """A callable deriving turtle capabilities from equipment and peripherals."""
        self._stage("capability_probes", f"{self.plugin_id}:{getattr(probe, '__name__', len(self._staged))}", probe)

    def register_progression_source(self, reader: Any) -> None:
        """A quest-book or progression format reader."""
        self._stage("progression_sources", _key_of(reader, "id", "name", "__name__"), reader)

    def register_content_reader(self, reader: Any) -> None:
        """An extra content reader for mods with data outside the standard folders."""
        self._stage("content_readers", _key_of(reader, "id", "name", "__name__"), reader)

    def register_icon_hint(self, item: str, hint: Any) -> None:
        """Rendering hints for an item whose model can't be rendered generically."""
        self._stage("icon_hints", item, hint)

    def _apply(self, registries: PluginRegistries) -> None:
        for name, key, value in self._staged:
            getattr(registries, name).add(self.plugin_id, key, value, may_override=lambda owner: owner in self._after)
