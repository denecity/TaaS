"""Entity identifiers: `<prefix>_<16 hex>` (IMPLEMENTATION_PLAN 3.3)."""

from __future__ import annotations

import re
import secrets

PREFIXES = frozenset(
    {"goal", "graph", "task", "swarm", "bp", "mach", "run", "req", "snap", "ct", "obs", "chat", "plan", "prop"}
)

_ID_RE = re.compile(r"^([a-z]+)_([0-9a-f]{16})$")


def new_id(prefix: str) -> str:
    """Returns a new random id with a registered prefix, e.g. `new_id("task")` -> `task_3f9a0c...`."""
    if prefix not in PREFIXES:
        raise ValueError(f"unknown id prefix {prefix!r}")
    return f"{prefix}_{secrets.token_hex(8)}"


def id_prefix(value: str) -> str | None:
    """The prefix of a well-formed id, or None."""
    m = _ID_RE.match(value)
    return m.group(1) if m and m.group(1) in PREFIXES else None


def is_id(value: str, prefix: str) -> bool:
    return id_prefix(value) == prefix
