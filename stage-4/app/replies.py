"""The completed responses kept for retries (§12), by (caller, key).

They are most of a large state's bytes (each keeps its body and its response as text), yet an
import or a start-up seldom needs them before the next write. So a state read from a document
of its own (an export imported as sent) keeps them as that document's bytes, and parses them
the first time a request looks one up; an export written before then puts those bytes back
as they were (`dumped`).
"""
from __future__ import annotations

from typing import Any

import orjson

from .jsonio import Encoded, paused_gc

Key = tuple[str, str]               # (caller, idempotency key)

_START = b',"idem":'                # the state's own key: never inside a string, where every
_END = b'],"known_from":'           # quote is escaped, nor in a nested record (none has it)


class Replies:
    """A dict of completed responses, parsed on first use when it came as bytes."""
    __slots__ = ("_items", "_raw")

    def __init__(self, items: dict[Key, dict] | None = None,
                 raw: bytes | memoryview | None = None):
        self._items = items if raw is None else None
        self._raw = raw
        if self._items is None and raw is None:
            self._items = {}

    def _parsed(self) -> dict[Key, dict]:
        if self._items is None:
            with paused_gc(keep=True):
                self._items = {(c, k): r for c, k, r in orjson.loads(self._raw)}
            self._raw = None
        return self._items

    def get(self, key: Key) -> dict | None:
        return self._parsed().get(key)

    def __contains__(self, key: Key) -> bool:
        return key in self._parsed()

    def __setitem__(self, key: Key, record: dict) -> None:
        self._parsed()[key] = record

    def __len__(self) -> int:
        return len(self._parsed())

    def dumped(self) -> Any:
        """The value of the state's "idem" in a dump: [[caller, key, record], ...]."""
        if self._items is None:
            return Encoded(bytes(self._raw))
        return [[c, k, r] for (c, k), r in self._items.items()]


def split(data: bytes, low: int, high: int) -> tuple[bytes, memoryview] | None:
    """`data[low:high]`, a dumped state's canonical bytes (`encode`), as the bytes of the state
    without "idem" and a view of the bytes of "idem" itself (a JSON array); None when they are
    not laid out that way."""
    start = data.find(_START, low, high)
    if start < 0 or data[start + len(_START):start + len(_START) + 1] != b"[":
        return None
    end = data.find(_END, start, high)
    if end < 0:
        return None
    view = memoryview(data)
    return b"".join((view[low:start], view[end + 1:high])), view[start + len(_START):end + 1]
