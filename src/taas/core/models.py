"""Base model configuration shared by every Pydantic model."""

from __future__ import annotations

from typing import Any, ClassVar, Self

from pydantic import BaseModel, ConfigDict


class TaasModel(BaseModel):
    """Base for internal and API models. Unknown fields are ignored (protocol rule), names are snake_case."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True, use_enum_values=False)


class StrictModel(BaseModel):
    """Base for request bodies: unknown fields are rejected so typos surface as 422."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Versioned(TaasModel):
    """Persisted aggregates carry `schema_version`. Subclasses list upgrade steps in `UPGRADES`.

    `UPGRADES[n]` turns the JSON of version `n` into version `n + 1`. Old versions are upgraded on read and
    never left unreadable (IMPLEMENTATION_PLAN 3.9).
    """

    SCHEMA_VERSION: ClassVar[int] = 1
    UPGRADES: ClassVar[dict[int, Any]] = {}
    schema_version: int = 1

    @classmethod
    def load(cls, data: dict[str, Any]) -> Self:
        version = int(data.get("schema_version", 1))
        while version < cls.SCHEMA_VERSION:
            step = cls.UPGRADES.get(version)
            if step is None:
                raise ValueError(f"{cls.__name__}: no upgrade from schema_version {version}")
            data = step(dict(data))
            version += 1
            data["schema_version"] = version
        return cls.model_validate(data)

    def dump(self) -> dict[str, Any]:
        d = self.model_dump(mode="json")
        d["schema_version"] = self.SCHEMA_VERSION
        return d
