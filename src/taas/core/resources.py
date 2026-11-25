"""Game resource identifiers (`ns:path`, IMPLEMENTATION_PLAN 3.3)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import GetCoreSchemaHandler
from pydantic_core import core_schema

_RL_RE = re.compile(r"^[a-z0-9_.-]+:[a-z0-9_./-]+$")


class ResourceLocation(str):
    """A validated, lowercase `namespace:path` string. A missing namespace defaults to `minecraft`."""

    __slots__ = ()

    def __new__(cls, value: str) -> ResourceLocation:
        v = value.strip()
        if v.startswith("#"):
            raise ValueError(f"{value!r} is a tag, not a resource location")
        if ":" not in v:
            v = "minecraft:" + v
        v = v.lower()
        if not _RL_RE.match(v):
            raise ValueError(f"invalid resource location {value!r}")
        return super().__new__(cls, v)

    @property
    def namespace(self) -> str:
        return self.split(":", 1)[0]

    @property
    def path(self) -> str:
        return self.split(":", 1)[1]

    @classmethod
    def parse(cls, value: str) -> ResourceLocation | None:
        """Like the constructor, but returns None instead of raising."""
        try:
            return cls(value)
        except ValueError:
            return None

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(), serialization=core_schema.to_string_ser_schema()
        )


RL = ResourceLocation


def tag_name(value: str) -> ResourceLocation:
    """`#c:ores` or `c:ores` -> ResourceLocation('c:ores')."""
    return ResourceLocation(value[1:] if value.startswith("#") else value)
