"""JSON codec, chunk splitting and reassembly (firmware/SPEC.md sections 6 and 7), and Lua literal encoding."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from taas.core import TaasError
from taas.protocol.models import TURTLE_MESSAGE, Chunk, Events, Heartbeat, Hello, Result

CHUNK_OVERHEAD = 256
CHUNK_ASSEMBLY_TIMEOUT_MS = 30_000
MAX_ASSEMBLED_BYTES = 4 * 1024 * 1024


class ProtocolError(TaasError):
    """A message that doesn't follow the protocol."""

    default_code = "protocol_error"
    http_status = 502


def encode(msg: BaseModel | dict[str, Any]) -> str:
    """Encodes a server message as compact ASCII JSON (None fields omitted)."""
    data = msg.model_dump(mode="json", exclude_none=True) if isinstance(msg, BaseModel) else msg
    return json.dumps(data, separators=(",", ":"), ensure_ascii=True)


def split(text: str, max_message: int, chunk_id: str) -> list[str]:
    """Splits an encoded message into `chunk` messages of at most `max_message` bytes (SPEC 7).

    `text` must be ASCII (as `encode` produces). Returns `[text]` when it fits.
    """
    if len(text) <= max_message:
        return [text]
    size = (max_message - CHUNK_OVERHEAD) // 2
    if size < 1:
        raise ValueError(f"max_message {max_message} is too small to chunk")
    total = math.ceil(len(text) / size)
    return [
        encode(Chunk(chunk_of=chunk_id, seq=i + 1, total=total, data=text[i * size : (i + 1) * size]))
        for i in range(total)
    ]


def decode(text: str | bytes) -> Hello | Result | Events | Heartbeat | Chunk:
    """Decodes one turtle message. Raises `ProtocolError` for anything that isn't a valid message."""
    try:
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError) as e:
        raise ProtocolError(f"not JSON: {e}") from None
    if not isinstance(data, dict):
        raise ProtocolError("message is not a JSON object")
    _fix_empty_lists(data)
    try:
        return TURTLE_MESSAGE.validate_python(data)
    except ValidationError as e:
        raise ProtocolError(f"invalid {data.get('type')!r} message", details={"errors": e.errors()}) from None


def _fix_empty_lists(data: dict[str, Any]) -> None:
    """The firmware encodes every list it builds with an array marker, but values *inside* command results are
    plain Lua tables, and an empty one is `{}`. Lists the protocol defines are never objects, so `{}` there is an
    empty list."""
    for key in ("values", "running", "queued", "events", "steps", "args"):
        if data.get(key) == {}:
            data[key] = []
    for nested in ("events", "steps"):
        items = data.get(nested)
        if isinstance(items, list):
            for item in items:  # pyright: ignore[reportUnknownVariableType]
                if isinstance(item, dict):
                    _fix_empty_lists(item)  # pyright: ignore[reportUnknownArgumentType]


@dataclass
class _Assembly:
    total: int
    started: int
    parts: dict[int, str] = field(default_factory=dict)
    size: int = 0


class Reassembler:
    """Collects `chunk` messages until every part of one message has arrived (SPEC 7)."""

    def __init__(self, *, max_bytes: int = MAX_ASSEMBLED_BYTES, timeout_ms: int = CHUNK_ASSEMBLY_TIMEOUT_MS) -> None:
        self.max_bytes = max_bytes
        self.timeout_ms = timeout_ms
        self._open: dict[str, _Assembly] = {}

    def feed(self, chunk: Chunk, now_ms: int) -> str | None:
        """Adds one part. Returns the full text when the message is complete."""
        if chunk.total < 1 or not 1 <= chunk.seq <= chunk.total:
            raise ProtocolError(f"chunk {chunk.seq}/{chunk.total} of {chunk.chunk_of!r} is out of range")
        a = self._open.get(chunk.chunk_of)
        if a is None:
            a = self._open[chunk.chunk_of] = _Assembly(total=chunk.total, started=now_ms)
        if a.total != chunk.total:
            del self._open[chunk.chunk_of]
            raise ProtocolError(f"chunk total changed for {chunk.chunk_of!r}")
        if chunk.seq not in a.parts:
            a.parts[chunk.seq] = chunk.data
            a.size += len(chunk.data)
        if a.size > self.max_bytes:
            del self._open[chunk.chunk_of]
            raise ProtocolError(f"chunked message {chunk.chunk_of!r} exceeds {self.max_bytes} bytes")
        if len(a.parts) == a.total:
            del self._open[chunk.chunk_of]
            return "".join(a.parts[i] for i in range(1, a.total + 1))
        return None

    def expire(self, now_ms: int) -> list[str]:
        """Drops assemblies older than the timeout. Returns their ids."""
        dead = [cid for cid, a in self._open.items() if now_ms - a.started > self.timeout_ms]
        for cid in dead:
            del self._open[cid]
        return dead

    def __len__(self) -> int:
        return len(self._open)


_LUA_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LUA_KEYWORDS = frozenset(
    [
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "goto",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    ]
)


def lua_literal(value: Any) -> str:
    """Encodes a Python value as a Lua expression (for building `exec` sources)."""
    if value is None:
        return "nil"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "(0/0)"
        if math.isinf(value):
            return "math.huge" if value > 0 else "-math.huge"
        return repr(value)
    if isinstance(value, str):
        return lua_string(value)
    if isinstance(value, (list, tuple)):
        return "{" + ",".join(lua_literal(v) for v in value) + "}"  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, dict):
        parts: list[str] = []
        for k, v in value.items():  # pyright: ignore[reportUnknownVariableType]
            if isinstance(k, str) and _LUA_IDENT.match(k) and k not in _LUA_KEYWORDS:
                parts.append(f"{k}={lua_literal(v)}")
            else:
                parts.append(f"[{lua_literal(k)}]={lua_literal(v)}")
        return "{" + ",".join(parts) + "}"
    raise TypeError(f"cannot encode {type(value).__name__} as Lua")


def lua_string(s: str) -> str:
    """A double-quoted Lua string literal. Non-ASCII characters become their UTF-8 bytes as decimal escapes."""
    out: list[str] = ['"']
    for byte in s.encode("utf-8"):
        c = chr(byte)
        if c == '"':
            out.append('\\"')
        elif c == "\\":
            out.append("\\\\")
        elif c == "\n":
            out.append("\\n")
        elif 32 <= byte < 127:
            out.append(c)
        else:
            out.append(f"\\{byte:03d}")
    out.append('"')
    return "".join(out)
