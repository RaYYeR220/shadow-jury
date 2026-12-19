"""JSON decoding of request bodies and the canonical text used to compare them (§4, §12)."""
from __future__ import annotations

import json
from typing import Any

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
