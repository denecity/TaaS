"""The raw-Lua whitelist the simulated driver understands (ARCHITECTURE 8.3).

Accepted: statements separated by `;` or newlines, each either a call (`turtle.forward()`) or
`return e1, e2, ...` where every `e` is a call or a literal (nil, true, false, numbers, strings). Call arguments
are literals. Anything else raises `LuaUnsupported`: skills that need more declare `sim_supported=False`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class LuaUnsupported(Exception):
    """The chunk uses Lua the simulator doesn't run."""


_TOKEN = re.compile(
    r"""
    (?P<ws>[ \t\r]+|--[^\n]*)
  | (?P<nl>[\n;])
  | (?P<num>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<str>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<punct>[(),])
    """,
    re.VERBOSE,
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "0": "\0", "a": "\a", "b": "\b"}


@dataclass(frozen=True)
class _Call:
    fn: str
    args: tuple[Any, ...]


Expr = _Call | Any


def _unescape(s: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            if n.isdigit():
                j = i + 1
                while j < len(s) and j < i + 4 and s[j].isdigit():
                    j += 1
                out.append(chr(int(s[i + 1 : j])))
                i = j
                continue
            out.append(_ESCAPES.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _tokens(src: str) -> list[tuple[str, str]]:
    pos = 0
    out: list[tuple[str, str]] = []
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if m is None:
            raise LuaUnsupported(f"unsupported Lua near {src[pos : pos + 20]!r}")
        kind = m.lastgroup
        assert kind is not None
        if kind != "ws":
            out.append((kind, m.group()))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, src: str) -> None:
        self.toks = _tokens(src)
        self.i = 0

    def peek(self) -> tuple[str, str] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> tuple[str, str]:
        t = self.peek()
        if t is None:
            raise LuaUnsupported("unexpected end of chunk")
        self.i += 1
        return t

    def expect(self, value: str) -> None:
        t = self.take()
        if t[1] != value:
            raise LuaUnsupported(f"expected {value!r}, got {t[1]!r}")

    def literal_or_call(self) -> Expr:
        kind, text = self.take()
        if kind == "num":
            v = float(text)
            return int(v) if v.is_integer() and "." not in text and "e" not in text.lower() else v
        if kind == "str":
            return _unescape(text[1:-1])
        if kind == "name":
            if text == "nil":
                return None
            if text in {"true", "false"}:
                return text == "true"
            if self.peek() == ("punct", "("):
                return self.call(text)
            raise LuaUnsupported(f"variables are not supported ({text})")
        raise LuaUnsupported(f"unexpected {text!r}")

    def call(self, fn: str) -> _Call:
        self.expect("(")
        args: list[Any] = []
        if self.peek() != ("punct", ")"):
            while True:
                a = self.literal_or_call()
                if isinstance(a, _Call):
                    raise LuaUnsupported("calls as arguments are not supported")
                args.append(a)
                if self.peek() == ("punct", ","):
                    self.take()
                    continue
                break
        self.expect(")")
        return _Call(fn, tuple(args))

    def chunk(self) -> list[tuple[bool, list[Expr]]]:
        stmts: list[tuple[bool, list[Expr]]] = []
        while self.peek() is not None:
            kind, text = self.take()
            if kind == "nl":
                continue
            if kind != "name":
                raise LuaUnsupported(f"unexpected {text!r}")
            if text == "return":
                exprs: list[Expr] = []
                if self.peek() not in (None, ("nl", ";"), ("nl", "\n")):
                    exprs.append(self.literal_or_call())
                    while self.peek() == ("punct", ","):
                        self.take()
                        exprs.append(self.literal_or_call())
                stmts.append((True, exprs))
                break
            if self.peek() != ("punct", "("):
                raise LuaUnsupported(f"only calls and return are supported ({text})")
            stmts.append((False, [self.call(text)]))
        if self.peek() is not None and any(k != "nl" for k, _ in self.toks[self.i :]):
            raise LuaUnsupported("statements after return")
        return stmts


def run_chunk(src: str, call: Callable[[str, tuple[Any, ...]], list[Any]]) -> list[Any]:
    """Runs a whitelisted chunk with `call(fn, args)` and returns its values."""
    stmts = _Parser(src).chunk()
    for is_return, exprs in stmts:
        if not is_return:
            c = exprs[0]
            assert isinstance(c, _Call)
            call(c.fn, c.args)
            continue
        values: list[Any] = []
        for n, e in enumerate(exprs):
            if isinstance(e, _Call):
                got = call(e.fn, e.args)
                values.extend(got if n == len(exprs) - 1 else got[:1] or [None])
            else:
                values.append(e)
        return values
    return []


def parse_calls(src: str) -> list[tuple[str, tuple[Any, ...]]]:
    """The calls a chunk makes, in order (for checks without running it)."""
    out: list[tuple[str, tuple[Any, ...]]] = []
    for _, exprs in _Parser(src).chunk():
        out.extend((e.fn, e.args) for e in exprs if isinstance(e, _Call))
    return out
