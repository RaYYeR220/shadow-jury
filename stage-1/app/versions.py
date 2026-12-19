"""Versions and ranges (spec §3, R1.23-R1.25).

A version is MAJOR.MINOR.PATCH: three non-negative integers of at most 9 digits,
no leading zero (``0`` itself allowed), nothing else. ``key`` turns a version
into a tuple of ints, so tuple order is the spec's component-wise order.

A range is ``{"introduced": <version or null>, "fixed": <version or null>}``.
"""

import re
from functools import lru_cache
from typing import Iterable, Mapping, Optional, Tuple

Key = Tuple[int, int, int]

_PART = r"(0|[1-9][0-9]{0,8})"
_VERSION_RE = re.compile(rf"{_PART}\.{_PART}\.{_PART}", re.ASCII)


@lru_cache(maxsize=65536)
def _parse_str(text: str) -> Key:
    match = _VERSION_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a version: {text!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse(text: object) -> Key:
    """Return the version's component tuple; raise ValueError when ``text`` is not a version."""
    if type(text) is not str:
        raise ValueError(f"not a version: {text!r}")
    return _parse_str(text)


def key(text: str) -> Key:
    """Sort key for a valid version: ``sorted(versions, key=key)`` orders oldest first."""
    return parse(text)


def is_version(text: object) -> bool:
    try:
        parse(text)
    except ValueError:
        return False
    return True


def _bound(value: Optional[str]) -> Optional[Key]:
    return None if value is None else parse(value)


def inside(version: str, ranges: Iterable[Mapping[str, Optional[str]]]) -> bool:
    """True when ``version`` is inside at least one range.

    ``introduced`` is inclusive and ``fixed`` exclusive; a null bound is open.
    """
    v = parse(version)
    for rng in ranges:
        introduced, fixed = _bound(rng["introduced"]), _bound(rng["fixed"])
        if (introduced is None or v >= introduced) and (fixed is None or v < fixed):
            return True
    return False
