"""Request validation: every check that ends in ``422 validation_failed``.

Each body function takes the parsed JSON (any type) and returns a normalised
dict or raises ``ValidationError`` with a readable message (R1.29). Versions stay
strings, as the request wrote them; ``versions.key`` decides order and sameness.
Every record naming a package comes back with its ``ecosystem`` (``plain`` when
absent, R2-1). State checks (unknown ids, unknown releases, stale days, taken
tokens) are not made here.
"""

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import versions
from .versions import ECOSYSTEMS

_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}", re.ASCII)
_PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}", re.ASCII)
_LIMIT_RE = re.compile(r"[0-9]{1,9}", re.ASCII)

TOKEN_ROLES = ("feed", "scanner")
EXPOSURES_PARAMS = ("deployment_id", "limit", "after", "ecosystem", "as_of", "known")
MAX_DAY = 999_999_999                         # a day of at most 9 digits (R4-7 `until`)
MAX_REQUIRES = 10


class ValidationError(Exception):
    """The request is ``422 validation_failed``; ``str(error)`` says why."""


def is_id(value: object) -> bool:
    return type(value) is str and _ID_RE.fullmatch(value) is not None


def is_package(value: object) -> bool:
    return type(value) is str and _PACKAGE_RE.fullmatch(value) is not None


def idempotency_key(value: Optional[str]) -> str:
    if value is None:
        raise ValidationError("Idempotency-Key header is required")
    if not 1 <= len(value) <= 200:
        raise ValidationError("Idempotency-Key must be 1 to 200 characters")
    return value


# --- field checks -----------------------------------------------------------


def _fields(value: Any, where: str, required: Tuple[str, ...], optional: Tuple[str, ...] = ()) -> Mapping[str, Any]:
    if type(value) is not dict:
        raise ValidationError(f"{where} must be an object")
    unknown = sorted(set(value) - set(required) - set(optional))
    if unknown:
        raise ValidationError(f"{where} has unknown field {unknown[0]!r}")
    for name in required:
        if name not in value:
            raise ValidationError(f"{where} is missing {name!r}")
    return value


def _int(value: Any, name: str, low: int, high: Optional[int] = None) -> int:
    if type(value) is not int:  # bool and float are not integers
        raise ValidationError(f"{name} must be an integer")
    if value < low or (high is not None and value > high):
        bound = f"from {low} to {high}" if high is not None else f"{low} or more"
        raise ValidationError(f"{name} must be {bound}")
    return value


def _day(value: Any) -> int:
    return _int(value, "day", 0)


def _id(value: Any, name: str) -> str:
    if not is_id(value):
        raise ValidationError(f"{name} must match ^[A-Za-z0-9_.:-]{{1,64}}$")
    return value


def _package(value: Any) -> str:
    if not is_package(value):
        raise ValidationError("package must match ^[a-z0-9][a-z0-9-]{0,63}$")
    return value


def _ecosystem(body: Mapping[str, Any]) -> str:
    """The optional ``ecosystem`` field: absent means ``plain`` (R2-1)."""
    value = body.get("ecosystem", "plain")
    if type(value) is not str or value not in ECOSYSTEMS:
        raise ValidationError("ecosystem must be one of " + ", ".join(ECOSYSTEMS))
    return value


def _version(value: Any, ecosystem: str, name: str = "version") -> str:
    if not versions.is_version(ecosystem, value):
        raise ValidationError(f"{name} must be a {ecosystem} version of at most {versions.MAX_LENGTH} characters")
    return value


def _token(value: Any, name: str) -> str:
    if type(value) is not str or value == "":
        raise ValidationError(f"{name} must be a non-empty string")
    return value


def _list(value: Any, name: str, low: int, high: Optional[int] = None) -> List[Any]:
    if type(value) is not list:
        raise ValidationError(f"{name} must be a list")
    if len(value) < low or (high is not None and len(value) > high):
        bound = f"{low} to {high}" if high is not None else f"at least {low}"
        raise ValidationError(f"{name} must hold {bound} items")
    return value


def _distinct(values: List[Any], what: str) -> None:
    if len(set(values)) != len(values):
        raise ValidationError(f"{what} must be unique")


def _criticality(value: Any) -> int:
    return _int(value, "criticality", 1, 5)


def _windows(value: Any) -> List[int]:
    items = [_int(item, "windows item", 0, 6) for item in _list(value, "windows", 1)]
    _distinct(items, "windows")
    return items


def _range(value: Any, ecosystem: str) -> Dict[str, Optional[str]]:
    _fields(value, "range", ("introduced", "fixed"))
    introduced = None if value["introduced"] is None else _version(value["introduced"], ecosystem, "introduced")
    fixed = None if value["fixed"] is None else _version(value["fixed"], ecosystem, "fixed")
    if (introduced is not None and fixed is not None
            and not versions.key(ecosystem, introduced) < versions.key(ecosystem, fixed)):
        raise ValidationError("introduced must be older than fixed")
    return {"introduced": introduced, "fixed": fixed}


# --- request bodies ---------------------------------------------------------


def reset(body: Any) -> Dict[str, Any]:
    """``POST /_test/reset`` (R1.31, R-5)."""
    _fields(body, "body", ("teams", "deployments", "feed_token", "scanner_token", "ops_token"))
    teams = []
    for item in _list(body["teams"], "teams", 0):
        _fields(item, "team", ("team_id", "token"))
        teams.append({"team_id": _id(item["team_id"], "team_id"), "token": _token(item["token"], "token")})
    team_ids = {team["team_id"] for team in teams}
    _distinct([team["team_id"] for team in teams], "team_id values")

    deployments = []
    for item in _list(body["deployments"], "deployments", 0):
        _fields(item, "deployment", ("deployment_id", "team_id", "criticality", "windows"))
        team_id = _id(item["team_id"], "team_id")
        if team_id not in team_ids:
            raise ValidationError(f"deployment team_id {team_id!r} is not a listed team")
        deployments.append({
            "deployment_id": _id(item["deployment_id"], "deployment_id"),
            "team_id": team_id,
            "criticality": _criticality(item["criticality"]),
            "windows": _windows(item["windows"]),
        })
    _distinct([d["deployment_id"] for d in deployments], "deployment_id values")

    result: Dict[str, Any] = {"teams": teams, "deployments": deployments}
    for name in ("feed_token", "scanner_token", "ops_token"):
        result[name] = _token(body[name], name)
    _distinct([team["token"] for team in teams]
              + [result["feed_token"], result["scanner_token"], result["ops_token"]], "tokens")
    return result


def tokens(body: Any) -> Dict[str, Any]:
    """``POST /tokens`` (R1.35, R-6): ``{"role" | "team_id", "token", "day"}``, as given."""
    _fields(body, "body", ("token", "day"), ("role", "team_id"))
    if ("role" in body) == ("team_id" in body):
        raise ValidationError("body must name exactly one of 'role' and 'team_id'")
    if "role" in body:
        if body["role"] not in TOKEN_ROLES:
            raise ValidationError("role must be 'feed' or 'scanner'")
        caller = {"role": body["role"]}
    else:
        caller = {"team_id": _id(body["team_id"], "team_id")}
    return {**caller, "token": _token(body["token"], "token"), "day": _day(body["day"])}


def _release_fields(body: Any) -> Dict[str, Any]:
    _fields(body, "body", ("package", "version", "day"), ("ecosystem",))
    ecosystem = _ecosystem(body)
    return {
        "ecosystem": ecosystem,
        "package": _package(body["package"]),
        "version": _version(body["version"], ecosystem),
        "day": _day(body["day"]),
    }


def _requires(value: Any, ecosystem: str, own: str) -> List[Dict[str, Any]]:
    """Stage 3 "Requirements": up to 10, each another package of the release's ecosystem,
    at most once, with a range in that ecosystem's order."""
    out = []
    for item in _list(value, "requires", 0, MAX_REQUIRES):
        _fields(item, "requirement", ("package", "range"))
        package = _package(item["package"])
        if package == own:
            raise ValidationError("a requirement names a package other than the release's own")
        out.append({"package": package, "range": _range(item["range"], ecosystem)})
    _distinct([r["package"] for r in out], "required packages")
    return out


def release(body: Any) -> Dict[str, Any]:
    """``POST /releases``: ``{"ecosystem", "package", "version", "day", "requires"}``;
    ``requires`` is ``[]`` when the request has none."""
    _fields(body, "body", ("package", "version", "day"), ("ecosystem", "requires"))
    fields = _release_fields({k: v for k, v in body.items() if k != "requires"})
    fields["requires"] = _requires(body.get("requires", []), fields["ecosystem"], fields["package"])
    return fields


def yank(body: Any) -> Dict[str, Any]:
    """``POST /yanks``: ``{"ecosystem", "package", "version", "day"}``; the version may be
    any text of a released version (R2-2), so only its form is checked here."""
    return _release_fields(body)


def freeze(body: Any) -> Dict[str, Any]:
    """``POST /freezes`` (R2-6): ``day`` <= ``from`` <= ``until``."""
    _fields(body, "body", ("deployment_id", "from", "until", "day"))
    deployment_id = _id(body["deployment_id"], "deployment_id")
    day = _day(body["day"])
    start = _int(body["from"], "from", 0)
    until = _int(body["until"], "until", 0)
    if start < day:
        raise ValidationError("from must be at least day")
    if until < start:
        raise ValidationError("until must be at least from")
    return {"deployment_id": deployment_id, "from": start, "until": until, "day": day}


def advisory(body: Any) -> Dict[str, Any]:
    _fields(body, "body", ("advisory_id", "package", "ranges", "severity", "likelihood", "day"), ("ecosystem",))
    ecosystem = _ecosystem(body)
    return {
        "advisory_id": _id(body["advisory_id"], "advisory_id"),
        "ecosystem": ecosystem,
        "package": _package(body["package"]),
        "ranges": [_range(item, ecosystem) for item in _list(body["ranges"], "ranges", 1, 10)],
        "severity": _int(body["severity"], "severity", 0, 100),
        "likelihood": _int(body["likelihood"], "likelihood", 0, 1000),
        "day": _day(body["day"]),
    }


def exploited(body: Any) -> Dict[str, Any]:
    """A flag, with the stage-4 ``since`` (R4-3): an integer from 0 to the flag's ``day``.
    ``since`` comes back as None when absent; before_publication is the core's check."""
    _fields(body, "body", ("day",), ("since",))
    day = _day(body["day"])
    since = _int(body["since"], "since", 0, day) if "since" in body else None
    return {"day": day, "since": since}


def amendment(body: Any, ecosystem: str) -> Dict[str, Any]:
    """POST /advisories/{id}/amendments (R4-1): ``day`` and at least one of ``ranges`` and
    ``severity``, each as in §7; ``ranges`` in the advisory's ``ecosystem``. Only the
    fields given come back."""
    _fields(body, "body", ("day",), ("ranges", "severity"))
    if "ranges" not in body and "severity" not in body:
        raise ValidationError("an amendment needs ranges or severity")
    fields: Dict[str, Any] = {"day": _day(body["day"])}
    if "ranges" in body:
        fields["ranges"] = [_range(item, ecosystem) for item in _list(body["ranges"], "ranges", 1, 10)]
    if "severity" in body:
        fields["severity"] = _int(body["severity"], "severity", 0, 100)
    return fields


def withdrawal(body: Any) -> Dict[str, Any]:
    """POST /advisories/{id}/withdrawal (R4-2): ``day`` only."""
    _fields(body, "body", ("day",))
    return {"day": _day(body["day"])}


def acceptance(body: Any) -> Dict[str, Any]:
    """POST /acceptances (R4-7): all four fields, ``until`` a day of at most 9 digits and
    at least ``day``. Permission, 404 and not_exposed are the core's checks."""
    _fields(body, "body", ("deployment_id", "advisory_id", "until", "day"))
    deployment_id = _id(body["deployment_id"], "deployment_id")
    advisory_id = _id(body["advisory_id"], "advisory_id")
    day = _day(body["day"])
    if type(body["until"]) is not int or not day <= body["until"] <= MAX_DAY:
        raise ValidationError("until must be a day from the request's day to 999999999")
    return {"deployment_id": deployment_id, "advisory_id": advisory_id, "until": body["until"], "day": day}


def scan(body: Any) -> Dict[str, Any]:
    """``packages`` comes back as ``[{"ecosystem", "package", "version"}]`` sorted by
    ecosystem name, then package name; each (ecosystem, package) appears once."""
    _fields(body, "body", ("day", "packages"))
    packages = []
    for item in _list(body["packages"], "packages", 0):
        _fields(item, "package entry", ("package", "version"), ("ecosystem",))
        ecosystem = _ecosystem(item)
        packages.append({
            "ecosystem": ecosystem,
            "package": _package(item["package"]),
            "version": _version(item["version"], ecosystem),
        })
    _distinct([(p["ecosystem"], p["package"]) for p in packages], "packages")
    packages.sort(key=lambda p: (p["ecosystem"], p["package"]))
    return {"day": _day(body["day"]), "packages": packages}


def change(body: Any) -> Dict[str, Any]:
    """``criticality`` and ``windows`` appear in the result only when given."""
    _fields(body, "body", ("day",), ("criticality", "windows"))
    if "criticality" not in body and "windows" not in body:
        raise ValidationError("a change needs criticality or windows")
    result: Dict[str, Any] = {"day": _day(body["day"])}
    if "criticality" in body:
        result["criticality"] = _criticality(body["criticality"])
    if "windows" in body:
        result["windows"] = _windows(body["windows"])
    return result


def plan(body: Any) -> Dict[str, Any]:
    _fields(body, "body", ("day", "slots"))
    return {"day": _day(body["day"]), "slots": _int(body["slots"], "slots", 0, 1000)}


# --- query parameters -------------------------------------------------------


def _once(params: Mapping[str, List[str]], allowed: Tuple[str, ...]) -> None:
    for name, values in params.items():
        if name not in allowed:
            raise ValidationError(f"unknown query parameter {name!r}")
        if len(values) != 1:
            raise ValidationError(f"query parameter {name!r} must be given once")


def _query_day(params: Mapping[str, List[str]], name: str) -> Optional[int]:
    """A day in the query, parsed exactly like ``limit``: given once, 1 to 9 decimal digits
    (``07`` is 7), so -1, +3, " 3", 1.0 and an empty value are 422 (R3-6, R3-11, R4-6)."""
    if name not in params:
        return None
    if len(params[name]) != 1:
        raise ValidationError(f"query parameter {name!r} must be given once")
    raw = params[name][0]
    if not _LIMIT_RE.fullmatch(raw):
        raise ValidationError(f"{name} must be a day: an integer from 0 to the highest accepted day")
    return int(raw)


def _as_of(params: Mapping[str, List[str]]) -> Optional[int]:
    """Stage 3 "Reading the past". Whether it is at most the highest accepted day (and at
    least the import floor, R3-8) is the core's check, also 422."""
    return _query_day(params, "as_of")


def _known(params: Mapping[str, List[str]], as_of: Optional[int]) -> Optional[int]:
    """Stage 4 "Reading what was known" (R4-6), checked after ``as_of``: only together with
    ``as_of`` and not below it. At most the highest accepted day, and at least the floor
    after an import (R4-10), are the core's checks, also 422."""
    known = _query_day(params, "known")
    if known is not None and as_of is None:
        raise ValidationError("known needs as_of")
    if known is not None and known < as_of:
        raise ValidationError("known must be a day from as_of to the highest accepted day")
    return known


def as_of_query(params: Mapping[str, List[str]]) -> Dict[str, Any]:
    """``GET /deployments/{id}``: ``as_of``, given at most once. Other parameters, ``known``
    included, are ignored there (R3-11, R4-6)."""
    return {"as_of": _as_of(params)}


def summary_query(params: Mapping[str, List[str]]) -> Dict[str, Any]:
    """``GET /summary``: ``as_of``, then ``known`` (R4-6). Other parameters are ignored."""
    as_of = _as_of(params)
    return {"as_of": as_of, "known": _known(params, as_of)}


def exposures_query(params: Mapping[str, List[str]]) -> Dict[str, Any]:
    """``GET /exposures`` (R1.44, R-7, R2-1). ``params`` maps each name to all its values.

    ``deployment_id`` comes back as given; whether it exists is a state check.
    """
    _once(params, EXPOSURES_PARAMS)
    limit = 100
    if "limit" in params:
        raw = params["limit"][0]
        if not _LIMIT_RE.fullmatch(raw) or not 1 <= int(raw) <= 500:
            raise ValidationError("limit must be an integer from 1 to 500")
        limit = int(raw)
    after = None
    if "after" in params:
        parts = params["after"][0].split("/")
        if len(parts) != 2 or not all(is_id(part) for part in parts):
            raise ValidationError("after must be <deployment_id>/<advisory_id>")
        after = (parts[0], parts[1])
    as_of = _as_of(params)                                   # checked after limit and after
    known = _known(params, as_of)                            # then known (R4-6)
    ecosystem = None
    if "ecosystem" in params:
        ecosystem = params["ecosystem"][0]
        if ecosystem not in ECOSYSTEMS:
            raise ValidationError("ecosystem must be one of " + ", ".join(ECOSYSTEMS))
    deployment_id = params["deployment_id"][0] if "deployment_id" in params else None
    return {"deployment_id": deployment_id, "limit": limit, "after": after, "ecosystem": ecosystem,
            "as_of": as_of, "known": known}
