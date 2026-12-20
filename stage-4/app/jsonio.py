"""JSON decoding of request bodies and the canonical text used to compare them (§4, §12)."""
from __future__ import annotations

import contextlib
import gc
import json
from typing import Any, Iterator

import orjson

from .errors import invalid


def _no_constant(name: str) -> Any:
    raise ValueError(f"not JSON: {name}")


def _unique_pairs(pairs: list) -> dict:
    found: dict = {}
    for name, value in pairs:
        if name in found:
            raise ValueError(f"field {name!r} given twice")
        found[name] = value
    return found


def parse_json(raw: bytes) -> Any:
    """The JSON value of a request body; 422 when it is not JSON (NaN and Infinity included)."""
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_no_constant,
                          object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        raise invalid(f"malformed body: {error}") from None


def canonical(value: Any) -> str:
    """One text per JSON value: key order and whitespace do not matter (R-8)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class Encoded:  # pylint: disable=too-few-public-methods
    """A value already in `encode`'s form, written as these bytes."""
    __slots__ = ("data",)

    def __init__(self, data: bytes):
        self.data = data


def _as_fragment(value: Any) -> Any:
    if isinstance(value, Encoded):
        return orjson.Fragment(value.data)
    raise TypeError(f"not JSON: {type(value).__name__}")


def _as_value(value: Any) -> Any:
    if isinstance(value, Encoded):
        return json.loads(value.data)
    raise TypeError(f"not JSON: {type(value).__name__}")


def encode(value: Any) -> bytes:
    """`value` as compact UTF-8 JSON with sorted keys: one byte string per JSON value. orjson
    for speed; the standard library for integers beyond 64 bits, which orjson cannot write.
    An `Encoded` inside is written as its bytes."""
    try:
        return orjson.dumps(value, default=_as_fragment, option=orjson.OPT_SORT_KEYS)
    except TypeError:
        return json.dumps(value, default=_as_value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")


def response(value: Any) -> bytes:
    """`value` as a response body: compact UTF-8 JSON, keys in the order given. orjson for
    speed; the standard library for integers beyond 64 bits."""
    try:
        return orjson.dumps(value)
    except TypeError:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def response_text(value: Any) -> str:
    """`response(value)` as text: how a completed response is kept for retries (§12), so a
    repeat sends the very bytes the first answer sent, whatever later re-encodes the state."""
    return response(value).decode("utf-8")


def decoders() -> tuple:
    """Fast then exact JSON decoders: orjson reads an integer beyond 64 bits as a float, so a
    caller that finds a decoded value inconsistent tries the standard library next."""
    return orjson.loads, json.loads


@contextlib.contextmanager
def paused_gc(keep: bool = False) -> Iterator[None]:
    """No cyclic garbage collection while whole-state documents are built or read: they make
    millions of objects and none of them form cycles worth collecting mid-way. With `keep`,
    what was made is long-lived (a state read in): it is frozen before collection resumes,
    or the first collection after would scan every one of those objects."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if keep:
            gc.freeze()
        if enabled:
            gc.enable()
