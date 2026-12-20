"""§4 runtime contract, §5 callers, error order."""
import copy

import pytest

from conftest import FEED, OPS, SCAN, T1, T2, err, std_doc


def test_s4_health_returns_200(api):
    assert api.get("/health").status == 200


def test_s4_reset_returns_204_and_day_zero(api):
    api.reset(std_doc())
    r = api.release("libz", "1.0.0", day=0)
    assert r.status == 201, r
    s = api.summary()
    assert s.status == 200 and s.json["day"] == 0, s


def test_s4_reset_clears_releases_advisories_scans_plans(api):
    api.reset(std_doc())
    assert api.release("libz", "1.0.0", day=5).status == 201
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=5).status == 201
    assert api.scan("d1", [("libz", "1.0.0")], day=5).status == 200
    assert api.plan(5, 3).status == 201
    api.reset(std_doc())
    assert api.summary().json["day"] == 0
    assert api.release("libz", "1.0.0", day=0).status == 201
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0).status == 201
    d = api.deployment("d1")
    assert d.json["deployment"]["packages"] == [] and d.json["deployment"]["last_scan_day"] is None, d
    assert api.plan(5, 3).status == 201
    assert api.all_exposures() == []


def _bad_reset_docs():
    base = std_doc()
    docs = {}
    d = copy.deepcopy(base); d["teams"][1]["team_id"] = "t1"; docs["dup_team_id"] = d
    d = copy.deepcopy(base); d["teams"][1]["token"] = d["teams"][0]["token"]; docs["dup_team_token"] = d
    d = copy.deepcopy(base); d["feed_token"] = d["ops_token"]; docs["dup_feed_ops_token"] = d
    d = copy.deepcopy(base); d["scanner_token"] = T1; docs["dup_scanner_team_token"] = d
    d = copy.deepcopy(base); d["deployments"][1]["deployment_id"] = "d1"; docs["dup_deployment_id"] = d
    d = copy.deepcopy(base); d["deployments"][0]["criticality"] = 0; docs["criticality_0"] = d
    d = copy.deepcopy(base); d["deployments"][0]["criticality"] = 6; docs["criticality_6"] = d
    d = copy.deepcopy(base); d["deployments"][0]["criticality"] = "3"; docs["criticality_string"] = d
    d = copy.deepcopy(base); d["deployments"][0]["windows"] = []; docs["windows_empty"] = d
    d = copy.deepcopy(base); d["deployments"][0]["windows"] = [1, 1]; docs["windows_dup"] = d
    d = copy.deepcopy(base); d["deployments"][0]["windows"] = [7]; docs["windows_7"] = d
    d = copy.deepcopy(base); d["deployments"][0]["windows"] = [-1]; docs["windows_neg"] = d
    d = copy.deepcopy(base); d["deployments"][0]["team_id"] = "t9"; docs["unknown_team"] = d
    d = copy.deepcopy(base); d["teams"][0]["token"] = ""; docs["empty_token"] = d
    d = copy.deepcopy(base); d["feed_token"] = ""; docs["empty_feed_token"] = d
    d = copy.deepcopy(base); del d["feed_token"]; docs["missing_feed_token"] = d
    d = copy.deepcopy(base); del d["deployments"]; docs["missing_deployments"] = d
    d = copy.deepcopy(base); d["extra"] = 1; docs["unknown_top_field"] = d
    d = copy.deepcopy(base); d["teams"][0]["extra"] = 1; docs["unknown_team_field"] = d
    d = copy.deepcopy(base); d["deployments"][0]["extra"] = 1; docs["unknown_deployment_field"] = d
    d = copy.deepcopy(base); d["teams"][0]["team_id"] = "bad/id"; docs["bad_team_id"] = d
    d = copy.deepcopy(base); d["deployments"][0]["deployment_id"] = ""; docs["empty_deployment_id"] = d
    d = copy.deepcopy(base); d["teams"] = {}; docs["teams_not_list"] = d
    return docs


@pytest.mark.parametrize("name", sorted(_bad_reset_docs()))
def test_s4_reset_invalid_body_is_422_and_changes_nothing(api, name):
    api.reset(std_doc())
    assert api.release("keep", "1.0.0", day=3).status == 201
    r = api.post("/_test/reset", _bad_reset_docs()[name])
    err(r, 422, "validation_failed")
    # nothing changed: the release still exists and the day is still 3
    err(api.release("keep", "1.0.0", day=3), 409, "already_released")
    assert api.summary().json["day"] == 3


def test_s4_reset_malformed_json_is_422(api):
    api.reset(std_doc())
    r = api.post("/_test/reset", raw=b"{not json")
    err(r, 422, "validation_failed")


def test_s4_error_envelope_on_404(fleet):
    r = fleet.deployment("nope")
    err(r, 404, "not_found")


@pytest.mark.parametrize("path,body,token", [
    ("/releases", {"package": "libz", "version": "1.0.0", "day": 0, "x": 1}, FEED),
    ("/advisories", {"advisory_id": "A", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
                     "severity": 1, "likelihood": 1, "day": 0, "x": 1}, FEED),
    ("/advisories", {"advisory_id": "A", "package": "libz",
                     "ranges": [{"introduced": None, "fixed": None, "x": 1}],
                     "severity": 1, "likelihood": 1, "day": 0}, FEED),
    ("/deployments/d1/scans", {"day": 0, "packages": [], "x": 1}, SCAN),
    ("/plans", {"day": 0, "slots": 1, "x": 1}, OPS),
    ("/deployments/d1/changes", {"day": 0, "criticality": 2, "x": 1}, OPS),
    ("/tokens", {"team_id": "t1", "token": "new-tok", "day": 0, "x": 1}, OPS),
])
def test_s4_unknown_field_is_422(fleet, path, body, token):
    err(fleet.post(path, body, token=token), 422, "validation_failed")


def test_s4_unknown_field_in_scan_package_is_422(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    r = fleet.scan("d1", [{"package": "libz", "version": "1.0.0", "x": 1}], day=0)
    err(r, 422, "validation_failed")


def test_s4_unknown_field_in_exploited_is_422(fleet):
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": None}]).status == 201
    err(fleet.post("/advisories/A1/exploited", {"day": 0, "x": 1}, token=FEED), 422, "validation_failed")


@pytest.mark.parametrize("raw", [b"{", b"[]", b"null", b"\"x\"", b"", b"{\"day\": 0,}"])
def test_s4_malformed_body_is_422(fleet, raw):
    err(fleet.post("/releases", raw=raw, token=FEED), 422, "validation_failed")


@pytest.mark.parametrize("day", ["1", -1, 1.5, True, None, [1]])
def test_s4_wrong_type_or_range_day_is_422(fleet, day):
    err(fleet.post("/releases", {"package": "libz", "version": "1.0.0", "day": day}, token=FEED),
        422, "validation_failed")


def test_s4_missing_day_is_422(fleet):
    err(fleet.post("/releases", {"package": "libz", "version": "1.0.0"}, token=FEED), 422, "validation_failed")


# --- §5 callers ---------------------------------------------------------------------

PROTECTED = [
    ("POST", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}),
    ("POST", "/advisories", {"advisory_id": "A9", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}], "severity": 1,
                             "likelihood": 1, "day": 0}),
    ("POST", "/advisories/A1/exploited", {"day": 0}),
    ("GET", "/advisories/A1", None),
    ("POST", "/deployments/d1/scans", {"day": 0, "packages": []}),
    ("GET", "/deployments/d1", None),
    ("POST", "/deployments/d1/changes", {"day": 0, "criticality": 2}),
    ("GET", "/exposures", None),
    ("POST", "/plans", {"day": 0, "slots": 1}),
    ("POST", "/tokens", {"team_id": "t1", "token": "fresh-token-x", "day": 0}),
    ("GET", "/summary", None),
]


@pytest.fixture
def fleet_a1(fleet):
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": None}]).status == 201
    return fleet


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_s5_missing_token_is_401(fleet_a1, method, path, body):
    err(fleet_a1.call(method, path, body=body), 401, "unauthenticated")


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_s5_unknown_token_is_401(fleet_a1, method, path, body):
    err(fleet_a1.call(method, path, token="no-such-token", body=body), 401, "unauthenticated")


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_s5_non_bearer_authorization_is_401(fleet_a1, method, path, body):
    r = fleet_a1.call(method, path, body=body, headers={"Authorization": f"Basic {OPS}"})
    err(r, 401, "unauthenticated")


ALLOWED = {
    "feed": {"/releases", "/advisories", "/advisories/A1/exploited"},
    "scanner": {"/deployments/d1/scans"},
    "team": {"/deployments/d1", "/exposures"},
    "ops": {"/advisories/A1", "/deployments/d1", "/deployments/d1/changes", "/exposures", "/plans", "/tokens",
            "/summary"},
}
TOKENS = {"feed": FEED, "scanner": SCAN, "team": T1, "ops": OPS}


@pytest.mark.parametrize("caller", sorted(TOKENS))
@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_s5_caller_not_allowed_is_403(fleet_a1, caller, method, path, body):
    if path in ALLOWED[caller]:
        r = fleet_a1.call(method, path, token=TOKENS[caller], body=body)
        assert r.status in (200, 201), r
    else:
        err(fleet_a1.call(method, path, token=TOKENS[caller], body=body), 403, "forbidden")


def test_s5_health_needs_no_token(api):
    assert api.get("/health").status == 200


def test_s5_other_teams_deployment_is_404_not_403(fleet):
    err(fleet.deployment("d3", token=T1), 404, "not_found")
    err(fleet.deployment("d1", token=T2), 404, "not_found")
    assert fleet.deployment("d3", token=T2).status == 200
    assert fleet.deployment("d1", token=T1).status == 200


def test_s5_other_teams_exposures_filter_is_404(fleet):
    err(fleet.exposures(token=T1, deployment_id="d3"), 404, "not_found")
    err(fleet.exposures(token=T1, deployment_id="zz"), 404, "not_found")
    assert fleet.exposures(token=T1, deployment_id="d1").status == 200


# --- §4 error order -------------------------------------------------------------------

def test_s4_order_token_before_permission(fleet):
    err(fleet.post("/plans", {"day": 0, "slots": "x"}, token="bogus"), 401, "unauthenticated")


def test_s4_order_permission_before_path_id(fleet):
    err(fleet.post("/deployments/nope/scans", {"day": 0, "packages": []}, token=FEED), 403, "forbidden")
    err(fleet.post("/advisories/nope/exploited", {"day": 0}, token=OPS), 403, "forbidden")


def test_s4_order_permission_before_body(fleet):
    err(fleet.post("/plans", {"day": "x"}, token=FEED), 403, "forbidden")
    err(fleet.post("/plans", {"day": 0, "slots": 1}, token=FEED, key=False), 403, "forbidden")


def test_s4_order_path_id_before_body(fleet):
    err(fleet.post("/deployments/nope/scans", {"day": "x"}, token=SCAN), 404, "not_found")
    err(fleet.post("/deployments/nope/changes", {"bad": 1}, token=OPS), 404, "not_found")
    err(fleet.post("/advisories/nope/exploited", {"day": -5}, token=FEED), 404, "not_found")


def test_s4_order_body_before_stale_time(fleet):
    assert fleet.release("libz", "1.0.0", day=10).status == 201
    err(fleet.post("/releases", {"package": "libz", "version": "1.0", "day": 3}, token=FEED),
        422, "validation_failed")
    err(fleet.release("libz", "2.0.0", day=3, key=False), 422, "validation_failed")


def test_s4_order_stale_time_before_state(fleet):
    assert fleet.release("libz", "1.0.0", day=10).status == 201
    err(fleet.release("libz", "1.0.0", day=3), 409, "stale_time")
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=10).status == 201
    err(fleet.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=9), 409, "stale_time")
    err(fleet.scan("d1", [("libz", "9.9.9")], day=9), 409, "stale_time")
    assert fleet.plan(10, 1).status == 201
    err(fleet.plan(9, 1), 409, "stale_time")


def test_s4_unknown_path_id_is_404(fleet):
    err(fleet.deployment("nope"), 404, "not_found")
    err(fleet.get("/advisories/nope", token=OPS), 404, "not_found")
    err(fleet.post("/advisories/nope/exploited", {"day": 0}, token=FEED), 404, "not_found")
    err(fleet.scan("nope", [], day=0), 404, "not_found")
    err(fleet.change("nope", 0, criticality=2), 404, "not_found")
