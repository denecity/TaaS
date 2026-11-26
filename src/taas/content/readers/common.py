"""Helpers shared by the readers."""

from __future__ import annotations

import json
import re
from typing import Any

from taas.content.vfs import VirtualFS

_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_LINE_COMMENT = re.compile(r"^\s*//.*$", re.M)


class ReadIssue(Exception):
    """A file a reader couldn't use (ends up in the import report)."""


def load_json(data: bytes, path: str) -> Any:
    """JSON, tolerating whole-line `//` comments and trailing commas (some mods ship those)."""
    text = data.decode("utf-8-sig", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        try:
            return json.loads(_TRAILING_COMMA.sub(r"\1", _LINE_COMMENT.sub("", text)))
        except json.JSONDecodeError:
            raise ReadIssue(f"{path}: {e.msg} at line {e.lineno}") from None


def read_json(vfs: VirtualFS, path: str) -> Any:
    return load_json(vfs.read(path), path)


def as_dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def as_list(v: Any) -> list[Any]:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]  # pyright: ignore[reportUnknownVariableType]
