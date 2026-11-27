"""Pure-Python reader for the Lua *data* files DCS writes (diff.lua, modifiers.lua).

Saved Games files are routinely shared between players, so they are parsed as
data and never executed.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


class LuaParseError(ValueError):
    pass


_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<comment>--\[\[.*?\]\]|--[^\n]*)
  | (?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
  | (?P<number>-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punct>[{}\[\]=,;])
    """,
    re.VERBOSE | re.DOTALL,
)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\", "\n": "\n"}
_MAX_DEPTH = 64


def _tokenize(text: str):
    pos, end = 0, len(text)
    while pos < end:
        match = _TOKEN.match(text, pos)
        if not match:
            raise LuaParseError(f"unexpected character {text[pos]!r} at offset {pos}")
        pos = match.end()
        if match.lastgroup not in ("ws", "comment"):
            yield match.lastgroup, match.group()
    yield "eof", ""


class _Parser:
    def __init__(self, text: str):
        self.tokens = list(_tokenize(text))
        self.i = 0

    def peek(self, offset: int = 0):
        return self.tokens[min(self.i + offset, len(self.tokens) - 1)]

    def take(self, expected: str | None = None):
        kind, value = self.tokens[self.i]
        if expected is not None and value != expected:
            raise LuaParseError(f"expected {expected!r}, found {value or 'end of file'!r}")
        self.i += 1
        return kind, value

    def value(self, depth: int = 0) -> Any:
        if depth > _MAX_DEPTH:
            raise LuaParseError("table nesting too deep")
        kind, value = self.peek()
        if value == "{":
            return self.table(depth + 1)
        self.take()
        if kind == "string":
            return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)),
                          value[1:-1], flags=re.DOTALL)
        if kind == "number":
            if "x" in value.lower():
                return int(value, 16)
            number = float(value)
            return int(number) if number.is_integer() and "." not in value else number
        if value in ("true", "false"):
            return value == "true"
        if value == "nil":
            return None
        raise LuaParseError(f"unsupported value {value or 'end of file'!r}")

    def table(self, depth: int) -> dict:
        self.take("{")
        result: dict = {}
        index = 1
        while self.peek()[1] != "}":
            kind, value = self.peek()
            if value == "[":
                self.take()
                key = self.value(depth)
                self.take("]")
                self.take("=")
                result[key] = self.value(depth)
            elif kind == "name" and self.peek(1)[1] == "=":
                self.take()
                self.take("=")
                result[value] = self.value(depth)
            else:
                result[index] = self.value(depth)
                index += 1
            if self.peek()[1] in (",", ";"):
                self.take()
            elif self.peek()[1] != "}":
                raise LuaParseError(f"expected ',' or '}}', found {self.peek()[1]!r}")
        self.take("}")
        return result


def parse(text: str) -> Any:
    """Parse ``local x = {...} return x`` or ``return {...}``."""
    parser = _Parser(text.lstrip("﻿"))
    if parser.peek()[1] == "local":
        parser.take()
        parser.take()
        parser.take("=")
        return parser.value()
    if parser.peek()[1] == "return":
        parser.take()
    return parser.value()


def load_file(path: Path) -> Any:
    try:
        return parse(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise LuaParseError(str(exc)) from exc


def as_list(value: Any) -> list:
    """Lua arrays arrive as {1: a, 2: b}; return [a, b]."""
    if not isinstance(value, dict):
        return []
    return [value[k] for k in sorted(k for k in value if isinstance(k, int))]
