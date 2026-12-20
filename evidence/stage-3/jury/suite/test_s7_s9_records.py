"""§7 advisories, §8 deployments and scans, §9 exposures."""
import pytest

from conftest import FEED, OPS, SCAN, T1, T2, err, std_doc

OPEN = [{"introduced": None, "fixed": None}]


# --- §7 advisories ----------------------------------------------------------------------

def test_s7_advisory_created_201_shape(fleet):
    r = fleet.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=75, likelihood=120,
                       day=3)
    assert r.status == 201, r
    assert r.json == {"advisory": {"advisory_id": "A1", "ecosystem": "plain", "package": "libz",
                                   "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                                   "severity": 75, "likelihood": 120,
                                   "published_day": 3, "exploited_day": None}}, r
    g = fleet.get("/advisories/A1", token=OPS)
    assert g.status == 200 and g.json == r.json, g


def test_s7_advisory_package_need_not_be_released(fleet):
    assert fleet.advisory("A1", "never-released", OPEN).status == 201


def test_s7_advisory_ranges_kept_in_order(fleet):
    rng = [{"introduced": "2.0.0", "fixed": "2.1.0"}, {"introduced": None, "fixed": "1.0.0"},
           {"introduced": "3.0.0", "fixed": None}]
    r = fleet.advisory("A1", "libz", rng)
    assert r.json["advisory"]["ranges"] == rng, r


def test_s7_duplicate_advisory_is_409(fleet):
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    err(fleet.advisory("A1", "other", OPEN, day=1), 409, "already_exists")


@pytest.mark.parametrize("field,value", [("severity", -1), ("severity", 101), ("severity", "50"),
                                         ("likelihood", -1), ("likelihood", 1001), ("likelihood", 1.5),
                                         ("ranges", []), ("ranges", OPEN * 11), ("ranges", None),
                                         ("ranges", OPEN[0])])
def test_s7_advisory_out_of_range_is_422(fleet, field, value):
    body = {"advisory_id": "A1", "package": "libz", "ranges": OPEN, "severity": 50, "likelihood": 10, "day": 0}
    body[field] = value
    err(fleet.post("/advisories", body, token=FEED), 422, "validation_failed")


@pytest.mark.parametrize("missing", ["advisory_id", "package", "ranges", "severity", "likelihood", "day"])
def test_s7_advisory_missing_field_is_422(fleet, missing):
    body = {"advisory_id": "A1", "package": "libz", "ranges": OPEN, "severity": 50, "likelihood": 10, "day": 0}
    del body[missing]
    err(fleet.post("/advisories", body, token=FEED), 422, "validation_failed")


@pytest.mark.parametrize("sev,lik", [(0, 0), (100, 1000)])
def test_s7_advisory_limits_inclusive(fleet, sev, lik):
    assert fleet.advisory("A1", "libz", OPEN, severity=sev, likelihood=lik).status == 201


def test_s7_ten_ranges_accepted(fleet):
    rng = [{"introduced": f"{i}.0.0", "fixed": f"{i}.1.0"} for i in range(10)]
    assert fleet.advisory("A1", "libz", rng).status == 201


def test_s7_exploited_200_then_409(fleet):
    a = fleet.advisory("A1", "libz", OPEN, severity=75, likelihood=120, day=3).json["advisory"]
    r = fleet.exploited("A1", 9)
    assert r.status == 200 and r.json == {"advisory": {**a, "exploited_day": 9}}, r
    err(fleet.exploited("A1", 10), 409, "already_exploited")
    assert fleet.get("/advisories/A1", token=OPS).json["advisory"]["exploited_day"] == 9


def test_s7_exploited_unknown_advisory_is_404(fleet):
    err(fleet.exploited("A404", 0), 404, "not_found")


# --- §8 deployments and scans -----------------------------------------------------------

def test_s8_deployment_record_before_scan(fleet):
    r = fleet.deployment("d1")
    assert r.status == 200 and r.json == {"deployment": {"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                                                         "windows": [0, 3], "packages": [],
                                                         "last_scan_day": None}}, r
    assert fleet.deployment("d1", token=T1).json == r.json


def test_s8_scan_200_and_record(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    r = fleet.scan("d1", [("libz", "1.0.0")], day=4)
    want = {"deployment": {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3],
                           "packages": [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}], "last_scan_day": 4}}
    assert r.status == 200 and r.json == want, r
    assert fleet.deployment("d1").json == want


def test_s8_scan_replaces_everything(fleet):
    for p, v in (("a", "1.0.0"), ("b", "1.0.0"), ("c", "2.0.0")):
        assert fleet.release(p, v).status == 201
    assert fleet.scan("d1", [("a", "1.0.0"), ("b", "1.0.0")], day=1).status == 200
    r = fleet.scan("d1", [("c", "2.0.0")], day=2)
    assert r.json["deployment"]["packages"] == [{"ecosystem": "plain", "package": "c", "version": "2.0.0"}], r
    r = fleet.scan("d1", [], day=3)
    assert r.json["deployment"]["packages"] == [] and r.json["deployment"]["last_scan_day"] == 3, r


def test_s8_scan_packages_in_package_order(fleet):
    for p in ("zeta", "alpha", "mid", "alpha-2"):
        assert fleet.release(p, "1.0.0").status == 201
    r = fleet.scan("d1", [("zeta", "1.0.0"), ("alpha", "1.0.0"), ("mid", "1.0.0"), ("alpha-2", "1.0.0")], day=0)
    assert [p["package"] for p in r.json["deployment"]["packages"]] == ["alpha", "alpha-2", "mid", "zeta"], r


def test_s8_package_listed_twice_is_422(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.release("libz", "2.0.0").status == 201
    err(fleet.scan("d1", [("libz", "1.0.0"), ("libz", "2.0.0")], day=0), 422, "validation_failed")
    err(fleet.scan("d1", [("libz", "1.0.0"), ("libz", "1.0.0")], day=0), 422, "validation_failed")


def test_s8_unreleased_version_is_409_and_changes_nothing(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    err(fleet.scan("d1", [("libz", "1.0.1")], day=2), 409, "unknown_release")
    err(fleet.scan("d1", [("libz", "1.0.0"), ("nopkg", "1.0.0")], day=2), 409, "unknown_release")
    d = fleet.deployment("d1").json["deployment"]
    assert d["packages"] == [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}] and d["last_scan_day"] == 1, d


@pytest.mark.parametrize("body", [{"day": 0}, {"packages": []}, {"day": 0, "packages": None},
                                  {"day": 0, "packages": [{"package": "libz"}]},
                                  {"day": 0, "packages": [{"version": "1.0.0"}]},
                                  {"day": 0, "packages": ["libz"]}])
def test_s8_scan_invalid_body_is_422(fleet, body):
    assert fleet.release("libz", "1.0.0").status == 201
    err(fleet.post("/deployments/d1/scans", body, token=SCAN), 422, "validation_failed")


def test_s8_change_updates_record(fleet):
    r = fleet.change("d1", 20, criticality=5, windows=[1, 4])
    assert r.status == 200, r
    d = r.json["deployment"]
    assert d["criticality"] == 5 and sorted(d["windows"]) == [1, 4], r
    g = fleet.deployment("d1").json["deployment"]
    assert g["criticality"] == 5 and sorted(g["windows"]) == [1, 4]
    r = fleet.change("d1", 21, criticality=2)
    assert r.json["deployment"]["criticality"] == 2 and sorted(r.json["deployment"]["windows"]) == [1, 4], r
    r = fleet.change("d1", 22, windows=[6])
    assert r.json["deployment"]["criticality"] == 2 and r.json["deployment"]["windows"] == [6], r


@pytest.mark.parametrize("fields", [{}, {"criticality": 0}, {"criticality": 6}, {"criticality": "3"},
                                    {"windows": []}, {"windows": [7]}, {"windows": [2, 2]},
                                    {"windows": [-1]}, {"windows": 3}, {"criticality": None},
                                    {"team_id": "t2"}])
def test_s8_change_invalid_is_422(fleet, fields):
    err(fleet.change("d1", 0, **fields), 422, "validation_failed")
    d = fleet.deployment("d1").json["deployment"]
    assert d["criticality"] == 3 and d["windows"] == [0, 3] and d["team_id"] == "t1"


def test_s8_change_new_windows_used_by_later_plans(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.change("d1", 1, windows=[2]).status == 200
    # day 3 was in the old windows, not the new
    assert fleet.plan(3, 5).json["plan"]["upgrades"] == []
    assert fleet.plan(9, 5).json["plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz",
                                                          "version": "2.0.0"}]


# --- §9 exposures -----------------------------------------------------------------------

@pytest.mark.parametrize("sev,add", [(100, 7), (90, 7), (89, 30), (70, 30), (69, 90), (40, 90), (39, 180),
                                     (0, 180)])
def test_s9_fix_by_from_severity(fleet, sev, add):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN, severity=sev, day=2).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=4).status == 200
    ex = fleet.all_exposures()
    assert ex == [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "plain", "package": "libz", "version": "1.0.0",
                   "opened_day": 4, "fix_by": 4 + add, "exploited": False, "overdue": False, "via": ["libz"]}], ex


def test_s9_exposure_opens_on_publication(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert fleet.all_exposures() == []
    assert fleet.advisory("A1", "libz", OPEN, severity=75, day=6).status == 201
    ex = fleet.all_exposures()
    assert ex == [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "plain", "package": "libz", "version": "1.0.0",
                   "opened_day": 6, "fix_by": 36, "exploited": False, "overdue": False, "via": ["libz"]}], ex


def test_s9_exposure_only_for_the_advisory_package(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.release("libq", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.scan("d1", [("libq", "1.0.0")], day=0).status == 200
    assert fleet.all_exposures() == []


def test_s9_exposure_closes_and_reopens_as_new(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert fleet.all_exposures()[0]["opened_day"] == 1
    assert fleet.scan("d1", [("libz", "2.0.0")], day=3).status == 200
    assert fleet.all_exposures() == []
    assert fleet.scan("d1", [("libz", "1.0.0")], day=5).status == 200
    ex = fleet.all_exposures()
    assert [(e["opened_day"], e["fix_by"]) for e in ex] == [(5, 12)], ex
    # removing the package also closes it
    assert fleet.scan("d1", [], day=6).status == 200
    assert fleet.all_exposures() == []


def test_s9_exposure_continues_across_vulnerable_versions(fleet):
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=75).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert fleet.scan("d1", [("libz", "1.1.0")], day=4).status == 200
    assert fleet.scan("d1", [("libz", "1.1.0")], day=8).status == 200
    ex = fleet.all_exposures()
    assert len(ex) == 1 and ex[0]["opened_day"] == 1 and ex[0]["fix_by"] == 31 and ex[0]["version"] == "1.1.0", ex


def test_s9_exploited_flag(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.all_exposures()[0]["exploited"] is False
    assert fleet.exploited("A1", 2).status == 200
    assert fleet.all_exposures()[0]["exploited"] is True


def test_s9_overdue_after_fix_by(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN, severity=95).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=3).status == 200     # fix_by 10
    assert fleet.release("other", "1.0.0", day=10).status == 201
    assert fleet.all_exposures()[0]["overdue"] is False
    assert fleet.release("other", "1.0.1", day=11).status == 201
    assert fleet.all_exposures()[0]["overdue"] is True


def test_s9_change_does_not_move_fix_by(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN, severity=75).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=2).status == 200
    assert fleet.change("d1", 5, criticality=1, windows=[5]).status == 200
    ex = fleet.all_exposures()
    assert ex[0]["opened_day"] == 2 and ex[0]["fix_by"] == 32, ex


def test_s9_team_sees_only_own(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    for d in ("d1", "d2", "d3"):
        assert fleet.scan(d, [("libz", "1.0.0")], day=0).status == 200
    assert [e["deployment_id"] for e in fleet.all_exposures(token=T1)] == ["d1", "d2"]
    assert [e["deployment_id"] for e in fleet.all_exposures(token=T2)] == ["d3"]
    assert [e["deployment_id"] for e in fleet.all_exposures(token=OPS)] == ["d1", "d2", "d3"]
    assert [e["deployment_id"] for e in fleet.all_exposures(token=OPS, deployment_id="d2")] == ["d2"]
    assert [e["deployment_id"] for e in fleet.all_exposures(token=T1, deployment_id="d2")] == ["d2"]
    err(fleet.exposures(token=OPS, deployment_id="nope"), 404, "not_found")


def test_s9_pagination_limit_after_has_more(api):
    deps = [{"deployment_id": f"p{i:02d}", "team_id": "t1", "criticality": 1, "windows": [0]} for i in range(7)]
    api.reset(std_doc(extra_deployments=deps))
    assert api.release("libz", "1.0.0").status == 201
    for a in ("A1", "A2", "A3"):
        assert api.advisory(a, "libz", OPEN).status == 201
    for d in deps:
        assert api.scan(d["deployment_id"], [("libz", "1.0.0")], day=0).status == 200
    full = api.exposures(limit=500).json
    assert full["has_more"] is False and len(full["exposures"]) == 21
    default = api.exposures().json
    assert default["has_more"] is False and default["exposures"] == full["exposures"]
    keys = [(e["deployment_id"], e["advisory_id"]) for e in full["exposures"]]
    assert keys == sorted(keys)
    p1 = api.exposures(limit=5).json
    assert p1["has_more"] is True and p1["exposures"] == full["exposures"][:5]
    p2 = api.exposures(limit=5, after="p01/A2").json
    assert p2["exposures"] == full["exposures"][5:10] and p2["has_more"] is True
    last = api.exposures(limit=6, after="p05/A2").json
    assert last["exposures"] == full["exposures"][17:21] and last["has_more"] is False
    edge = api.exposures(limit=4, after="p05/A2").json
    assert edge["exposures"] == full["exposures"][17:21] and edge["has_more"] is False
    exact = api.exposures(limit=21).json
    assert exact["has_more"] is False and len(exact["exposures"]) == 21
    # after a key that does not exist continues at its sort position
    gap = api.exposures(limit=3, after="p03/A0").json
    assert gap["exposures"] == full["exposures"][9:12]
    gap = api.exposures(limit=500, after="p03/A9").json
    assert gap["exposures"] == full["exposures"][12:]
    assert api.exposures(after="zzz/zzz").json == {"exposures": [], "has_more": False}


def test_s9_default_limit_is_100(api):
    deps = [{"deployment_id": f"q{i:03d}", "team_id": "t1", "criticality": 1, "windows": [0]} for i in range(101)]
    api.reset(std_doc(extra_deployments=deps))
    assert api.release("libz", "1.0.0").status == 201
    assert api.advisory("A1", "libz", OPEN).status == 201
    for d in deps:
        assert api.scan(d["deployment_id"], [("libz", "1.0.0")], day=0).status == 200
    r = api.exposures().json
    assert len(r["exposures"]) == 100 and r["has_more"] is True
    r = api.exposures(after=f"q099/A1").json
    assert [e["deployment_id"] for e in r["exposures"]] == ["q100"] and r["has_more"] is False


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"limit": "x"}, {"limit": -1},
                                    {"after": "noslash"}, {"after": "a/b/c"}, {"after": "/b"}, {"after": "a/"},
                                    {"after": "a b/c"}, {"after": ""}])
def test_s9_bad_query_is_422(fleet, params):
    err(fleet.exposures(**params), 422, "validation_failed")


@pytest.mark.parametrize("limit", [1, 500])
def test_s9_limit_bounds_accepted(fleet, limit):
    assert fleet.exposures(limit=limit).status == 200
