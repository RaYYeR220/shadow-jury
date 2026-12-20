"""Sealed jury suite, stage 4 (Exposure). Black-box: HTTP only.

The stage-1, stage-2 and stage-3 tests are carried unchanged from the sealed stage-3 suite (their files
are verified by hash against carried.json when the gate assembles the suite) and run with the stage-4
record shapes: in a quarter with no amendment, withdrawal or acceptance, every advisory record carries
`amended_day` and `withdrawn_day` as null and every exposure record carries `accepted_until` as null
("always carries"); the carried tests check that and then read the records without those fields.
Stage-4 tests use Api(carried=False) and see every field.

Two carried tests contradict the stage-4 text ("A scan's `day` may be up to 14 lower than the highest
accepted `day`") and are deselected below; test_s4_stage4.py holds their stage-4 versions.

Base address: environment EXPOSURE_BASE (default http://127.0.0.1:18401).
"""
from __future__ import annotations

import json
import os
import time
import uuid

import httpx
import pytest

BASE = os.environ.get("EXPOSURE_BASE", "http://127.0.0.1:18401").rstrip("/")
TIMEOUT = float(os.environ.get("EXPOSURE_TIMEOUT", "15"))
# In-network gate runs set EXPOSURE_TIMING=1: every response is then held to §2's per-request limit.
TIMING = os.environ.get("EXPOSURE_TIMING") == "1"

FEED = "tok-feed-0001"
SCAN = "tok-scan-0001"
OPS = "tok-ops-0001"
T1 = "tok-team-t1"
T2 = "tok-team-t2"

MUTATING = True

DESELECT = {
    "test_s3_days_versions.py::test_s3_every_state_change_is_checked_for_stale_time[scan]":
        "stage 4: a scan 1 day lower than the highest accepted day is accepted (late scans)",
    "test_s4_contract.py::test_s4_order_stale_time_before_state":
        "stage 4: its scan 1 day lower than the highest accepted day is accepted (late scans)",
}


def pytest_collection_modifyitems(config, items):
    keep, drop = [], []
    for it in items:
        nid = it.nodeid.replace("\\", "/")
        (drop if any(nid.endswith(k) for k in DESELECT) else keep).append(it)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def new_key() -> str:
    return "k-" + uuid.uuid4().hex


def _strip_stage4(obj, where):
    """Carried tests: the stage-4 fields must be present and null in a quarter without amendments,
    withdrawals or acceptances; then they are removed so the stage-1..3 record checks apply as written."""
    if isinstance(obj, dict):
        if "published_day" in obj and "severity" in obj and "advisory_id" in obj:
            for f in ("amended_day", "withdrawn_day"):
                assert f in obj, f"stage 4: the advisory record always carries `{f}` ({where}): {obj}"
                assert obj[f] is None, f"stage 4: `{f}` is null with no amendment/withdrawal ({where}): {obj}"
                del obj[f]
        if "opened_day" in obj and "fix_by" in obj and "deployment_id" in obj:
            assert "accepted_until" in obj, f"stage 4: every exposure record carries `accepted_until` ({where}): {obj}"
            assert obj["accepted_until"] is None, f"stage 4: `accepted_until` is null with no acceptance ({where}): {obj}"
            del obj["accepted_until"]
        for v in obj.values():
            _strip_stage4(v, where)
    elif isinstance(obj, list):
        for v in obj:
            _strip_stage4(v, where)


class Resp:
    def __init__(self, r: httpx.Response):
        self.status = r.status_code
        self.text = r.text
        self.headers = r.headers
        try:
            self.json = r.json() if r.content else None
        except ValueError:
            self.json = None

    @property
    def code(self):
        try:
            return self.json["error"]["code"]
        except Exception:
            return None

    def __repr__(self):
        return f"<{self.status} {self.text[:300]}>"


class Api:
    def __init__(self, base: str = BASE, carried: bool = True):
        self.base = base
        self.carried = carried
        self.c = httpx.Client(base_url=base, timeout=TIMEOUT)

    def close(self):
        self.c.close()

    def call(self, method, path, token=None, body=None, key=None, raw=None, headers=None, params=None):
        """key=None -> a fresh Idempotency-Key on POST; key=False -> no header; else the given key."""
        h = {}
        if token is not None:
            h["Authorization"] = f"Bearer {token}"
        if method == "POST" and not path.startswith("/_test/"):
            if key is None:
                h["Idempotency-Key"] = new_key()
            elif key is not False:
                h["Idempotency-Key"] = key
        if headers:
            h.update(headers)
        content = None
        if raw is not None:
            content = raw if isinstance(raw, (bytes, str)) else json.dumps(raw)
            h.setdefault("Content-Type", "application/json")
        elif body is not None:
            content = json.dumps(body)
            h["Content-Type"] = "application/json"
        t0 = time.monotonic()
        r = self.c.request(method, path, content=content, headers=h, params=params)
        took = time.monotonic() - t0
        if TIMING:
            # §2: per-request timeout 1 s (10 s for POST /_test/reset and POST /_test/import)
            limit = 10.0 if (method == "POST" and path in ("/_test/reset", "/_test/import")) else 1.0
            assert took <= limit, f"§2 per-request timeout: {method} {path} took {took:.2f}s > {limit}s"
        resp = Resp(r)
        # §4: an error is {"error": {"code", "message"}} with its status; a success never is one
        if resp.status >= 400:
            ok = isinstance(resp.json, dict) and isinstance(resp.json.get("error"), dict) and \
                isinstance(resp.json["error"].get("code"), str) and isinstance(resp.json["error"].get("message"), str)
            assert ok, f"§4 error envelope missing on {resp.status} for {method} {path}: {resp!r}"
        elif 200 <= resp.status < 300 and isinstance(resp.json, dict):
            assert "error" not in resp.json, f"§4 a {resp.status} answer carries an error: {method} {path}: {resp!r}"
            # only the stage-4 service under test carries the stage-4 fields; the live stage-1..3 services
            # the carried import tests talk to are judged by their own stages (seal v4)
            if self.carried and self.base == BASE and path != "/_test/export":
                _strip_stage4(resp.json, f"{method} {path}")
        return resp

    def get(self, path, token=None, **kw):
        return self.call("GET", path, token=token, **kw)

    def post(self, path, body=None, token=None, **kw):
        return self.call("POST", path, token=token, body=body, **kw)

    # --- domain helpers -------------------------------------------------------------
    def reset(self, doc):
        r = self.post("/_test/reset", doc)
        assert r.status == 204, r
        return r

    def release(self, package, version, day=0, token=FEED, eco=None, requires=None, **kw):
        b = {"package": package, "version": version, "day": day}
        if eco is not None:
            b["ecosystem"] = eco
        if requires is not None:
            b["requires"] = requires
        return self.post("/releases", b, token=token, **kw)

    def yank(self, package, version, day=0, token=FEED, eco=None, **kw):
        b = {"package": package, "version": version, "day": day}
        if eco is not None:
            b["ecosystem"] = eco
        return self.post("/yanks", b, token=token, **kw)

    def freeze(self, dep, frm, until, day=0, token=OPS, **kw):
        return self.post("/freezes", {"deployment_id": dep, "from": frm, "until": until, "day": day}, token=token, **kw)

    def advisory(self, aid, package, ranges, severity=50, likelihood=100, day=0, token=FEED, eco=None, **kw):
        b = {"advisory_id": aid, "package": package, "ranges": ranges,
             "severity": severity, "likelihood": likelihood, "day": day}
        if eco is not None:
            b["ecosystem"] = eco
        return self.post("/advisories", b, token=token, **kw)

    def exploited(self, aid, day, token=FEED, since=None, **kw):
        b = {"day": day}
        if since is not None:
            b["since"] = since
        return self.post(f"/advisories/{aid}/exploited", b, token=token, **kw)

    def amend(self, aid, day, ranges=None, severity=None, token=FEED, **kw):
        b = {"day": day}
        if ranges is not None:
            b["ranges"] = ranges
        if severity is not None:
            b["severity"] = severity
        return self.post(f"/advisories/{aid}/amendments", b, token=token, **kw)

    def withdraw(self, aid, day, token=FEED, **kw):
        return self.post(f"/advisories/{aid}/withdrawal", {"day": day}, token=token, **kw)

    def accept(self, dep, aid, until, day, token=OPS, **kw):
        return self.post("/acceptances", {"deployment_id": dep, "advisory_id": aid, "until": until, "day": day},
                         token=token, **kw)

    def scan(self, dep, packages, day, token=SCAN, **kw):
        pk = packages
        if packages and isinstance(packages[0], tuple):
            pk = [{"package": t[0], "version": t[1]} if len(t) == 2 else {"ecosystem": t[0], "package": t[1], "version": t[2]}
                  for t in packages]
        return self.post(f"/deployments/{dep}/scans", {"day": day, "packages": pk}, token=token, **kw)

    def change(self, dep, day, token=OPS, **fields):
        key = fields.pop("key", None)
        body = {"day": day, **fields}
        return self.post(f"/deployments/{dep}/changes", body, token=token, key=key)

    def plan(self, day, slots, token=OPS, **kw):
        return self.post("/plans", {"day": day, "slots": slots}, token=token, **kw)

    def deployment(self, dep, token=OPS, as_of=None):
        return self.get(f"/deployments/{dep}", token=token, params=None if as_of is None else {"as_of": as_of})

    def exposures(self, token=OPS, **params):
        return self.get("/exposures", token=token, params=params or None)

    def all_exposures(self, token=OPS, deployment_id=None, limit=500, **extra):
        out, after, promised = [], None, False
        for _ in range(10000):
            p = {"limit": limit, **extra}
            if deployment_id:
                p["deployment_id"] = deployment_id
            if after:
                p["after"] = after
            r = self.exposures(token=token, **p)
            assert r.status == 200, r
            items = r.json["exposures"]
            assert isinstance(r.json["has_more"], bool), r
            assert len(items) <= limit, f"page of {len(items)} exceeds limit {limit}"
            # §9: has_more says the list continues after this page
            assert not (promised and not items), "has_more was true but no exposure followed"
            out.extend(items)
            if not r.json["has_more"]:
                return out
            assert items, "has_more true with an empty page"
            promised = True
            after = f"{items[-1]['deployment_id']}/{items[-1]['advisory_id']}"
        raise AssertionError("pagination did not end")

    def summary(self, token=OPS, as_of=None, known=None):
        p = {}
        if as_of is not None:
            p["as_of"] = as_of
        if known is not None:
            p["known"] = known
        return self.get("/summary", token=token, params=p or None)


def std_doc(extra_deployments=(), extra_teams=()):
    return {
        "teams": [{"team_id": "t1", "token": T1}, {"team_id": "t2", "token": T2}, *extra_teams],
        "deployments": [
            {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
            {"deployment_id": "d2", "team_id": "t1", "criticality": 1, "windows": [1]},
            {"deployment_id": "d3", "team_id": "t2", "criticality": 5, "windows": [0, 1, 2, 3, 4, 5, 6]},
            *extra_deployments,
        ],
        "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS,
    }


def err(r, status, code):
    assert r.status == status, f"expected {status} {code}, got {r!r}"
    assert isinstance(r.json, dict) and isinstance(r.json.get("error"), dict), f"error envelope missing: {r!r}"
    assert r.json["error"].get("code") == code, f"expected code {code}, got {r!r}"
    assert isinstance(r.json["error"].get("message"), str), f"error.message must be a string: {r!r}"


@pytest.fixture(scope="session")
def api():
    a = Api()
    yield a
    a.close()


@pytest.fixture
def fleet(api):
    api.reset(std_doc())
    return api


@pytest.fixture(scope="session")
def api4():
    a = Api(carried=False)
    yield a
    a.close()


@pytest.fixture
def f4(api4):
    api4.reset(std_doc())
    return api4
