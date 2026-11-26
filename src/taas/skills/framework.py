"""The skill framework: the `@skill` decorator, the registry and task specs (ARCHITECTURE 8.1)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, ValidationError

from taas.core import NotFound, TaasError, TaasModel, ValidationFailed

if TYPE_CHECKING:
    from taas.skills.context import SkillContext


class MaintenanceNeeded(TaasError):
    """A skill stops so the scheduler can refuel or unload the turtle; the task goes back to `ready` and resumes
    from its checkpoint (no attempt is used up)."""

    default_code = "maintenance_needed"


class Requirements(TaasModel):
    capabilities: list[str] = Field(default_factory=list)
    min_fuel: int = 0
    free_slots: int = 0
    items: dict[str, int] = Field(default_factory=dict)


class TaskSpec(TaasModel):
    """A task to create: what expanders produce and `ctx.spawn` takes."""

    title: str
    skill: str
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    """Ids or `key`s of other specs in the same batch."""
    key: str | None = None
    """A name other specs in the same batch can depend on."""
    requirements: Requirements | None = None
    preferred_turtle: int | None = None
    same_turtle_as: str | None = None
    """Id or `key` of a task whose turtle should run this one (e.g. unload after a mining slice)."""
    position_hint: tuple[int, int, int] | None = None
    max_attempts: int | None = None


SkillFn = Callable[["SkillContext", Any], Awaitable[Any]]


@dataclass(frozen=True)
class SkillDef:
    name: str
    fn: SkillFn
    params: type[BaseModel]
    description: str
    requires: frozenset[str] = frozenset()
    sim_supported: bool = True
    min_fuel: int = 0
    free_slots: int = 0
    position_hint: Callable[[Any], tuple[int, int, int] | None] | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def validate(self, params: dict[str, Any]) -> BaseModel:
        try:
            return self.params.model_validate(params)
        except ValidationError as e:
            raise ValidationFailed(
                f"invalid parameters for skill {self.name}: {e.errors(include_url=False)}",
                details={"skill": self.name, "errors": e.errors(include_url=False)},
            ) from None

    def requirements(self) -> Requirements:
        return Requirements(capabilities=sorted(self.requires), min_fuel=self.min_fuel, free_slots=self.free_slots)

    def hint_for(self, params: BaseModel) -> tuple[int, int, int] | None:
        return self.position_hint(params) if self.position_hint is not None else None

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "params_schema": self.params.model_json_schema(),
            "requires": sorted(self.requires),
            "sim_supported": self.sim_supported,
        }


def skill(
    *,
    name: str,
    params: type[BaseModel],
    description: str,
    requires: Iterable[str] = (),
    sim_supported: bool = True,
    min_fuel: int = 0,
    free_slots: int = 0,
    position_hint: Callable[[Any], tuple[int, int, int] | None] | None = None,
) -> Callable[[SkillFn], SkillDef]:
    """Declares a skill. The decorated coroutine gets `(ctx, params)` and returns a JSON-able result."""

    def wrap(fn: SkillFn) -> SkillDef:
        return SkillDef(
            name=name,
            fn=fn,
            params=params,
            description=description,
            requires=frozenset(requires),
            sim_supported=sim_supported,
            min_fuel=min_fuel,
            free_slots=free_slots,
            position_hint=position_hint,
        )

    return wrap


class SkillRegistry:
    """Core skills plus plugin skills (a plugin may not replace a core skill)."""

    def __init__(self, core: Iterable[SkillDef], plugin_skills: Callable[[], Iterable[Any]] = lambda: ()) -> None:
        self._core = {s.name: s for s in core}
        self._plugin_skills = plugin_skills

    def all(self) -> dict[str, SkillDef]:
        out = dict(self._core)
        for s in self._plugin_skills():
            if isinstance(s, SkillDef) and s.name not in self._core:
                out[s.name] = s
        return out

    def get(self, name: str) -> SkillDef:
        s = self.all().get(name)
        if s is None:
            raise NotFound(f"skill {name} not found", details={"skill": name})
        return s

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self.all()

    def describe(self) -> list[dict[str, Any]]:
        return [s.describe() for _, s in sorted(self.all().items())]
