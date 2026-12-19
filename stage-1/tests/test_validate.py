import copy

import pytest

from app import validate as v
from app.validate import ValidationError

RESET = {
    "teams": [{"team_id": "t1", "token": "tok-t1"}, {"team_id": "t2", "token": "tok-t2"}],
    "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]}],
    "feed_token": "tok-feed", "scanner_token": "tok-scan", "ops_token": "tok-ops",
}
ADVISORY = {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
            "severity": 75, "likelihood": 120, "day": 3}
NOT_OBJECTS = [None, [], "x", 1, True]


def refused(fn, body):
    with pytest.raises(ValidationError):
        fn(body)


def with_change(base, path, value):
    """Copy ``base`` and set the item at ``path``; a value of ``...`` deletes it."""
    body = copy.deepcopy(base)
    target = body
    for step in path[:-1]:
        target = target[step]
    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return body


# --- names, ids, headers ----------------------------------------------------


def test_is_id():
    for good in ("t1", "A", "a.b:c-d_e", "x" * 64, "0"):
        assert v.is_id(good)
    for bad in ("", "x" * 65, "a/b", "a b", "é", "a\n", None, 1):
        assert not v.is_id(bad)


def test_is_package():
    for good in ("libz", "0", "a-b-c", "a" * 64, "9lib-"):
        assert v.is_package(good)
    for bad in ("", "-a", "Lib", "a_b", "a.b", "a" * 65, "a\n", None):
        assert not v.is_package(bad)


def test_ids_compare_as_strings():
    assert sorted(["d10", "d2", "D1", "d1"]) == ["D1", "d1", "d10", "d2"]


def test_idempotency_key():
    assert v.idempotency_key("k") == "k"
    assert v.idempotency_key("x" * 200) == "x" * 200
    for bad in (None, "", "x" * 201):
        with pytest.raises(ValidationError):
            v.idempotency_key(bad)


# --- reset ------------------------------------------------------------------


def test_reset_valid():
    out = v.reset(RESET)
    assert out == RESET
    empty = {"teams": [], "deployments": [], "feed_token": "a", "scanner_token": "b", "ops_token": "c"}
    assert v.reset(empty) == empty


@pytest.mark.parametrize("path, value", [
    (("teams",), ...),
    (("deployments",), ...),
    (("ops_token",), ...),
    (("extra",), 1),
    (("teams",), {}),
    (("teams", 0, "extra"), 1),
    (("teams", 0, "token"), ""),
    (("teams", 0, "token"), 5),
    (("teams", 1, "team_id"), "t1"),
    (("teams", 1, "token"), "tok-t1"),
    (("teams", 1, "token"), "tok-ops"),
    (("teams", 0, "team_id"), "bad id"),
    (("deployments", 0, "team_id"), "t9"),
    (("deployments", 0, "deployment_id"), ""),
    (("deployments", 0, "criticality"), 0),
    (("deployments", 0, "criticality"), 6),
    (("deployments", 0, "criticality"), True),
    (("deployments", 0, "criticality"), 3.0),
    (("deployments", 0, "criticality"), "3"),
    (("deployments", 0, "windows"), []),
    (("deployments", 0, "windows"), [0, 0]),
    (("deployments", 0, "windows"), [7]),
    (("deployments", 0, "windows"), [-1]),
    (("deployments", 0, "windows"), [False]),
    (("deployments", 0, "windows"), "0"),
    (("deployments", 0, "extra"), None),
    (("feed_token",), ""),
    (("feed_token",), None),
    (("scanner_token",), "tok-feed"),
])
def test_reset_invalid(path, value):
    refused(v.reset, with_change(RESET, path, value))


def test_reset_duplicate_deployment():
    body = copy.deepcopy(RESET)
    body["deployments"].append(dict(body["deployments"][0]))
    refused(v.reset, body)


@pytest.mark.parametrize("body", NOT_OBJECTS)
def test_bodies_must_be_objects(body):
    for fn in (v.reset, v.tokens, v.release, v.advisory, v.exploited, v.scan, v.change, v.plan):
        refused(fn, body)


# --- tokens (R-6) -----------------------------------------------------------


def test_tokens():
    assert v.tokens({"team_id": "t1", "token": "n", "day": 0}) == {"team_id": "t1", "token": "n", "day": 0}
    assert v.tokens({"role": "feed", "token": "n", "day": 2}) == {"role": "feed", "token": "n", "day": 2}
    assert v.tokens({"role": "scanner", "token": "n", "day": 2})["role"] == "scanner"


@pytest.mark.parametrize("body", [
    {"token": "n", "day": 0},
    {"role": "feed", "team_id": "t1", "token": "n", "day": 0},
    {"role": "ops", "token": "n", "day": 0},
    {"role": "team", "token": "n", "day": 0},
    {"role": None, "token": "n", "day": 0},
    {"team_id": None, "token": "n", "day": 0},
    {"team_id": "bad id", "token": "n", "day": 0},
    {"team_id": "t1", "token": "", "day": 0},
    {"team_id": "t1", "token": 7, "day": 0},
    {"team_id": "t1", "day": 0},
    {"team_id": "t1", "token": "n"},
    {"team_id": "t1", "token": "n", "day": -1},
    {"team_id": "t1", "token": "n", "day": 0, "extra": 1},
    {"feed": True, "token": "n", "day": 0},
])
def test_tokens_invalid(body):
    refused(v.tokens, body)


# --- releases, advisories, exploited -----------------------------------------


def test_release():
    body = {"package": "libz", "version": "1.10.0", "day": 0}
    assert v.release(body) == body


@pytest.mark.parametrize("body", [
    {"package": "LibZ", "version": "1.0.0", "day": 0},
    {"package": "-libz", "version": "1.0.0", "day": 0},
    {"package": "a" * 65, "version": "1.0.0", "day": 0},
    {"package": "libz", "version": "1.0", "day": 0},
    {"package": "libz", "version": "01.0.0", "day": 0},
    {"package": "libz", "version": None, "day": 0},
    {"package": "libz", "version": "1.0.0", "day": "0"},
    {"package": "libz", "version": "1.0.0", "day": 1.0},
    {"package": "libz", "version": "1.0.0", "day": True},
    {"package": "libz", "version": "1.0.0", "day": None},
    {"package": "libz", "version": "1.0.0"},
    {"package": "libz", "version": "1.0.0", "day": 0, "extra": 0},
])
def test_release_invalid(body):
    refused(v.release, body)


def test_advisory():
    assert v.advisory(ADVISORY) == ADVISORY
    open_range = with_change(ADVISORY, ("ranges",), [{"introduced": None, "fixed": None}])
    assert v.advisory(open_range)["ranges"] == [{"introduced": None, "fixed": None}]
    ten = with_change(ADVISORY, ("ranges",), [{"introduced": None, "fixed": "1.0.0"}] * 10)
    assert len(v.advisory(ten)["ranges"]) == 10
    edges = with_change(with_change(ADVISORY, ("severity",), 0), ("likelihood",), 1000)
    assert v.advisory(edges)["likelihood"] == 1000


@pytest.mark.parametrize("path, value", [
    (("ranges",), []),
    (("ranges",), [{"introduced": None, "fixed": None}] * 11),
    (("ranges",), {"introduced": None, "fixed": None}),
    (("ranges", 0), "1.0.0"),
    (("ranges", 0, "fixed"), ...),
    (("ranges", 0, "introduced"), ...),
    (("ranges", 0, "extra"), None),
    (("ranges", 0, "fixed"), "1.0.0"),
    (("ranges", 0, "fixed"), "0.9.0"),
    (("ranges", 0, "introduced"), "1.0"),
    (("ranges", 0, "introduced"), ""),
    (("severity",), 101),
    (("severity",), -1),
    (("severity",), 50.5),
    (("likelihood",), 1001),
    (("likelihood",), -1),
    (("advisory_id",), ""),
    (("advisory_id",), "a/b"),
    (("advisory_id",), "x" * 65),
    (("package",), "Libz"),
    (("day",), -1),
])
def test_advisory_invalid(path, value):
    refused(v.advisory, with_change(ADVISORY, path, value))


def test_exploited():
    assert v.exploited({"day": 9}) == {"day": 9}
    for bad in ({"day": 9, "x": 1}, {}, {"day": -1}, {"day": "9"}):
        refused(v.exploited, bad)


# --- scans, changes, plans --------------------------------------------------


def test_scan():
    out = v.scan({"day": 4, "packages": [{"package": "zlib", "version": "1.0.0"},
                                         {"package": "abc", "version": "2.0.0"}]})
    assert out == {"day": 4, "packages": [{"package": "abc", "version": "2.0.0"},
                                          {"package": "zlib", "version": "1.0.0"}]}
    assert v.scan({"day": 4, "packages": []}) == {"day": 4, "packages": []}


@pytest.mark.parametrize("body", [
    {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"},
                            {"package": "libz", "version": "1.1.0"}]},
    {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"},
                            {"package": "libz", "version": "1.0.0"}]},
    {"day": 4, "packages": [{"package": "libz"}]},
    {"day": 4, "packages": [{"package": "libz", "version": "1.0.0", "x": 1}]},
    {"day": 4, "packages": [{"package": "libz", "version": "1.0"}]},
    {"day": 4, "packages": ["libz"]},
    {"day": 4, "packages": {}},
    {"day": 4, "packages": None},
    {"day": 4},
    {"packages": []},
])
def test_scan_invalid(body):
    refused(v.scan, body)


def test_change():
    assert v.change({"day": 1, "criticality": 5}) == {"day": 1, "criticality": 5}
    assert v.change({"day": 1, "windows": [6]}) == {"day": 1, "windows": [6]}
    both = {"day": 1, "criticality": 1, "windows": [0, 6]}
    assert v.change(both) == both


@pytest.mark.parametrize("body", [
    {"day": 1},
    {"criticality": 2},
    {"day": 1, "criticality": None},
    {"day": 1, "criticality": 0},
    {"day": 1, "windows": [1, 1]},
    {"day": 1, "windows": []},
    {"day": 1, "criticality": 2, "team_id": "t1"},
])
def test_change_invalid(body):
    refused(v.change, body)


def test_plan():
    assert v.plan({"day": 7, "slots": 0}) == {"day": 7, "slots": 0}
    assert v.plan({"day": 7, "slots": 1000})["slots"] == 1000
    for bad in ({"day": 7, "slots": 1001}, {"day": 7, "slots": -1}, {"day": 7, "slots": 1.5},
                {"day": 7}, {"slots": 1}, {"day": 7, "slots": 1, "x": 0}):
        refused(v.plan, bad)


# --- exposures query (R-7) --------------------------------------------------


def test_exposures_query():
    assert v.exposures_query({}) == {"deployment_id": None, "limit": 100, "after": None}
    out = v.exposures_query({"limit": ["500"], "after": ["d1/A1"], "deployment_id": ["d1"]})
    assert out == {"deployment_id": "d1", "limit": 500, "after": ("d1", "A1")}
    assert v.exposures_query({"limit": ["1"]})["limit"] == 1
    assert v.exposures_query({"deployment_id": ["no such/id"]})["deployment_id"] == "no such/id"


@pytest.mark.parametrize("params", [
    {"limit": ["0"]}, {"limit": ["501"]}, {"limit": ["x"]}, {"limit": ["-1"]}, {"limit": [""]},
    {"limit": ["1.0"]}, {"limit": [" 5"]}, {"limit": ["99999999999"]},
    {"after": ["d1"]}, {"after": ["d1/A1/x"]}, {"after": ["/A1"]}, {"after": ["d1/"]},
    {"after": ["d 1/A1"]}, {"after": [""]},
    {"limit": ["5", "6"]}, {"deployment_id": ["d1", "d2"]}, {"limit": []},
    {"page": ["2"]},
])
def test_exposures_query_invalid(params):
    with pytest.raises(ValidationError):
        v.exposures_query(params)
