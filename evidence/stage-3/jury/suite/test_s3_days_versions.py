"""§3 days, versions, ranges, names; §6 releases."""
import pytest

from conftest import FEED, OPS, SCAN, err, std_doc

OPEN = [{"introduced": None, "fixed": None}]


# --- days -------------------------------------------------------------------------------

def test_s3_stale_day_is_409_and_changes_nothing(fleet):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    err(fleet.release("libz", "2.0.0", day=4), 409, "stale_time")
    # 2.0.0 was not released: releasing it now succeeds
    assert fleet.release("libz", "2.0.0", day=5).status == 201


def test_s3_equal_day_is_accepted(fleet):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    assert fleet.release("libz", "1.0.1", day=5).status == 201


def test_s3_highest_day_rises_only_with_2xx(fleet):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    # refusals at higher days do not raise it
    err(fleet.release("libz", "1.0.0", day=20), 409, "already_released")
    err(fleet.scan("d1", [("libz", "7.7.7")], day=21), 409, "unknown_release")
    err(fleet.post("/releases", {"package": "BAD", "version": "1.0.0", "day": 22}, token=FEED),
        422, "validation_failed")
    err(fleet.post("/advisories/none/exploited", {"day": 23}, token=FEED), 404, "not_found")
    err(fleet.post("/plans", {"day": 24, "slots": 1}, token=FEED), 403, "forbidden")
    err(fleet.post("/plans", {"day": 25, "slots": 1}, token="bogus"), 401, "unauthenticated")
    assert fleet.summary().json["day"] == 5
    assert fleet.release("libz", "1.0.1", day=6).status == 201
    assert fleet.summary().json["day"] == 6


@pytest.mark.parametrize("kind", ["release", "advisory", "exploited", "scan", "change", "plan", "tokens"])
def test_s3_every_state_change_is_checked_for_stale_time(fleet, kind):
    assert fleet.release("libz", "1.0.0", day=0).status == 201
    assert fleet.advisory("A1", "libz", OPEN, day=0).status == 201
    assert fleet.release("libz", "1.0.1", day=10).status == 201
    if kind == "release":
        r = fleet.release("libz", "3.0.0", day=9)
    elif kind == "advisory":
        r = fleet.advisory("A2", "libz", OPEN, day=9)
    elif kind == "exploited":
        r = fleet.exploited("A1", 9)
    elif kind == "scan":
        r = fleet.scan("d1", [("libz", "1.0.0")], day=9)
    elif kind == "change":
        r = fleet.change("d1", 9, criticality=5)
    elif kind == "plan":
        r = fleet.plan(9, 1)
    else:
        r = fleet.post("/tokens", {"team_id": "t1", "token": "brand-new", "day": 9}, token=OPS)
    err(r, 409, "stale_time")
    # nothing changed
    assert fleet.get("/advisories/A1", token=OPS).json["advisory"]["exploited_day"] is None
    d = fleet.deployment("d1").json["deployment"]
    assert d["packages"] == [] and d["criticality"] == 3 and d["last_scan_day"] is None
    assert fleet.deployment("d1", token="tok-team-t1").status == 200
    err(fleet.get("/advisories/A2", token=OPS), 404, "not_found")
    assert fleet.release("libz", "3.0.0", day=10).status == 201
    assert fleet.plan(10, 1).status == 201


def test_s3_day_from_request_not_clock(fleet):
    assert fleet.release("libz", "1.0.0", day=0).status == 201
    assert fleet.summary().json["day"] == 0
    assert fleet.release("libz", "1.0.1", day=100000).status == 201
    assert fleet.summary().json["day"] == 100000


def test_s3_windows_use_day_mod_7(fleet):
    # d1 windows [0,3], d2 windows [1]; both run a vulnerable libz
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.scan("d2", [("libz", "1.0.0")], day=0).status == 200
    p = fleet.plan(14, 10).json["plan"]           # 14 mod 7 = 0 -> d1 only
    assert {u["deployment_id"] for u in p["upgrades"]} == {"d1"}, p
    p = fleet.plan(15, 10).json["plan"]           # 1 -> d2 only
    assert {u["deployment_id"] for u in p["upgrades"]} == {"d2"}, p
    p = fleet.plan(16, 10).json["plan"]           # 2 -> nobody
    assert p["upgrades"] == [], p
    p = fleet.plan(17, 10).json["plan"]           # 3 -> d1
    assert {u["deployment_id"] for u in p["upgrades"]} == {"d1"}, p


# --- versions ---------------------------------------------------------------------------

BAD_VERSIONS = ["1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "v1.2.3", "1.2.3-beta", " 1.2.3", "1.2.3 ",
                "1234567890.0.0", "0.0.1234567890", "-1.2.3", "1..3", "", "a.b.c", "1.2.3\n", "+1.2.3",
                "\uff11.2.3", "1.2.\u0663", "1.2.x", "1.2.3.", ".1.2.3", "00.0.0", "1_0.0.0", "1e3.0.0"]


@pytest.mark.parametrize("v", BAD_VERSIONS)
def test_s3_invalid_version_in_release_is_422(fleet, v):
    err(fleet.release("libz", v), 422, "validation_failed")


@pytest.mark.parametrize("v", [1, 1.2, None, ["1", "2", "3"]])
def test_s3_non_string_version_is_422(fleet, v):
    err(fleet.post("/releases", {"package": "libz", "version": v, "day": 0}, token=FEED), 422, "validation_failed")


@pytest.mark.parametrize("v", ["0.0.0", "999999999.999999999.999999999", "10.0.0", "0.10.100"])
def test_s3_valid_version_accepted(fleet, v):
    r = fleet.release("libz", v)
    assert r.status == 201, r
    assert r.json == {"release": {"ecosystem": "plain", "package": "libz", "version": v, "day": 0, "requires": []}}


@pytest.mark.parametrize("v", ["1.2", "01.0.0", "1.0.0-rc1"])
def test_s3_invalid_version_in_scan_and_range_is_422(fleet, v):
    err(fleet.scan("d1", [("libz", v)], day=0), 422, "validation_failed")
    err(fleet.advisory("A1", "libz", [{"introduced": v, "fixed": None}]), 422, "validation_failed")
    err(fleet.advisory("A1", "libz", [{"introduced": None, "fixed": v}]), 422, "validation_failed")


@pytest.mark.parametrize("low,high", [("1.9.0", "1.10.0"), ("1.2.9", "1.2.10"), ("9.0.0", "10.0.0"),
                                      ("99999999.0.0", "100000000.0.0"), ("0.0.9", "0.1.0")])
def test_s3_versions_compare_numerically(fleet, low, high):
    for v in (low, high):
        assert fleet.release("libz", v).status == 201
    # range [low, high): low is inside, high is not
    assert fleet.advisory("A1", "libz", [{"introduced": low, "fixed": high}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", low)], day=0).status == 200
    assert fleet.scan("d3", [("libz", high)], day=0).status == 200
    ex = fleet.all_exposures()
    assert [(e["deployment_id"], e["version"]) for e in ex] == [("d1", low)], ex
    # the plan upgrades d1 to the newer version
    p = fleet.plan(0, 5).json["plan"]
    assert p["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": high}], p


# --- ranges -----------------------------------------------------------------------------

def test_s3_range_bounds_introduced_inclusive_fixed_exclusive(fleet):
    for v in ("0.9.0", "1.0.0", "1.5.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}]).status == 201
    expect = {"0.9.0": False, "1.0.0": True, "1.5.0": True, "2.0.0": False}
    for v, inside in expect.items():
        assert fleet.scan("d1", [("libz", v)], day=0).status == 200
        got = [e for e in fleet.all_exposures() if e["deployment_id"] == "d1"]
        assert bool(got) == inside, (v, got)


def test_s3_range_null_bounds(fleet):
    for v in ("0.0.0", "5.0.0", "999999999.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "5.0.0"}]).status == 201
    assert fleet.advisory("A2", "libz", [{"introduced": "5.0.0", "fixed": None}]).status == 201
    assert fleet.advisory("A3", "libz", [{"introduced": None, "fixed": None}]).status == 201
    for v, want in (("0.0.0", {"A1", "A3"}), ("5.0.0", {"A2", "A3"}), ("999999999.0.0", {"A2", "A3"})):
        assert fleet.scan("d1", [("libz", v)], day=0).status == 200
        got = {e["advisory_id"] for e in fleet.all_exposures()}
        assert got == want, (v, got)


def test_s3_version_in_any_of_several_ranges(fleet):
    for v in ("1.0.0", "1.1.0", "2.0.0", "2.1.0", "3.0.0"):
        assert fleet.release("libz", v).status == 201
    rng = [{"introduced": "1.0.0", "fixed": "1.1.0"}, {"introduced": "2.0.0", "fixed": "2.1.0"}]
    assert fleet.advisory("A1", "libz", rng).status == 201
    for v, inside in (("1.0.0", True), ("1.1.0", False), ("2.0.0", True), ("2.1.0", False), ("3.0.0", False)):
        assert fleet.scan("d1", [("libz", v)], day=0).status == 200
        assert bool(fleet.all_exposures()) == inside, v


@pytest.mark.parametrize("rng", [
    {"introduced": "2.0.0", "fixed": "1.0.0"},
    {"introduced": "1.0.0", "fixed": "1.0.0"},
    {"introduced": "1.10.0", "fixed": "1.9.0"},
    {"introduced": None},
    {"fixed": None},
    {},
    {"introduced": None, "fixed": None, "extra": None},
    {"introduced": 1, "fixed": None},
])
def test_s3_invalid_range_is_422(fleet, rng):
    err(fleet.advisory("A1", "libz", [rng]), 422, "validation_failed")


def test_s3_range_introduced_older_than_fixed_numerically_is_valid(fleet):
    assert fleet.advisory("A1", "libz", [{"introduced": "1.9.0", "fixed": "1.10.0"}]).status == 201


# --- names ------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["Libz", "-libz", "lib_z", "lib.z", "", "a" * 65, "libz\n", "lib z", "lïbz"])
def test_s3_invalid_package_name_is_422(fleet, name):
    err(fleet.release(name, "1.0.0"), 422, "validation_failed")
    err(fleet.advisory("A1", name, OPEN), 422, "validation_failed")


@pytest.mark.parametrize("name", ["a", "0", "a" * 64, "lib-z-", "9lib", "a-b-c"])
def test_s3_valid_package_name_accepted(fleet, name):
    assert fleet.release(name, "1.0.0").status == 201


@pytest.mark.parametrize("aid", ["", "a/b", "a b", "A" * 65, "A1\n", "é", "a#b", "a?b"])
def test_s3_invalid_advisory_id_is_422(fleet, aid):
    err(fleet.advisory(aid, "libz", OPEN), 422, "validation_failed")


@pytest.mark.parametrize("aid", ["A", "A" * 64, "CVE-2024:1_2.x", "a.b", "_", "-", ":"])
def test_s3_valid_advisory_id_accepted(fleet, aid):
    r = fleet.advisory(aid, "libz", OPEN)
    assert r.status == 201, r
    assert fleet.get(f"/advisories/{aid}", token=OPS).json["advisory"]["advisory_id"] == aid


def test_s3_reset_ids_must_match_pattern(api):
    for bad in ("a" * 65, "a b", "x/y"):
        d = std_doc()
        d["deployments"][0]["deployment_id"] = bad
        err(api.post("/_test/reset", d), 422, "validation_failed")


def test_s3_names_order_character_by_character(api):
    ids = ["10", "9", "B", "Z", "_", "a", "a.b", "a-b", "A:1"]
    doc = std_doc(extra_deployments=[{"deployment_id": i, "team_id": "t1", "criticality": 1, "windows": [0]}
                                     for i in ids])
    api.reset(doc)
    assert api.release("libz", "1.0.0").status == 201
    assert api.release("lib-a", "1.0.0").status == 201
    assert api.release("lib1", "1.0.0").status == 201
    assert api.release("liba", "1.0.0").status == 201
    for aid in ("Y", "x", "X-1", "X.1", "X_1"):
        assert api.advisory(aid, "libz", OPEN).status == 201
    for i in ids:
        assert api.scan(i, [("libz", "1.0.0")], day=0).status == 200
    ex = api.all_exposures()
    keys = [(e["deployment_id"], e["advisory_id"]) for e in ex]
    want = sorted(((i, a) for i in ids for a in ("Y", "x", "X-1", "X.1", "X_1")),
                  key=lambda t: (t[0].encode(), t[1].encode()))
    assert keys == want, keys
    assert api.scan("d1", [("liba", "1.0.0"), ("libz", "1.0.0"), ("lib1", "1.0.0"), ("lib-a", "1.0.0")],
                    day=0).status == 200
    pk = [p["package"] for p in api.deployment("d1").json["deployment"]["packages"]]
    assert pk == ["lib-a", "lib1", "liba", "libz"], pk


# --- §6 releases ------------------------------------------------------------------------

def test_s6_release_created_201(fleet):
    r = fleet.release("libz", "1.2.0", day=0)
    assert r.status == 201 and r.json == {"release": {"ecosystem": "plain", "package": "libz", "version": "1.2.0", "day": 0, "requires": []}}, r


def test_s6_release_records_its_day(fleet):
    r = fleet.release("libz", "1.2.0", day=7)
    assert r.json == {"release": {"ecosystem": "plain", "package": "libz", "version": "1.2.0", "day": 7, "requires": []}}, r


def test_s6_duplicate_release_is_409(fleet):
    assert fleet.release("libz", "1.2.0").status == 201
    err(fleet.release("libz", "1.2.0", day=1), 409, "already_released")
    assert fleet.release("libz", "1.2.1", day=1).status == 201
    assert fleet.release("other", "1.2.0", day=1).status == 201


@pytest.mark.parametrize("body", [{"version": "1.0.0", "day": 0}, {"package": "libz", "day": 0},
                                  {"package": 5, "version": "1.0.0", "day": 0}])
def test_s6_release_missing_or_wrong_field_is_422(fleet, body):
    err(fleet.post("/releases", body, token=FEED), 422, "validation_failed")
