"""Versions and ranges for the four ecosystems (stage-2 "Versions", R2-2, R2-3).

``key(ecosystem, text)`` is the single source of order and equality: two texts
of one ecosystem are the same version exactly when their keys are equal, and
one is older exactly when its key is smaller. Keys of different ecosystems are
never compared. Every function refuses text longer than 64 characters.

A range is ``{"introduced": <version or null>, "fixed": <version or null>}``,
both bounds in the advisory's ecosystem; ``introduced`` is inclusive and
``fixed`` exclusive, a null bound is open.
"""

import re
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
MAX_LENGTH = 64

Key = Tuple[Any, ...]

# A number: decimal, at most 9 digits, no leading zero ("0" itself allowed).
_N = r"(?:0|[1-9][0-9]{0,8})"

# --- plain ------------------------------------------------------------------

_PLAIN_RE = re.compile(rf"({_N})\.({_N})\.({_N})", re.ASCII)


def _plain(text: str) -> Key:
    match = _PLAIN_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a plain version: {text!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


# --- wren -------------------------------------------------------------------

_IDENTS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
_WREN_RE = re.compile(rf"({_N})\.({_N})\.({_N})(?:-({_IDENTS}))?(?:\+{_IDENTS})?", re.ASCII)
_DIGITS_RE = re.compile(r"[0-9]+", re.ASCII)
_NUMBER_RE = re.compile(_N, re.ASCII)


def _wren(text: str) -> Key:
    match = _WREN_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a wren version: {text!r}")
    core = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    pre = match.group(4)
    if pre is None:
        return core + ((1,),)  # no pre-release: newer than any pre-release
    idents = []
    for ident in pre.split("."):
        if _DIGITS_RE.fullmatch(ident):
            if not _NUMBER_RE.fullmatch(ident):
                raise ValueError(f"numeric pre-release identifier is not a number: {ident!r}")
            idents.append((1, int(ident), ""))  # numeric: newer than alphanumeric
        else:
            idents.append((0, 0, ident))
    # Tuple order makes a pre-release older than a longer one it is a prefix of.
    return core + ((0,) + tuple(idents),)


# --- heron ------------------------------------------------------------------

_HERON_RE = re.compile(
    rf"(?:({_N})!)?({_N}(?:\.{_N}){{0,4}})(?:(a|b|rc)({_N})|\.(post|dev)({_N}))?", re.ASCII)
_HERON_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}
_HERON_RELEASE = 5


def _heron(text: str) -> Key:
    match = _HERON_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a heron version: {text!r}")
    epoch = int(match.group(1)) if match.group(1) is not None else 0
    release = [int(part) for part in match.group(2).split(".")]
    release += [0] * (_HERON_RELEASE - len(release))  # shorter release: followed by zeros
    kind = match.group(3) or match.group(5)
    number = match.group(4) if match.group(4) is not None else match.group(6)
    return (epoch, *release, _HERON_RANK[kind], int(number) if number is not None else 0)


# --- crane ------------------------------------------------------------------

_CRANE_RE = re.compile(rf"(?:({_N}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?", re.ASCII)
_RUN_RE = re.compile(r"([^0-9]*)([0-9]*)", re.ASCII)
_END = 1  # the end of a non-digit run: after "~", before every letter


def _char_rank(char: str) -> int:
    if char == "~":
        return 0
    if char == ".":
        return 300
    if char == "+":
        return 301
    return ord(char)  # letters, compared as strings


# Missing runs compare as an empty non-digit run and an empty digit run. Every run after
# the first pair starts with a non-digit, so ending a part with that empty pair makes
# flat tuple order and equality agree with run-by-run comparison.
_TERMINATOR = (_END, 0)


def _crane_part(part: str) -> Key:
    flat = []
    position = 0
    while position < len(part):
        match = _RUN_RE.match(part, position)
        letters, digits = match.group(1), match.group(2)
        if len(digits) > 9:
            raise ValueError(f"digit run longer than 9 digits: {digits!r}")
        flat.extend(_char_rank(c) for c in letters)
        flat.append(_END)
        flat.append(int(digits) if digits else 0)
        position = match.end()
    return tuple(flat) + _TERMINATOR


def _crane(text: str) -> Key:
    match = _CRANE_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a crane version: {text!r}")
    epoch = int(match.group(1)) if match.group(1) is not None else 0
    revision = match.group(3) if match.group(3) is not None else "0"
    return (epoch, _crane_part(match.group(2)), _crane_part(revision))


# --- public interface -------------------------------------------------------

_PARSERS: Dict[str, Callable[[str], Key]] = {
    "plain": _plain, "wren": _wren, "heron": _heron, "crane": _crane,
}


@lru_cache(maxsize=131072)
def _parse_str(ecosystem: str, text: str) -> Key:
    if len(text) > MAX_LENGTH:
        raise ValueError(f"version longer than {MAX_LENGTH} characters")
    return _PARSERS[ecosystem](text)


def parse(ecosystem: str, text: object) -> Key:
    """Return the version's key; raise ValueError when ``text`` is not a version of ``ecosystem``."""
    if ecosystem not in _PARSERS:
        raise ValueError(f"unknown ecosystem: {ecosystem!r}")
    if type(text) is not str:
        raise ValueError(f"not a version: {text!r}")
    return _parse_str(ecosystem, text)


def key(ecosystem: str, text: str) -> Key:
    """Sort key: ``sorted(texts, key=lambda t: key(eco, t))`` orders oldest first."""
    return parse(ecosystem, text)


def is_version(ecosystem: str, text: object) -> bool:
    try:
        parse(ecosystem, text)
    except ValueError:
        return False
    return True


def _bound(ecosystem: str, value: Optional[str]) -> Optional[Key]:
    return None if value is None else parse(ecosystem, value)


def inside(ecosystem: str, version: str, ranges: Iterable[Mapping[str, Optional[str]]]) -> bool:
    """True when ``version`` is inside at least one range, all in ``ecosystem``."""
    v = parse(ecosystem, version)
    for rng in ranges:
        introduced, fixed = _bound(ecosystem, rng["introduced"]), _bound(ecosystem, rng["fixed"])
        if (introduced is None or v >= introduced) and (fixed is None or v < fixed):
            return True
    return False
