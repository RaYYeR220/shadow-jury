"""§13 state transfer."""
import copy
import json

import pytest

from conftest import FEED, OPS, SCAN, T1, T2, err, new_key, std_doc

OPEN = [{"introduced": None, "fixed": None}]


def _build(api):
    api.reset(std_doc())
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        assert api.release("libz", v, day=1).status == 201
    assert api.release("libq", "3.0.0", day=1).status == 201
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95, day=2).status == 201
    assert api.advisory("A2", "libq", OPEN, severity=45, day=2).status == 201
    assert api.scan("d1", [("libz", "1.0.0"), ("libq", "3.0.0")], day=3).status == 200
    assert api.scan("d3", [("libz", "1.1.0")], day=3).status == 200
    assert api.exploited("A1", 4).status == 200
    assert api.change("d2", 5, criticality=4, windows=[2, 5]).status == 200
    assert api.post("/tokens", {"team_id": "t1", "token": "t1-new", "day": 6}, token=OPS).status == 200
    keys = {"plan": new_key(), "refusal": new_key(), "release": new_key()}
    plan = api.plan(7, 2, key=keys["plan"])
    assert plan.status == 201
    refusal = api.scan("d2", [("libz", "9.9.9")], day=7, key=keys["refusal"])
    err(refusal, 409, "unknown_release")
    rel = api.release("libz", "2.1.0", day=7, key=keys["release"])
    assert rel.status == 201
    assert api.release("libq", "3.0.1", day=8).status == 201
    return keys, {"plan": plan, "refusal": refusal, "release": rel}


def _snapshot(api, t1_token="t1-new"):
    return {
        "deps": [api.deployment(d).json for d in ("d1", "d2", "d3")],
        "adv": [api.get(f"/advisories/{a}", token=OPS).json for a in ("A1", "A2")],
        "exp": api.all_exposures(),
        "exp_t1": api.all_exposures(token=t1_token),
        "summary": api.summary().json,
    }


def test_s13_export_returns_json(api):
    _build(api)
    r = api.get("/_test/export")
    assert r.status == 200 and r.json is not None, r


def test_s13_import_restores_service(api):
    keys, first = _build(api)
    before = _snapshot(api)
    doc = api.get("/_test/export")
    assert doc.status == 200
    api.reset(std_doc())
    assert api.summary().json["day"] == 0
    r = api.post("/_test/import", raw=doc.text.encode("utf-8"))
    assert r.status == 204, r
    assert _snapshot(api) == before
    # tokens: the new one acts, the old one is unknown
    err(api.deployment("d1", token=T1), 401, "unauthenticated")
    err(api.post("/tokens", {"team_id": "t2", "token": T1, "day": 8}, token=OPS), 409, "token_taken")
    # highest accepted day
    err(api.release("libq", "4.0.0", day=7), 409, "stale_time")
    # plans
    err(api.plan(7, 2), 409, "stale_time")
    # completed responses of §12
    r = api.plan(7, 2, key=keys["plan"])
    assert r.status == 201 and r.json == first["plan"].json
    r = api.scan("d2", [("libz", "9.9.9")], day=7, key=keys["refusal"])
    assert r.status == 409 and r.json == first["refusal"].json
    r = api.release("libz", "2.1.0", day=7, key=keys["release"])
    assert r.status == 201 and r.json == first["release"].json
    err(api.release("libz", "2.1.1", day=8, key=keys["release"]), 409, "idempotency_key_reuse")
    # releases and advisories
    err(api.release("libz", "2.1.0", day=8), 409, "already_released")
    err(api.advisory("A1", "libz", OPEN, day=8), 409, "already_exists")
    err(api.exploited("A1", 8), 409, "already_exploited")
    assert api.plan(8, 2).status == 201
    err(api.plan(8, 2), 409, "already_planned")


def test_s13_import_twice_and_export_roundtrip(api):
    _build(api)
    doc = api.get("/_test/export").text
    assert api.post("/_test/import", raw=doc.encode()).status == 204
    before = _snapshot(api)
    assert api.post("/_test/import", raw=api.get("/_test/export").text.encode()).status == 204
    assert _snapshot(api) == before


def test_s13_exposure_opened_day_survives_import(api):
    _build(api)
    before = api.all_exposures()
    assert any(e["opened_day"] == 3 for e in before)
    doc = api.get("/_test/export").text
    api.reset(std_doc())
    assert api.post("/_test/import", raw=doc.encode()).status == 204
    # later scan keeps the exposure open: opened_day and fix_by unchanged
    assert api.scan("d1", [("libz", "1.1.0"), ("libq", "3.0.0")], day=9).status == 200
    after = {(e["deployment_id"], e["advisory_id"]): (e["opened_day"], e["fix_by"]) for e in api.all_exposures()}
    for e in before:
        if e["deployment_id"] == "d1":
            assert after[(e["deployment_id"], e["advisory_id"])] == (e["opened_day"], e["fix_by"])


def _foreign_docs(exported_text):
    docs = {"empty_object": b"{}", "array": b"[]", "garbage": b"not json", "null": b"null",
            "reset_doc": json.dumps(std_doc()).encode(), "string": b"\"x\""}
    try:
        d = json.loads(exported_text)
    except ValueError:
        return docs
    if isinstance(d, dict) and d:
        k = sorted(d)[0]
        dd = copy.deepcopy(d); del dd[k]; docs["missing_top_key"] = json.dumps(dd).encode()
        dd = copy.deepcopy(d); dd[k] = "tampered-" if not isinstance(d[k], str) else 12345
        docs["wrong_type_top_key"] = json.dumps(dd).encode()
    docs["truncated"] = exported_text[: len(exported_text) // 2].encode()
    return docs


@pytest.mark.parametrize("name", ["empty_object", "array", "garbage", "null", "reset_doc", "string",
                                  "missing_top_key", "wrong_type_top_key", "truncated"])
def test_s13_import_foreign_document_is_422_and_changes_nothing(api, name):
    _build(api)
    exported = api.get("/_test/export").text
    before = _snapshot(api)
    docs = _foreign_docs(exported)
    if name not in docs:
        pytest.fail(f"export is not a JSON object with keys; cannot form {name}")
    r = api.post("/_test/import", raw=docs[name])
    err(r, 422, "validation_failed")
    assert _snapshot(api) == before
