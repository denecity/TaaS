"""A tolerant SNBT parser (IMPLEMENTATION_PLAN 5.6).

Accepts FTB Quests' style: newlines instead of commas, typed arrays (`[I; 1, 2]`, `[L; ...]`, `[B; ...]`), numeric
suffixes (`1b`, `2s`, `3L`, `1.5f`, `2.0d`), `true`/`false`, quoted and bare keys and strings, and comments
(`//` and `#` to the end of the line). Numbers come back as int or float, booleans as bool.
"""

from __future__ import annotations

import re
from typing import Any

_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[bBsSlLfFdD]?$")
_BARE = re.compile(r"[A-Za-z0-9_.+\-:/]")


class SNBTError(ValueError):
    def __init__(self, message: str, pos: int, text: str) -> None:
        line = text.count("\n", 0, pos) + 1
        super().__init__(f"{message} at line {line}")
        self.pos = pos
        self.line = line


class _Parser:
    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        self.n = len(text)

    def error(self, msg: str) -> SNBTError:
        return SNBTError(msg, self.i, self.s)

    def skip(self, commas: bool = False) -> None:
        while self.i < self.n:
            c = self.s[self.i]
            if c in " \t\r\n" or (commas and c == ","):
                self.i += 1
            elif (c == "/" and self.s.startswith("//", self.i)) or c == "#":
                nl = self.s.find("\n", self.i)
                self.i = self.n if nl < 0 else nl + 1
            else:
                break

    def peek(self) -> str:
        return self.s[self.i] if self.i < self.n else ""

    def value(self) -> Any:
        self.skip()
        c = self.peek()
        if c == "{":
            return self.compound()
        if c == "[":
            return self.list()
        if c in "\"'":
            return self.quoted()
        return self.scalar(self.bare())

    def compound(self) -> dict[str, Any]:
        self.i += 1
        out: dict[str, Any] = {}
        while True:
            self.skip(commas=True)
            if self.peek() == "}":
                self.i += 1
                return out
            if not self.peek():
                raise self.error("unterminated compound")
            key = self.quoted() if self.peek() in "\"'" else self.bare(key=True)
            if not key:
                raise self.error("expected a key")
            self.skip()
            if self.peek() != ":":
                raise self.error(f"expected ':' after key {key!r}")
            self.i += 1
            out[key] = self.value()

    def list(self) -> list[Any]:
        self.i += 1
        self.skip()
        if self.i + 1 < self.n and self.s[self.i] in "BILbil" and self.s[self.i + 1] == ";":
            self.i += 2
        out: list[Any] = []
        while True:
            self.skip(commas=True)
            if self.peek() == "]":
                self.i += 1
                return out
            if not self.peek():
                raise self.error("unterminated list")
            out.append(self.value())

    def quoted(self) -> str:
        q = self.s[self.i]
        self.i += 1
        buf: list[str] = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == "\\" and self.i + 1 < self.n:
                nxt = self.s[self.i + 1]
                buf.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                self.i += 2
                continue
            if c == q:
                self.i += 1
                return "".join(buf)
            buf.append(c)
            self.i += 1
        raise self.error("unterminated string")

    def bare(self, *, key: bool = False) -> str:
        """An unquoted token. Keys stop at `:` (values like `minecraft:stone` keep it)."""
        start = self.i
        while self.i < self.n and _BARE.match(self.s[self.i]) and not (key and self.s[self.i] == ":"):
            self.i += 1
        if self.i == start:
            raise self.error(f"unexpected {self.peek()!r}")
        return self.s[start : self.i]

    @staticmethod
    def scalar(tok: str) -> Any:
        low = tok.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if _NUM.match(tok):
            suffix = tok[-1].lower() if tok[-1].isalpha() else ""
            body = tok[:-1] if suffix else tok
            if suffix in ("f", "d") or any(ch in body for ch in ".eE"):
                return float(body)
            return int(body)
        return tok


def loads(text: str) -> Any:
    """Parses one SNBT value (usually a compound)."""
    p = _Parser(text.lstrip("﻿"))
    v = p.value()
    p.skip(commas=True)
    if p.i < p.n:
        raise p.error("trailing data")
    return v
