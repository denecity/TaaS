"""Machine and process types from plugins (IMPLEMENTATION_PLAN 6.1). Registry values are read loosely from
`PluginRegistries` (the plugin layer can't know these models), so wrong shapes are dropped with a log line."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from taas.content import Recipe
from taas.processes.models import MachineType, ProcessType

log = logging.getLogger("taas.processes")


class ProcessRegistry:
    def __init__(
        self,
        machine_types: Callable[[], Iterable[Any]] = list,
        process_types: Callable[[], Iterable[Any]] = list,
    ) -> None:
        self._machine_types = machine_types
        self._process_types = process_types

    def _typed(self, values: Iterable[Any], cls: type[MachineType] | type[ProcessType]) -> list[Any]:
        out: list[Any] = []
        for v in values:
            if isinstance(v, cls):
                out.append(v)
            elif isinstance(v, dict):
                try:
                    out.append(cls.model_validate(v))
                except ValueError as e:
                    log.warning("ignoring a malformed %s registration: %s", cls.__name__, e)
            else:
                log.warning("ignoring a %s registration of type %s", cls.__name__, type(v).__name__)
        return out

    def machine_types(self) -> dict[str, MachineType]:
        return {m.id: m for m in self._typed(self._machine_types(), MachineType)}

    def process_types(self) -> dict[str, ProcessType]:
        return {p.id: p for p in self._typed(self._process_types(), ProcessType)}

    def machine_type(self, type_id: str) -> MachineType | None:
        return self.machine_types().get(type_id)

    def process_type(self, type_id: str) -> ProcessType | None:
        return self.process_types().get(type_id)

    def process_for(self, recipe: Recipe) -> ProcessType | None:
        """The process type that runs a recipe: its `process_type`, then its recipe `type`."""
        types = self.process_types()
        return types.get(recipe.process_type) or types.get(recipe.type)
