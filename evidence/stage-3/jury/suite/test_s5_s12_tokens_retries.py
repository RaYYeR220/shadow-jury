"""§5 new tokens, §12 retries (Idempotency-Key)."""
import concurrent.futures as cf

import pytest

from conftest import FEED, OPS, SCAN, T1, T2, Api, err, new_key, std_doc

OPEN = [{"introduced": None, "fixed": None}]


# --- §5 POST /tokens --------------------------------------------------------------------

def test_s5_new_team_token(fleet):
    r = fleet.post("/tokens", {"team_id": "t1", "token": "t1-second", "day": 12}, token=OPS)
    assert r.status == 200 and r.json == {"token": {"team_id": "t1", "day": 12}}, r
    err(fleet.deployment("d1", token=T1), 401, "unauthenticated")
    assert fleet.deployment("d1", token="t1-second").status == 200
    err(fleet.deployment("d3", token="t1-second"), 404, "not_found")
    assert fleet.deployment("d3", token=T2).status == 200


@pytest.mark.parametrize("role,old,use", [("feed", FEED, "release"), ("scanner", SCAN, "scan")])
def test_s5_new_role_token(fleet, role, old, use):
    r = fleet.post("/tokens", {"role": role, "token": f"{role}-second", "day": 1}, token=OPS)
    assert r.status == 200, r
    assert f"{role}-second" not in r.text, "the answer must not repeat the token"
    assert fleet.release("libz", "1.0.0", day=1, token=FEED if role != "feed" else f"{role}-second").status == 201
    if use == "release":
        err(fleet.release("libz", "1.0.1", day=1, token=old), 401, "unauthenticated")
    else:
        err(fleet.scan("d1", [("libz", "1.0.0")], day=1, token=old), 401, "unauthenticated")
        assert fleet.scan("d1", [("libz", "1.0.0")], day=1, token="scanner-second").status == 200
        err(fleet.scan("d1", [], day=1, token=FEED), 403, "forbidden")


def test_s5_team_token_answer_does_not_repeat_token(fleet):
    r = fleet.post("/tokens", {"team_id": "t2", "token": "secret-value-xyz", "day": 0}, token=OPS)
    assert r.status == 200 and "secret-value-xyz" not in r.text, r


@pytest.mark.parametrize("body", [
    {"token": "n1", "day": 0},
    {"role": "feed", "team_id": "t1", "token": "n1", "day": 0},
    {"role": "ops", "token": "n1", "day": 0},
    {"role": "team", "token": "n1", "day": 0},
    {"role": "feed", "day": 0},
    {"role": "feed", "token": "", "day": 0},
    {"role": "feed", "token": 5, "day": 0},
    {"team_id": "t1", "token": "n1"},
    {"feed": True, "token": "n1", "day": 0},
])
def test_s5_tokens_body_invalid_is_422(fleet, body):
    err(fleet.post("/tokens", body, token=OPS), 422, "validation_failed")
    assert fleet.deployment("d1", token=T1).status == 200
    assert fleet.release("libz", "1.0.0", token=FEED).status == 201


def test_s5_tokens_unknown_team_is_404(fleet):
    err(fleet.post("/tokens", {"team_id": "t9", "token": "n1", "day": 0}, token=OPS), 404, "not_found")


@pytest.mark.parametrize("taken", [FEED, SCAN, OPS, T1, T2])
def test_s5_token_held_is_409(fleet, taken):
    err(fleet.post("/tokens", {"team_id": "t1", "token": taken, "day": 0}, token=OPS), 409, "token_taken")
    err(fleet.post("/tokens", {"role": "feed", "token": taken, "day": 0}, token=OPS), 409, "token_taken")
    assert fleet.deployment("d1", token=T1).status == 200


def test_s5_token_once_held_is_409(fleet):
    assert fleet.post("/tokens", {"team_id": "t1", "token": "t1-b", "day": 0}, token=OPS).status == 200
    err(fleet.post("/tokens", {"team_id": "t1", "token": T1, "day": 0}, token=OPS), 409, "token_taken")
    err(fleet.post("/tokens", {"team_id": "t2", "token": T1, "day": 0}, token=OPS), 409, "token_taken")
    assert fleet.post("/tokens", {"role": "scanner", "token": "s-b", "day": 0}, token=OPS).status == 200
    err(fleet.post("/tokens", {"role": "feed", "token": SCAN, "day": 0}, token=OPS), 409, "token_taken")
    err(fleet.post("/tokens", {"role": "feed", "token": "s-b", "day": 0}, token=OPS), 409, "token_taken")


def test_s5_token_rotation_twice(fleet):
    assert fleet.post("/tokens", {"team_id": "t1", "token": "t1-b", "day": 0}, token=OPS).status == 200
    assert fleet.post("/tokens", {"team_id": "t1", "token": "t1-c", "day": 0}, token=OPS).status == 200
    err(fleet.deployment("d1", token="t1-b"), 401, "unauthenticated")
    err(fleet.deployment("d1", token=T1), 401, "unauthenticated")
    assert fleet.deployment("d1", token="t1-c").status == 200


# --- §12 Idempotency-Key ----------------------------------------------------------------

def _calls(api):
    return [
        ("/releases", {"package": "libz", "version": "1.0.0", "day": 0}, FEED),
        ("/advisories", {"advisory_id": "A1", "package": "libz", "ranges": OPEN, "severity": 1, "likelihood": 1,
                         "day": 0}, FEED),
        ("/deployments/d1/scans", {"day": 0, "packages": []}, SCAN),
        ("/deployments/d1/changes", {"day": 0, "criticality": 2}, OPS),
        ("/tokens", {"team_id": "t1", "token": "fresh-1", "day": 0}, OPS),
        ("/plans", {"day": 0, "slots": 1}, OPS),
    ]


@pytest.mark.parametrize("i", range(6))
def test_s12_missing_key_is_422(fleet, i):
    path, body, tok = _calls(fleet)[i]
    err(fleet.post(path, body, token=tok, key=False), 422, "validation_failed")


@pytest.mark.parametrize("i", range(6))
@pytest.mark.parametrize("bad", ["", "k" * 201])
def test_s12_invalid_key_is_422(fleet, i, bad):
    path, body, tok = _calls(fleet)[i]
    err(fleet.post(path, body, token=tok, key=bad), 422, "validation_failed")


def test_s12_missing_key_on_exploited_is_422(fleet):
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    err(fleet.exploited("A1", 0, key=False), 422, "validation_failed")
    assert fleet.get("/advisories/A1", token=OPS).json["advisory"]["exploited_day"] is None


@pytest.mark.parametrize("i", range(6))
def test_s12_key_of_200_chars_accepted(fleet, i):
    path, body, tok = _calls(fleet)[i]
    r = fleet.post(path, body, token=tok, key="K" * 200)
    assert r.status in (200, 201), r


@pytest.mark.parametrize("i", range(6))
def test_s12_repeat_returns_first_response_and_changes_nothing(fleet, i):
    path, body, tok = _calls(fleet)[i]
    k = new_key()
    first = fleet.post(path, body, token=tok, key=k)
    assert first.status in (200, 201), first
    again = fleet.post(path, body, token=tok, key=k)
    assert again.status == first.status and again.json == first.json, (first, again)


def test_s12_repeat_release_is_not_a_second_release(fleet):
    k = new_key()
    assert fleet.release("libz", "1.0.0", key=k).status == 201
    r = fleet.release("libz", "1.0.0", key=k)
    assert r.status == 201 and r.json == {"release": {"ecosystem": "plain", "package": "libz", "version": "1.0.0", "day": 0, "requires": []}}, r
    err(fleet.release("libz", "1.0.0"), 409, "already_released")


def test_s12_repeat_plan_returns_same_plan(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    k = new_key()
    p1 = fleet.plan(0, 3, key=k)
    assert p1.status == 201
    # state moves on; the repeat still returns the first plan
    assert fleet.scan("d1", [("libz", "2.0.0")], day=1).status == 200
    p2 = fleet.plan(0, 3, key=k)
    assert p2.status == 201 and p2.json == p1.json, (p1, p2)
    err(fleet.plan(0, 3), 409, "stale_time")


def test_s12_repeat_scan_returns_first_response(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    k = new_key()
    s1 = fleet.scan("d1", [("libz", "1.0.0")], day=1, key=k)
    assert fleet.scan("d1", [("libz", "2.0.0")], day=2).status == 200
    s2 = fleet.scan("d1", [("libz", "1.0.0")], day=1, key=k)
    assert s2.status == 200 and s2.json == s1.json, (s1, s2)
    d = fleet.deployment("d1").json["deployment"]
    assert d["packages"] == [{"ecosystem": "plain", "package": "libz", "version": "2.0.0"}] and d["last_scan_day"] == 2, d


def test_s12_repeat_of_refusal_returns_refusal(fleet):
    k = new_key()
    first = fleet.scan("d1", [("libz", "1.0.0")], day=0, key=k)
    err(first, 409, "unknown_release")
    assert fleet.release("libz", "1.0.0").status == 201
    again = fleet.scan("d1", [("libz", "1.0.0")], day=0, key=k)
    assert again.status == 409 and again.json == first.json, again
    assert fleet.deployment("d1").json["deployment"]["last_scan_day"] is None


def test_s12_repeat_of_already_released_refusal(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    k = new_key()
    first = fleet.release("libz", "1.0.0", key=k)
    err(first, 409, "already_released")
    again = fleet.release("libz", "1.0.0", key=k)
    assert again.status == 409 and again.json == first.json


def test_s12_repeat_recognised_before_stale_time(fleet):
    k = new_key()
    first = fleet.release("libz", "1.0.0", day=5, key=k)
    assert first.status == 201
    assert fleet.release("libz", "1.0.1", day=10).status == 201
    again = fleet.release("libz", "1.0.0", day=5, key=k)
    assert again.status == 201 and again.json == first.json, again


def test_s12_key_reuse_different_body_is_409(fleet):
    k = new_key()
    assert fleet.release("libz", "1.0.0", key=k).status == 201
    err(fleet.release("libz", "1.0.1", key=k), 409, "idempotency_key_reuse")
    # nothing was released
    assert fleet.release("libz", "1.0.1").status == 201


def test_s12_key_reuse_different_path_is_409(fleet):
    k = new_key()
    assert fleet.release("libz", "1.0.0", key=k).status == 201
    err(fleet.advisory("A1", "libz", OPEN, key=k), 409, "idempotency_key_reuse")
    err(fleet.get("/advisories/A1", token=OPS), 404, "not_found")


def test_s12_key_reuse_on_other_deployment_path_is_409(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    k = new_key()
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0, key=k).status == 200
    err(fleet.scan("d2", [("libz", "1.0.0")], day=0, key=k), 409, "idempotency_key_reuse")
    assert fleet.deployment("d2").json["deployment"]["last_scan_day"] is None


def test_s12_key_reuse_checked_before_stale_time(fleet):
    k = new_key()
    assert fleet.release("libz", "1.0.0", day=5, key=k).status == 201
    assert fleet.release("libz", "1.0.1", day=10).status == 201
    err(fleet.release("libz", "9.0.0", day=3, key=k), 409, "idempotency_key_reuse")


def test_s12_keys_scoped_to_caller(fleet):
    k = new_key()
    assert fleet.release("libz", "1.0.0", key=k).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0, key=k).status == 200
    assert fleet.plan(0, 1, key=k).status == 201
    assert fleet.deployment("d1").json["deployment"]["last_scan_day"] == 0


def test_s12_keys_survive_new_token(fleet):
    k = new_key()
    first = fleet.release("libz", "1.0.0", key=k)
    assert first.status == 201
    assert fleet.post("/tokens", {"role": "feed", "token": "feed-2", "day": 0}, token=OPS).status == 200
    again = fleet.release("libz", "1.0.0", token="feed-2", key=k)
    assert again.status == 201 and again.json == first.json, again
    err(fleet.release("libz", "1.0.5", token="feed-2", key=k), 409, "idempotency_key_reuse")


def test_s12_ops_repeat_after_other_rotation(fleet):
    k = new_key()
    first = fleet.post("/tokens", {"team_id": "t1", "token": "t1-n", "day": 0}, token=OPS, key=k)
    assert first.status == 200
    assert fleet.post("/tokens", {"role": "feed", "token": "feed-n", "day": 0}, token=OPS).status == 200
    again = fleet.post("/tokens", {"team_id": "t1", "token": "t1-n", "day": 0}, token=OPS, key=k)
    assert again.status == 200 and again.json == first.json
    assert fleet.deployment("d1", token="t1-n").status == 200


# --- concurrency of retries -------------------------------------------------------------

def _parallel(n, fn):
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(lambda i: fn(i), range(n)))


def test_s12_concurrent_repeats_one_effect(fleet):
    k = new_key()
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].release("libz", "1.0.0", key=k))
    finally:
        for a in apis:
            a.close()
    assert all(r.status == 201 for r in rs), [r.status for r in rs]
    assert len({r.text for r in rs}) == 1 or len({repr(r.json) for r in rs}) == 1


def test_s12_concurrent_plan_repeats_same_plan(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    for d in ("d1", "d3"):
        assert fleet.scan(d, [("libz", "1.0.0")], day=0).status == 200
    k = new_key()
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].plan(0, 1, key=k))
    finally:
        for a in apis:
            a.close()
    assert all(r.status == 201 for r in rs), [r for r in rs if r.status != 201][:3]
    assert len({repr(r.json) for r in rs}) == 1


def test_s1_concurrent_plans_same_day_one_wins(fleet):
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].plan(0, i))
    finally:
        for a in apis:
            a.close()
    ok = [r for r in rs if r.status == 201]
    assert len(ok) == 1, [r.status for r in rs]
    for r in rs:
        if r.status != 201:
            err(r, 409, "already_planned")


def test_s1_concurrent_same_release_one_wins(fleet):
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].release("libz", "1.0.0"))
    finally:
        for a in apis:
            a.close()
    assert sum(r.status == 201 for r in rs) == 1, [r.status for r in rs]
    for r in rs:
        if r.status != 201:
            err(r, 409, "already_released")


def test_s1_concurrent_same_advisory_one_wins(fleet):
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].advisory("A1", "libz", OPEN, severity=i))
    finally:
        for a in apis:
            a.close()
    assert sum(r.status == 201 for r in rs) == 1
    for r in rs:
        if r.status != 201:
            err(r, 409, "already_exists")


def test_s1_concurrent_exploited_one_wins(fleet):
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    apis = [Api() for _ in range(20)]
    try:
        rs = _parallel(20, lambda i: apis[i].exploited("A1", 0))
    finally:
        for a in apis:
            a.close()
    assert sum(r.status == 200 for r in rs) == 1
    for r in rs:
        if r.status != 200:
            err(r, 409, "already_exploited")


def test_s1_concurrent_token_same_value_one_wins(fleet):
    apis = [Api() for _ in range(10)]
    try:
        rs = _parallel(10, lambda i: apis[i].post("/tokens", {"team_id": "t1" if i % 2 else "t2",
                                                              "token": "contested", "day": 0}, token=OPS))
    finally:
        for a in apis:
            a.close()
    assert sum(r.status == 200 for r in rs) == 1, [r.status for r in rs]


def test_s3_concurrent_days_never_go_backwards(fleet):
    """Concurrent requests on many days: every accepted day is >= every day accepted before it was answered."""
    apis = [Api() for _ in range(30)]
    try:
        rs = _parallel(30, lambda i: apis[i].release("libz", f"1.0.{i}", day=i % 10))
    finally:
        for a in apis:
            a.close()
    for r in rs:
        assert r.status in (201, 409), r
        if r.status == 409:
            err(r, 409, "stale_time")
    assert fleet.summary().json["day"] == max(r.json["release"]["day"] for r in rs if r.status == 201)
