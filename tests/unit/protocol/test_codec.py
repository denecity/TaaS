from __future__ import annotations

import json
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from lupa import lua52  # pyright: ignore[reportMissingTypeStubs]

from taas.protocol import (
    Chunk,
    Exec,
    Hello,
    ProtocolError,
    Reassembler,
    Result,
    decode,
    encode,
    lua_literal,
    split,
)


def test_encode_omits_none_and_is_ascii() -> None:
    text = encode(Exec(id="r1", src="print('é')"))
    assert text == '{"type":"exec","id":"r1","src":"print(\'\\u00e9\')"}'
    assert text.isascii()


def test_decode_messages() -> None:
    hello = decode('{"type":"hello","computer_id":3,"boot":"b","firmware":"2.0.0","protocol":2,"pose":null}')
    assert isinstance(hello, Hello) and hello.pose is None
    r = decode('{"type":"result","id":"x","ok":true,"n":2,"values":[null,2],"ms":5,"extra":1}')
    assert isinstance(r, Result) and r.values == [None, 2] and r.value is None
    with pytest.raises(ProtocolError):
        decode("[1]")
    with pytest.raises(ProtocolError):
        decode('{"type":"nope"}')
    with pytest.raises(ProtocolError):
        decode("{")


@settings(max_examples=60, deadline=None)
@given(st.text(min_size=0, max_size=5000), st.integers(min_value=600, max_value=4096))
def test_split_and_reassemble(payload: str, max_message: int) -> None:
    text = encode({"type": "exec", "id": "c1", "src": payload})
    parts = split(text, max_message, "c1")
    assert all(len(p) <= max_message for p in parts)
    if len(parts) == 1:
        assert parts[0] == text
        return
    r = Reassembler()
    out = None
    for p in reversed(parts):  # order of arrival doesn't matter
        chunk = decode(p)
        assert isinstance(chunk, Chunk)
        out = r.feed(chunk, 0) or out
    assert out == text
    assert len(r) == 0


def test_reassembler_limits() -> None:
    r = Reassembler(max_bytes=10, timeout_ms=100)
    assert r.feed(Chunk(chunk_of="a", seq=1, total=2, data="12345"), 0) is None
    with pytest.raises(ProtocolError):
        r.feed(Chunk(chunk_of="a", seq=2, total=2, data="1234567"), 0)
    r.feed(Chunk(chunk_of="b", seq=1, total=2, data="x"), 0)
    assert r.expire(50) == []
    assert r.expire(200) == ["b"]
    with pytest.raises(ProtocolError):
        r.feed(Chunk(chunk_of="c", seq=3, total=2, data="x"), 0)


lua_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**31), 2**31) | st.text(max_size=20),
    lambda children: (
        st.lists(children.filter(lambda v: v is not None), max_size=4)
        | st.dictionaries(st.text(min_size=1, max_size=8), children.filter(lambda v: v is not None), max_size=4)
    ),
    max_leaves=12,
)


def _to_py(v: Any) -> Any:
    if lua52.lua_type(v) == "table":  # pyright: ignore[reportUnknownMemberType]
        keys = list(v.keys())
        if keys and all(isinstance(k, int) for k in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
            return [_to_py(v[i]) for i in range(1, len(keys) + 1)]
        if not keys:
            return "<empty>"
        return {k: _to_py(x) for k, x in v.items()}
    return v


def _normalise(v: Any) -> Any:
    if isinstance(v, list):
        return [_normalise(x) for x in v] if v else "<empty>"  # pyright: ignore[reportUnknownVariableType]
    if isinstance(v, dict):
        return {k: _normalise(x) for k, x in v.items()} if v else "<empty>"  # pyright: ignore[reportUnknownVariableType]
    return v


@settings(max_examples=80, deadline=None)
@given(lua_values)
def test_lua_literal_round_trips(value: Any) -> None:
    lua = lua52.LuaRuntime(encoding="utf-8")
    result = lua.eval(lua_literal(value))
    assert _to_py(result) == _normalise(value)


def test_lua_literal_strings_are_byte_exact() -> None:
    lua = lua52.LuaRuntime(encoding=None)
    s = 'a"b\\c\nd\té\x00'
    out = lua.eval(lua_literal(s))
    assert out == s.encode("utf-8")
    assert json.dumps(lua_literal("x")) == '"\\"x\\""'
