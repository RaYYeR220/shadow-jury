"""Black-box contract probe for the Exposure service, stage 2 (WI-17).

Written from the specifications (stage 1 as changed by stage 2) and the Lead's rulings
(R-1..R-13, R2-1..R2-9) only. It drives a running service over HTTP and compares every
answer with an independent model (``Model``). Versions are ordered by the instrument's
own rules (``world_2.order``), not by the product's code. Run it inside
df-harness-runner:latest on the service's Docker network, with the instruments at
/instruments:

    python contract.py --base http://designer-svc:8080 [--stage1-base http://designer-svc1:8080]
                       [--out /work/contract.json] [--only section ...]

``--stage1-base`` names a running stage-1 service (the accepted build); the
``import_stage1`` section drives it, exports it and imports the document (R2.26, R2-7).
Each check records its requirement id, the request, what was expected and what came
back. Exit status 0 means every check passed.
"""

import argparse
import copy
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

import httpx

sys.path.insert(0, "/instruments")
import world_2  # noqa: E402  (the instrument's version rules)

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
Pkg = Tuple[str, str]          # (ecosystem, package)

# --- an independent model of the spec ----------------------------------------


def order(eco: str, text: str) -> tuple:
    return world_2.order(eco, text)


def inside(eco: str, version: str, ranges: List[dict]) -> bool:
    return world_2.inside(eco, version, ranges)


def fix_by(opened_day: int, severity: int) -> int:
    for floor, days in ((90, 7), (70, 30), (40, 90), (0, 180)):
        if severity >= floor:
            return opened_day + days
    raise ValueError(severity)


def as_plain(body: dict) -> dict:
    """A stage-2 answer names the ecosystem even when the request left it out (R2-1)."""
    return {"ecosystem": "plain", **body}


def pkg_of(name: Any) -> Pkg:
    """``"libz"`` is plain libz; ``("heron", "libz")`` names its ecosystem."""
    return ("plain", name) if isinstance(name, str) else (name[0], name[1])


class Model:
    """What the service has been told, and what it must therefore show."""

    def __init__(self, reset: dict):
        self.day = 0
        self.teams = {t["team_id"] for t in reset["teams"]}
        self.deployments = {d["deployment_id"]: {**d, "windows": list(d["windows"]), "packages": {},
                                                 "last_scan_day": None}
                            for d in reset["deployments"]}
        self.releases: Dict[Pkg, List[str]] = {}       # texts as released
        self.yanked: Dict[Pkg, List[str]] = {}         # released texts that were yanked
        self.advisories: Dict[str, dict] = {}
        self.open: Dict[Tuple[str, str], dict] = {}
        self.freezes: Dict[str, List[Tuple[int, int]]] = {}

    def accept(self, day: int) -> None:
        self.day = max(self.day, day)

    def released_as(self, pkg: Pkg, version: str) -> Optional[str]:
        """The released text that is the same version as ``version``, if any (R2-2)."""
        want = order(pkg[0], version)
        return next((v for v in self.releases.get(pkg, ()) if order(pkg[0], v) == want), None)

    def release(self, pkg: Any, version: str, day: int) -> None:
        self.releases.setdefault(pkg_of(pkg), []).append(version)
        self.accept(day)

    def yank(self, pkg: Pkg, version: str, day: int) -> None:
        self.yanked.setdefault(pkg, []).append(self.released_as(pkg, version))
        self.accept(day)

    def freeze(self, deployment_id: str, start: int, until: int, day: int) -> None:
        self.freezes.setdefault(deployment_id, []).append((start, until))
        self.accept(day)

    def frozen(self, deployment_id: str, day: int) -> bool:
        return any(a <= day <= b for a, b in self.freezes.get(deployment_id, ()))

    def advisory(self, body: dict) -> None:
        self.advisories[body["advisory_id"]] = {
            **{k: v for k, v in body.items() if k != "day"},
            "ecosystem": body.get("ecosystem", "plain"),
            "published_day": body["day"], "exploited_day": None}
        self.accept(body["day"])
        self._recompute(body["day"])

    def exploited(self, advisory_id: str, day: int) -> None:
        self.advisories[advisory_id]["exploited_day"] = day
        self.accept(day)

    def scan(self, deployment_id: str, packages: List[dict], day: int) -> None:
        row = self.deployments[deployment_id]
        row["packages"] = {(p.get("ecosystem", "plain"), p["package"]): p["version"] for p in packages}
        row["last_scan_day"] = day
        self.accept(day)
        self._recompute(day)

    def change(self, deployment_id: str, body: dict) -> None:
        row = self.deployments[deployment_id]
        for name in ("criticality", "windows"):
            if name in body:
                row[name] = list(body[name]) if name == "windows" else body[name]
        self.accept(body["day"])

    def _recompute(self, day: int) -> None:
        held = {}
        for deployment_id, row in self.deployments.items():
            for advisory_id, adv in self.advisories.items():
                eco = adv["ecosystem"]
                running = row["packages"].get((eco, adv["package"]))
                if running is not None and inside(eco, running, adv["ranges"]):
                    held[(deployment_id, advisory_id)] = running
        for pair in [p for p in self.open if p not in held]:
            del self.open[pair]
        for pair, running in held.items():
            if pair in self.open:
                self.open[pair]["version"] = running        # R-10: still inside, same exposure
            else:
                self.open[pair] = {"version": running, "opened_day": day}

    def exposures(self, team: Optional[str] = None, deployment_id: Optional[str] = None,
                  ecosystem: Optional[str] = None) -> List[dict]:
        rows = []
        for (d, a), e in sorted(self.open.items()):
            adv = self.advisories[a]
            if team is not None and self.deployments[d]["team_id"] != team:
                continue
            if deployment_id is not None and d != deployment_id:
                continue
            if ecosystem is not None and adv["ecosystem"] != ecosystem:
                continue
            due = fix_by(e["opened_day"], adv["severity"])
            rows.append({"deployment_id": d, "advisory_id": a, "ecosystem": adv["ecosystem"],
                         "package": adv["package"], "version": e["version"], "opened_day": e["opened_day"],
                         "fix_by": due, "exploited": adv["exploited_day"] is not None,
                         "overdue": self.day > due})
        return rows

    def weight(self, row: dict) -> int:
        adv = self.advisories[row["advisory_id"]]
        exploited = adv["exploited_day"] is not None and adv["exploited_day"] <= self.day
        return (self.deployments[row["deployment_id"]]["criticality"] * adv["severity"]
                * (10 if exploited else 1) * (5 if self.day > row["fix_by"] else 1))

    def summary(self) -> dict:
        rows = self.exposures()
        return {"day": self.day, "open_exposures": len(rows),
                "overdue": sum(r["overdue"] for r in rows),
                "exploited_open": sum(r["exploited"] for r in rows),
                "risk": sum(self.weight(r) for r in rows)}

    def deployment(self, deployment_id: str) -> dict:
        row = self.deployments[deployment_id]
        return {"deployment_id": deployment_id, "team_id": row["team_id"],
                "criticality": row["criticality"], "windows": row["windows"],
                "packages": [{"ecosystem": e, "package": p, "version": v}
                             for (e, p), v in sorted(row["packages"].items())],
                "last_scan_day": row["last_scan_day"]}

    def advisory_record(self, advisory_id: str) -> dict:
        return dict(self.advisories[advisory_id])


# --- fixture ----------------------------------------------------------------

FIXTURE = {
    "teams": [{"team_id": "t1", "token": "tok-t1"}, {"team_id": "t2", "token": "tok-t2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]},
        {"deployment_id": "d10", "team_id": "t1", "criticality": 5, "windows": [0]},
        {"deployment_id": "d2", "team_id": "t1", "criticality": 1, "windows": [3, 4]},
        {"deployment_id": "D9", "team_id": "t2", "criticality": 4, "windows": [0, 1, 2, 3, 4, 5, 6]},
    ],
    "feed_token": "tok-feed", "scanner_token": "tok-scan", "ops_token": "tok-ops",
}
CALLERS = ("feed", "scanner", "ops", "t1", "t2")
DASHBOARD_IDS = ("dashboard-token", "dashboard-open", "dashboard-refresh", "dashboard-error",
                 "exposures-ecosystem", '"exposures"')
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")


# --- the probe --------------------------------------------------------------


class Probe:
    def __init__(self, base: str, stage1_base: Optional[str] = None):
        self.client = httpx.Client(base_url=base, timeout=10.0)
        self.stage1 = httpx.Client(base_url=stage1_base, timeout=10.0) if stage1_base else None
        self.results: List[dict] = []
        self.keys = 0
        self.tokens: Dict[str, str] = {}
        self.model: Model

    # requests ---------------------------------------------------------------

    def key(self) -> str:
        self.keys += 1
        return f"c{self.keys}"

    def call(self, method: str, path: str, caller: Optional[str] = None, body: Any = None,
             key: Optional[str] = "auto", params: Any = None, raw: Optional[bytes] = None,
             auth: Optional[str] = None, client: Optional[httpx.Client] = None) -> dict:
        headers = {}
        if auth is not None:
            headers["Authorization"] = auth
        elif caller is not None:
            headers["Authorization"] = f"Bearer {self.tokens.get(caller, caller)}"
        if method == "POST" and key is not None:
            headers["Idempotency-Key"] = self.key() if key == "auto" else key
        client = client or self.client
        if raw is not None:
            headers["Content-Type"] = "application/json"
            resp = client.request(method, path, content=raw, headers=headers, params=params)
        elif body is not None:
            resp = client.request(method, path, json=body, headers=headers, params=params)
        else:
            resp = client.request(method, path, headers=headers, params=params)
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = {"(not json)": resp.text[:200]}
        return {"request": {"method": method, "path": path, "caller": caller, "auth": auth,
                            "key": headers.get("Idempotency-Key"), "params": params,
                            "body": body if raw is None else raw.decode("utf-8", "replace")[:200]},
                "status": resp.status_code, "json": payload, "raw": resp.content}

    def reset(self, fixture: dict = FIXTURE) -> None:
        resp = self.client.post("/_test/reset", json=fixture)
        if resp.status_code != 204:
            raise RuntimeError(f"reset answered {resp.status_code}: {resp.text[:200]}")
        self.tokens = {"feed": fixture["feed_token"], "scanner": fixture["scanner_token"],
                       "ops": fixture["ops_token"], **{t["team_id"]: t["token"] for t in fixture["teams"]}}
        self.model = Model(fixture)

    # checks -----------------------------------------------------------------

    def record(self, rid: str, name: str, ok: bool, request: Any, expected: Any, actual: Any) -> bool:
        self.results.append({"id": rid, "check": name, "ok": bool(ok), "request": request,
                             "expected": expected, "actual": actual})
        return bool(ok)

    def expect(self, rid: str, name: str, resp: dict, status: int, code: Optional[str] = None,
               body: Any = None) -> bool:
        actual = {"status": resp["status"], "json": resp["json"]}
        ok = resp["status"] == status
        if code is not None:
            ok = ok and self._error_code(resp) == code
        elif status >= 400:
            ok = ok and self._error_code(resp) is not None
        if body is not None:
            ok = ok and resp["json"] == body
        expected = {"status": status, **({"code": code} if code else {}), **({"json": body} if body is not None else {})}
        return self.record(rid, name, ok, resp["request"], expected, actual)

    @staticmethod
    def _error_code(resp: dict) -> Optional[str]:
        """The error code when the body has exactly the §4 error shape."""
        body = resp["json"]
        if not isinstance(body, dict) or set(body) != {"error"} or not isinstance(body["error"], dict):
            return None
        error = body["error"]
        if set(error) != {"code", "message"} or not isinstance(error["message"], str):
            return None
        return error["code"]

    def same(self, rid: str, name: str, got: Any, want: Any, request: Any = None) -> bool:
        return self.record(rid, name, got == want, request, want, got)

    # model-driven writes (expected to succeed) -------------------------------

    def release(self, package: Any, version: str, day: int, rid: str = "R1.36") -> dict:
        pkg = pkg_of(package)
        body = {"package": pkg[1], "version": version, "day": day}
        if not isinstance(package, str):
            body["ecosystem"] = pkg[0]
        resp = self.call("POST", "/releases", "feed", body)
        want = {"release": {"ecosystem": pkg[0], "package": pkg[1], "version": version, "day": day}}
        if self.expect(rid, f"release {pkg[0]} {pkg[1]} {version}", resp, 201, body=want):
            self.model.release(pkg, version, day)
        return resp

    def advisory(self, advisory_id: str, package: Any, ranges: List[dict], severity: int, day: int,
                 likelihood: int = 100, rid: str = "R1.37") -> dict:
        pkg = pkg_of(package)
        body = {"advisory_id": advisory_id, "package": pkg[1], "ranges": ranges,
                "severity": severity, "likelihood": likelihood, "day": day}
        if not isinstance(package, str):
            body["ecosystem"] = pkg[0]
        resp = self.call("POST", "/advisories", "feed", body)
        want = {"advisory": {"advisory_id": advisory_id, "ecosystem": pkg[0], "package": pkg[1],
                             "ranges": ranges, "severity": severity, "likelihood": likelihood,
                             "published_day": day, "exploited_day": None}}
        if self.expect(rid, f"publish {advisory_id}", resp, 201, body=want):
            self.model.advisory(body)
        return resp

    def exploit(self, advisory_id: str, day: int, rid: str = "R1.38") -> dict:
        resp = self.call("POST", f"/advisories/{advisory_id}/exploited", "feed", {"day": day})
        if resp["status"] == 200:
            self.model.exploited(advisory_id, day)
        self.expect(rid, f"flag {advisory_id} exploited", resp, 200,
                    body={"advisory": self.model.advisory_record(advisory_id)})
        return resp

    def scan(self, deployment_id: str, packages: Dict[Any, str], day: int, rid: str = "R1.39") -> dict:
        listed = []
        for name, version in packages.items():
            pkg = pkg_of(name)
            entry = {"package": pkg[1], "version": version}
            if not isinstance(name, str):
                entry["ecosystem"] = pkg[0]
            listed.append(entry)
        resp = self.call("POST", f"/deployments/{deployment_id}/scans", "scanner",
                         {"day": day, "packages": listed})
        if resp["status"] == 200:
            self.model.scan(deployment_id, listed, day)
        self.expect(rid, f"scan {deployment_id} day {day}", resp, 200,
                    body={"deployment": self.model.deployment(deployment_id)})
        return resp

    def change(self, deployment_id: str, body: dict, rid: str = "R1.41") -> dict:
        resp = self.call("POST", f"/deployments/{deployment_id}/changes", "ops", body)
        if resp["status"] == 200:
            self.model.change(deployment_id, body)
        self.expect(rid, f"change {deployment_id}", resp, 200,
                    body={"deployment": self.model.deployment(deployment_id)})
        return resp

    def yank(self, package: Any, version: str, day: int, key: str = "auto", rid: str = "R2.22") -> dict:
        pkg = pkg_of(package)
        body = {"package": pkg[1], "version": version, "day": day}
        if not isinstance(package, str):
            body["ecosystem"] = pkg[0]
        resp = self.call("POST", "/yanks", "feed", body, key=key)
        as_released = self.model.released_as(pkg, version)
        want = {"yank": {"ecosystem": pkg[0], "package": pkg[1], "version": as_released, "day": day}}
        if self.expect(rid, f"yank {pkg[0]} {pkg[1]} {version} (released as {as_released})", resp, 200, body=want):
            self.model.yank(pkg, version, day)
        return resp

    def freeze(self, caller: str, deployment_id: str, start: int, until: int, day: int,
               key: str = "auto", rid: str = "R2.24") -> dict:
        body = {"deployment_id": deployment_id, "from": start, "until": until, "day": day}
        resp = self.call("POST", "/freezes", caller, body, key=key)
        if self.expect(rid, f"freeze {deployment_id} {start}..{until} by {caller}", resp, 201,
                       body={"freeze": body}):
            self.model.freeze(deployment_id, start, until, day)
        return resp

    def plan(self, day: int, slots: int, label: str = "") -> dict:
        resp = self.call("POST", "/plans", "ops", {"day": day, "slots": slots})
        if self.expect("R1.45", f"plan day {day} slots {slots} {label}".strip(), resp, 201):
            self.model.accept(day)
            self.check_plan(resp["json"], day, slots)
        return resp

    def all_exposures(self, caller: str = "ops", **params) -> Tuple[List[dict], List[dict]]:
        """Every page of /exposures at limit 500; returns (rows, responses)."""
        rows, responses, after = [], [], None
        for _ in range(50):
            query = {"limit": 500, **params, **({"after": after} if after else {})}
            resp = self.call("GET", "/exposures", caller, params=query)
            responses.append(resp)
            if resp["status"] != 200:
                break
            page = resp["json"]["exposures"]
            rows += page
            if not resp["json"]["has_more"] or not page:
                break
            after = f"{page[-1]['deployment_id']}/{page[-1]['advisory_id']}"
        return rows, responses

    def agree(self, rid: str, label: str) -> None:
        """The service's exposures, summary and records match the model."""
        rows, responses = self.all_exposures()
        self.same(rid, f"{label}: exposures match the model", rows, self.model.exposures(),
                  responses[-1]["request"])
        for eco in ECOSYSTEMS:
            rows, responses = self.all_exposures(ecosystem=eco)
            self.same("R2.7", f"{label}: exposures in {eco} match the model", rows,
                      self.model.exposures(ecosystem=eco), responses[-1]["request"])
        resp = self.call("GET", "/summary", "ops")
        self.expect("R1.48", f"{label}: summary matches the oracle", resp, 200, body=self.model.summary())
        for deployment_id in self.model.deployments:
            resp = self.call("GET", f"/deployments/{deployment_id}", "ops")
            self.expect("R1.40", f"{label}: deployment {deployment_id} record", resp, 200,
                        body={"deployment": self.model.deployment(deployment_id)})
        for advisory_id in self.model.advisories:
            resp = self.call("GET", f"/advisories/{advisory_id}", "ops")
            self.expect("R1.38", f"{label}: advisory {advisory_id} record", resp, 200,
                        body={"advisory": self.model.advisory_record(advisory_id)})

    def summary_day(self) -> Optional[int]:
        resp = self.call("GET", "/summary", "ops")
        return resp["json"].get("day") if isinstance(resp["json"], dict) else None

    # --- sections -----------------------------------------------------------

    def base_state(self) -> None:
        """libz 1.0.0..2.0.0 released, A1 published on libz [1.0.0, 1.2.0), d1 runs libz 1.0.0."""
        self.reset()
        for version in ("1.0.0", "1.1.0", "1.2.0", "2.0.0"):
            self.release("libz", version, 0)
        self.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], 75, 1)
        self.scan("d1", {"libz": "1.0.0"}, 2)

    def section_health(self) -> None:
        resp = self.call("GET", "/health")
        self.expect("R1.28", "health without a token", resp, 200)

    def section_reset(self) -> None:
        self.base_state()
        before = self.call("GET", "/summary", "ops")["json"]
        bad = copy.deepcopy(FIXTURE)
        bad["deployments"][0]["team_id"] = "t404"
        resp = self.client.post("/_test/reset", json=bad)
        self.record("R1.31", "reset with an unlisted team is 422", resp.status_code == 422,
                    {"path": "/_test/reset", "body": "deployment team t404"}, 422, resp.status_code)
        dup = copy.deepcopy(FIXTURE)
        dup["teams"][1]["token"] = "tok-ops"
        resp = self.client.post("/_test/reset", json=dup)
        self.record("R1.31", "reset with a repeated token is 422 (R-5)", resp.status_code == 422,
                    {"path": "/_test/reset", "body": "t2 token = ops token"}, 422, resp.status_code)
        self.expect("R1.31", "invalid reset changed nothing", self.call("GET", "/summary", "ops"), 200, body=before)
        self.reset()
        self.expect("R1.31", "after reset: day 0, nothing open", self.call("GET", "/summary", "ops"), 200,
                    body={"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0})
        self.expect("R1.31", "after reset: no releases (scan of an old release is unknown_release)",
                    self.call("POST", "/deployments/d1/scans", "scanner",
                              {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}),
                    409, "unknown_release")

    def section_matrix(self) -> None:
        """R1.32-R1.34, R2.22, R2.24: who may call what."""
        self.base_state()
        day = self.model.day
        endpoints = [
            ("POST", "/releases", ("feed",)),
            ("POST", "/advisories", ("feed",)),
            ("POST", "/advisories/A1/exploited", ("feed",)),
            ("POST", "/deployments/d1/scans", ("scanner",)),
            ("POST", "/deployments/d1/changes", ("ops",)),
            ("POST", "/tokens", ("ops",)),
            ("POST", "/plans", ("ops",)),
            ("POST", "/yanks", ("feed",)),
            ("POST", "/freezes", ("ops", "t1", "t2")),
            ("GET", "/deployments/d1", ("ops", "t1")),
            ("GET", "/exposures", ("ops", "t1", "t2")),
            ("GET", "/advisories/A1", ("ops",)),
            ("GET", "/summary", ("ops",)),
        ]
        for method, path, allowed in endpoints:
            body = {} if method == "POST" else None
            for auth, label in ((None, "no token"), ("Bearer nobody", "unknown token"),
                                (f"Basic {FIXTURE['ops_token']}", "not a Bearer header"),
                                (FIXTURE["ops_token"], "bare token"), ("Bearer", "empty bearer")):
                resp = self.call(method, path, body=body, auth=auth, key="k")
                self.expect("R1.32", f"{method} {path} with {label}", resp, 401, "unauthenticated")
            for caller in CALLERS:
                resp = self.call(method, path, caller, body=body, key="k")
                if path == "/deployments/d1" and caller == "t2":
                    self.expect("R1.34", "t2 reading t1's deployment is 404, not 403", resp, 404, "not_found")
                elif caller in allowed:
                    want = 422 if method == "POST" else 200
                    self.expect("R1.33", f"{method} {path} as {caller} is allowed", resp, want)
                else:
                    self.expect("R1.33", f"{method} {path} as {caller} is forbidden", resp, 403, "forbidden")
        self.expect("R1.34", "t1 reading t2's deployment is 404", self.call("GET", "/deployments/D9", "t1"),
                    404, "not_found")
        self.expect("R1.34", "t1 reading t2's exposures by deployment_id is 404",
                    self.call("GET", "/exposures", "t1", params={"deployment_id": "D9"}), 404, "not_found")
        self.expect("R1.33", "t2 reads its own deployment", self.call("GET", "/deployments/D9", "t2"), 200,
                    body={"deployment": self.model.deployment("D9")})
        self.expect("R1.33", "t1 sees only its own exposures", self.call("GET", "/exposures", "t1"), 200,
                    body={"exposures": self.model.exposures(team="t1"), "has_more": False})
        self.expect("R1.33", "t2 sees only its own exposures", self.call("GET", "/exposures", "t2"), 200,
                    body={"exposures": self.model.exposures(team="t2"), "has_more": False})
        self.same("R1.21", "refusals did not move the day", self.summary_day(), day)
        self.expect("R1.28", "/_test/export needs no token", self.call("GET", "/_test/export"), 200)

    def section_order(self) -> None:
        """R1.30: token, permission, path ids, body, repeated key, stale_time, state."""
        self.base_state()
        self.release("libz", "1.3.0", 10)
        first = {"package": "libz", "version": "1.4.0", "day": 10}
        self.expect("R1.36", "release with key K-order", self.call("POST", "/releases", "feed", first, key="K-order"),
                    201, body={"release": as_plain(first)})
        self.model.release("libz", "1.4.0", 10)
        broken = b'{"day": '
        cases = [
            ("token before everything", dict(method="POST", path="/advisories/NOPE/exploited", raw=broken, key=None),
             401, "unauthenticated"),
            ("permission before path ids", dict(method="POST", path="/advisories/NOPE/exploited", caller="scanner",
                                                raw=broken, key=None), 403, "forbidden"),
            ("permission before path ids (team, GET)", dict(method="GET", path="/advisories/NOPE", caller="t1"),
             403, "forbidden"),
            ("path id before body", dict(method="POST", path="/advisories/NOPE/exploited", caller="feed",
                                         raw=broken, key=None), 404, "not_found"),
            ("path id before body (scans)", dict(method="POST", path="/deployments/nope/scans", caller="scanner",
                                                 body={}), 404, "not_found"),
            ("bad path id pattern is 404 (R-4)", dict(method="POST", path="/deployments/bad!id/changes",
                                                       caller="ops", body={"day": 1}), 404, "not_found"),
            ("other team's deployment is 404", dict(method="GET", path="/deployments/D9", caller="t1"),
             404, "not_found"),
            ("body before stale_time", dict(method="POST", path="/releases", caller="feed",
                                            body={"package": "libz", "version": "1.0", "day": 1}), 422,
             "validation_failed"),
            ("missing Idempotency-Key is 422", dict(method="POST", path="/releases", caller="feed",
                                                    body={"package": "libz", "version": "9.0.0", "day": 10},
                                                    key=None), 422, "validation_failed"),
            ("Idempotency-Key of 201 characters is 422", dict(method="POST", path="/releases", caller="feed",
                                                              body={"package": "libz", "version": "9.0.0", "day": 10},
                                                              key="x" * 201), 422, "validation_failed"),
            ("malformed JSON is 422", dict(method="POST", path="/releases", caller="feed", raw=broken), 422,
             "validation_failed"),
            ("NaN is 422", dict(method="POST", path="/plans", caller="ops", raw=b'{"day": NaN, "slots": 1}'), 422,
             "validation_failed"),
            ("key reuse before stale_time", dict(method="POST", path="/releases", caller="feed",
                                                 body={"package": "libz", "version": "1.5.0", "day": 3},
                                                 key="K-order"), 409, "idempotency_key_reuse"),
            ("stale_time before state", dict(method="POST", path="/releases", caller="feed",
                                             body={"package": "libz", "version": "1.0.0", "day": 5}), 409,
             "stale_time"),
            ("stale_time before unknown team (R-6)", dict(method="POST", path="/tokens", caller="ops",
                                                          body={"team_id": "t404", "token": "new-x", "day": 3}),
             409, "stale_time"),
            ("unknown team in body is 404", dict(method="POST", path="/tokens", caller="ops",
                                                 body={"team_id": "t404", "token": "new-x", "day": 10}),
             404, "not_found"),
            ("state: already_released", dict(method="POST", path="/releases", caller="feed",
                                             body={"package": "libz", "version": "1.0.0", "day": 10}), 409,
             "already_released"),
            ("state: already_released on a later day does not move the day",
             dict(method="POST", path="/releases", caller="feed",
                  body={"package": "libz", "version": "1.0.0", "day": 50}), 409, "already_released"),
            ("state: unknown_release", dict(method="POST", path="/deployments/d1/scans", caller="scanner",
                                            body={"day": 10, "packages": [{"package": "libz", "version": "9.9.9"}]}),
             409, "unknown_release"),
            ("state: already_exists", dict(method="POST", path="/advisories", caller="feed",
                                           body={"advisory_id": "A1", "package": "libz",
                                                 "ranges": [{"introduced": None, "fixed": None}],
                                                 "severity": 1, "likelihood": 1, "day": 10}), 409, "already_exists"),
            ("422 on a later day does not move the day", dict(method="POST", path="/plans", caller="ops",
                                                             body={"day": 60, "slots": 1001}), 422,
             "validation_failed"),
            ("unknown route is 404 (R-11)", dict(method="GET", path="/nothing-here", caller="ops"), 404, "not_found"),
            ("wrong method is 405 (R-11)", dict(method="GET", path="/releases", caller="feed"), 405,
             "method_not_allowed"),
        ]
        for name, kwargs, status, code in cases:
            self.expect("R1.30", name, self.call(**kwargs), status, code)
        self.same("R1.21", "refusals left the highest day at 10", self.summary_day(), 10)
        self.expect("R1.30", "exploited with a stale day is stale_time",
                    self.call("POST", "/advisories/A1/exploited", "feed", {"day": 4}), 409, "stale_time")
        self.exploit("A1", 10)
        self.expect("R1.38", "flagging twice is already_exploited",
                    self.call("POST", "/advisories/A1/exploited", "feed", {"day": 10}), 409, "already_exploited")
        resp = self.call("POST", "/plans", "ops", {"day": 10, "slots": 0})
        self.expect("R1.45", "plan with 0 slots", resp, 201, body={"plan": {"day": 10, "slots": 0, "upgrades": []}})
        self.expect("R1.45", "second plan for the day is already_planned",
                    self.call("POST", "/plans", "ops", {"day": 10, "slots": 3}), 409, "already_planned")
        self.expect("R1.30", "plan for an earlier day is stale_time",
                    self.call("POST", "/plans", "ops", {"day": 9, "slots": 3}), 409, "stale_time")
        self.agree("R1.30", "after the error-order checks")

    def section_tokens(self) -> None:
        """R1.35 and R-6: new tokens."""
        self.base_state()
        release = {"package": "libz", "version": "3.0.0", "day": 3}
        first = self.call("POST", "/releases", "feed", release, key="K-feed")
        self.expect("R1.36", "feed release before rotation", first, 201, body={"release": as_plain(release)})
        self.model.release("libz", "3.0.0", 3)

        resp = self.call("POST", "/tokens", "ops", {"team_id": "t1", "token": "t1-new", "day": 4})
        self.expect("R1.35", "new team token", resp, 200, body={"token": {"team_id": "t1", "day": 4}})
        self.model.accept(4)
        self.record("R1.35", "the answer does not repeat the token", "t1-new" not in json.dumps(resp["json"]),
                    resp["request"], "no t1-new in body", resp["json"])
        old = self.tokens["t1"]
        self.tokens["t1"] = "t1-new"
        self.expect("R1.35", "old team token is now unknown",
                    self.call("GET", "/exposures", auth=f"Bearer {old}"), 401, "unauthenticated")
        self.expect("R1.35", "new team token acts as t1", self.call("GET", "/deployments/d1", "t1"), 200,
                    body={"deployment": self.model.deployment("d1")})

        resp = self.call("POST", "/tokens", "ops", {"role": "feed", "token": "feed-new", "day": 5})
        self.expect("R1.35", "new feed token", resp, 200, body={"token": {"role": "feed", "day": 5}})
        self.model.accept(5)
        old_feed = self.tokens["feed"]
        self.tokens["feed"] = "feed-new"
        self.expect("R1.35", "old feed token is unknown",
                    self.call("POST", "/releases", auth=f"Bearer {old_feed}",
                              body={"package": "libz", "version": "3.1.0", "day": 5}), 401, "unauthenticated")
        self.expect("R1.51", "keys survive a rotation: replay with the new token",
                    self.call("POST", "/releases", "feed", release, key="K-feed"), 201, body={"release": as_plain(release)})
        self.expect("R1.51", "keys survive a rotation: other body is key reuse",
                    self.call("POST", "/releases", "feed", {**release, "version": "3.0.1"}, key="K-feed"),
                    409, "idempotency_key_reuse")

        resp = self.call("POST", "/tokens", "ops", {"role": "scanner", "token": "scan-new", "day": 5})
        self.expect("R1.35", "new scanner token", resp, 200, body={"token": {"role": "scanner", "day": 5}})
        self.tokens["scanner"] = "scan-new"
        for token, label in (("t1-new", "a token another caller holds"), ("tok-t1", "a token t1 once held"),
                             ("tok-t2", "t2's own current token"), ("tok-ops", "ops's token"),
                             (old_feed, "the feed's old token")):
            self.expect("R1.35", f"token_taken: {label}",
                        self.call("POST", "/tokens", "ops", {"team_id": "t2", "token": token, "day": 5}),
                        409, "token_taken")
        self.expect("R1.35", "role ops is 422", self.call("POST", "/tokens", "ops",
                                                          {"role": "ops", "token": "z1", "day": 5}),
                    422, "validation_failed")
        self.expect("R1.35", "both role and team_id is 422",
                    self.call("POST", "/tokens", "ops", {"role": "feed", "team_id": "t1", "token": "z2", "day": 5}),
                    422, "validation_failed")
        self.expect("R1.35", "unknown team is 404", self.call("POST", "/tokens", "ops",
                                                              {"team_id": "t404", "token": "z3", "day": 5}),
                    404, "not_found")
        self.expect("R1.35", "the refused token is still free afterwards",
                    self.call("POST", "/tokens", "ops", {"team_id": "t2", "token": "z3", "day": 5}), 200,
                    body={"token": {"team_id": "t2", "day": 5}})
        self.tokens["t2"] = "z3"
        self.expect("R1.33", "t2's new token reads t2's deployment", self.call("GET", "/deployments/D9", "t2"),
                    200, body={"deployment": self.model.deployment("D9")})
        self.expect("R1.33", "t2's new token still gets 404 for t1's deployment",
                    self.call("GET", "/deployments/d1", "t2"), 404, "not_found")
        self.agree("R1.35", "after rotations")

    def section_idempotency(self) -> None:
        """R1.50-R1.51 and R-8."""
        self.base_state()
        dup = {"package": "libz", "version": "1.0.0", "day": 3}
        first = self.call("POST", "/releases", "feed", dup, key="K-refusal")
        self.expect("R1.51", "a refusal (already_released)", first, 409, "already_released")
        self.expect("R1.51", "replaying a refusal returns it again",
                    self.call("POST", "/releases", "feed", dup, key="K-refusal"), 409, body=first["json"])
        self.same("R1.21", "the refusal did not move the day", self.summary_day(), 2)

        body = {"package": "libz", "version": "4.0.0", "day": 3}
        first = self.call("POST", "/releases", "feed", body, key="K-ok")
        self.expect("R1.36", "release 4.0.0", first, 201, body={"release": as_plain(body)})
        self.model.release("libz", "4.0.0", 3)
        self.expect("R1.51", "replay returns the first answer",
                    self.call("POST", "/releases", "feed", body, key="K-ok"), 201, body=first["json"])
        reordered = b'{"day": 3,   "version": "4.0.0", "package": "libz"}'
        self.expect("R1.51", "replay with keys reordered is the same body (R-8)",
                    self.call("POST", "/releases", "feed", raw=reordered, key="K-ok"), 201, body=first["json"])
        self.expect("R1.51", "a new key for the same release proves only one was made",
                    self.call("POST", "/releases", "feed", body), 409, "already_released")
        self.expect("R1.51", "same key, other body", self.call("POST", "/releases", "feed",
                                                                {**body, "version": "4.0.1"}, key="K-ok"),
                    409, "idempotency_key_reuse")
        self.expect("R1.51", "same key, other path", self.call("POST", "/advisories/A1/exploited", "feed",
                                                                {"day": 3}, key="K-ok"),
                    409, "idempotency_key_reuse")
        self.expect("R1.51", "keys are per caller: scanner may use the feed's key",
                    self.call("POST", "/deployments/d2/scans", "scanner",
                              {"day": 3, "packages": [{"package": "libz", "version": "4.0.0"}]}, key="K-ok"),
                    200)
        self.model.scan("d2", [{"package": "libz", "version": "4.0.0"}], 3)

        self.release("libz", "5.0.0", 20)
        self.expect("R1.51", "replay after the day moved on still answers (not stale_time)",
                    self.call("POST", "/releases", "feed", body, key="K-ok"), 201, body=first["json"])
        stale = self.call("POST", "/releases", "feed", {"package": "libz", "version": "6.0.0", "day": 4},
                          key="K-stale")
        self.expect("R1.20", "stale release", stale, 409, "stale_time")
        self.expect("R1.51", "a stale_time refusal replays", self.call(
            "POST", "/releases", "feed", {"package": "libz", "version": "6.0.0", "day": 4}, key="K-stale"),
            409, body=stale["json"])

        bad = self.call("POST", "/releases", "feed", {"package": "libz", "version": "x", "day": 20}, key="K-422")
        self.expect("R1.50", "422 at the body step", bad, 422, "validation_failed")
        self.expect("R1.50", "a body-step 422 is not recorded: the key is still free (R-8)",
                    self.call("POST", "/releases", "feed", {"package": "libz", "version": "6.0.0", "day": 20},
                              key="K-422"), 201)
        self.model.release("libz", "6.0.0", 20)
        self.expect("R1.50", "an Idempotency-Key of 200 characters is accepted",
                    self.call("POST", "/releases", "feed", {"package": "libz", "version": "6.1.0", "day": 20},
                              key="y" * 200), 201)
        self.model.release("libz", "6.1.0", 20)

        plan = {"day": 21, "slots": 2}
        first = self.call("POST", "/plans", "ops", plan, key="K-plan")
        self.expect("R1.45", "plan for day 21", first, 201)
        self.model.accept(21)
        self.expect("R1.51", "plan replay returns the same plan",
                    self.call("POST", "/plans", "ops", plan, key="K-plan"), 201, body=first["json"])
        self.expect("R1.45", "a new key for the same day is already_planned",
                    self.call("POST", "/plans", "ops", plan), 409, "already_planned")
        self.check_plan(first["json"], plan["day"], plan["slots"])
        self.agree("R1.51", "after idempotency checks")

    def check_plan(self, answer: Any, day: int, slots: int) -> None:
        """Rules 3 and 4 as stage 2 states them (R2.19-R2.21, R2.23, R2.25, R2-4, R2-5)."""
        plan = answer.get("plan") if isinstance(answer, dict) else None
        if not self.record("R1.45", f"plan {day} echoes day and slots",
                           isinstance(plan, dict) and plan.get("day") == day and plan.get("slots") == slots
                           and isinstance(plan.get("upgrades"), list), {"day": day, "slots": slots},
                           "day/slots/upgrades", answer):
            return
        model = self.model
        problems, done, groups, used = [], set(), set(), 0
        for up in plan["upgrades"]:
            if not isinstance(up, dict) or set(up) != {"deployment_id", "ecosystem", "package", "version"}:
                problems.append(f"{up}: an upgrade has exactly deployment_id, ecosystem, package, version")
                continue
            d, pkg, version = up["deployment_id"], (up["ecosystem"], up["package"]), up["version"]
            row = model.deployments.get(d)
            running = row["packages"].get(pkg) if row else None
            if row is None or day % 7 not in row["windows"]:
                problems.append(f"{up}: outside windows")
            elif model.frozen(d, day):
                problems.append(f"{up}: deployment frozen on day {day}")
            elif running is None:
                problems.append(f"{up}: package not run")
            elif version not in model.releases.get(pkg, ()):
                problems.append(f"{up}: not a release as released")
            elif version in model.yanked.get(pkg, ()):
                problems.append(f"{up}: yanked release")
            elif not order(pkg[0], running) < order(pkg[0], version):
                problems.append(f"{up}: not newer than {running}")
            if (d, pkg) in done:
                problems.append(f"{up}: second upgrade of {(d, pkg)}")
            done.add((d, pkg))
            if pkg[0] == "plain":
                used += 1
            else:
                group = (pkg, order(pkg[0], version) if pkg[0] in ECOSYSTEMS else version)
                if group not in groups:
                    groups.add(group)
                    used += 1
        if used > slots:
            problems.append(f"{used} slots used > {slots}")
        for row in model.exposures():
            d, pkg = row["deployment_id"], (row["ecosystem"], row["package"])
            if (d, pkg) in done or day % 7 not in model.deployments[d]["windows"] or model.frozen(d, day):
                continue
            ranges = model.advisories[row["advisory_id"]]["ranges"]
            closers = [v for v in model.releases.get(pkg, ())
                       if v not in model.yanked.get(pkg, ())
                       and order(pkg[0], v) > order(pkg[0], row["version"]) and not inside(pkg[0], v, ranges)]
            free = [v for v in closers if pkg[0] != "plain" and (pkg, order(pkg[0], v)) in groups]
            if free:
                problems.append(f"rule 4 (R2-5): {d} {pkg} -> {free[0]} joins a slot already in the plan "
                                f"and would close {row['advisory_id']}")
                break
            if closers and used < slots:
                problems.append(f"rule 4: {d} {pkg} -> {closers[0]} would close {row['advisory_id']} "
                                f"with {slots - used} slot(s) left")
                break
        self.record("R2.21", f"plan {day} follows rules 3 and 4 with slots", not problems,
                    {"day": day, "slots": slots}, "no violations", problems or plan)

    def section_lifecycle(self) -> None:
        """R1.42, R1.43, R-10, R1.6, R1.41, R1.2."""
        self.base_state()                              # d1 runs libz 1.0.0 from day 2; A1 [1.0.0,1.2.0) sev 75
        self.same("R1.42", "opened through a scan on day 2", [(r["opened_day"], r["fix_by"])
                  for r in self.call("GET", "/exposures", "ops")["json"]["exposures"]], [(2, 32)])
        self.scan("d2", {"libz": "1.1.0"}, 3)
        self.advisory("A2", "libz", [{"introduced": None, "fixed": "1.1.5"}], 95, 4)   # d1, d2 open on day 4
        self.agree("R1.42", "opened through publication on day 4")
        for severity, offset in ((100, 7), (90, 7), (89, 30), (70, 30), (69, 90), (40, 90), (39, 180), (0, 180)):
            advisory_id = f"S{severity:03d}"
            self.advisory(advisory_id, "libz", [{"introduced": "1.0.0", "fixed": None}], severity, 5)
            shown = self.call("GET", "/exposures", "ops", params={"deployment_id": "d1", "limit": 500})["json"]
            got = [r.get("fix_by") for r in shown["exposures"] if r.get("advisory_id") == advisory_id]
            self.same("R1.43", f"severity {severity}: fix_by = opened_day 5 + {offset}", got, [5 + offset])
        self.advisory("M1", "libz", [{"introduced": "0.1.0", "fixed": "0.2.0"},
                                     {"introduced": "1.1.0", "fixed": "1.1.1"}], 50, 5)
        self.agree("R1.43", "second range catches d2 only; severity bands")

        self.scan("d1", {"libz": "1.1.0"}, 6)          # still inside A1: same exposure (R-10)
        self.agree("R-10", "rescan inside the range keeps opened_day, shows the new version")
        self.change("d1", {"day": 7, "criticality": 5, "windows": [1, 2]})
        self.agree("R1.6", "a change does not move fix_by; weights use the new criticality")
        self.scan("d1", {"libz": "1.2.0"}, 8)          # leaves A1
        self.agree("R1.42", "exposure closes when the version leaves the ranges")
        self.scan("d1", {"libz": "1.0.0"}, 9)          # back inside: a new exposure
        shown = self.call("GET", "/exposures", "t1", params={"deployment_id": "d1"})["json"]["exposures"]
        reopened = [r for r in shown if r.get("advisory_id") == "A1"]
        self.same("R1.42", "reopened exposure has a new opened_day and fix_by",
                  [(r["opened_day"], r["fix_by"]) for r in reopened], [(9, 39)])
        self.agree("R1.42", "after reopening")
        self.exploit("A2", 10)
        self.agree("R1.43", "exploited flag and ×10 weight")
        self.release("libz", "1.0.1", 39)
        self.agree("R1.43", "day 39 = fix_by of the reopened A1: not overdue yet")
        self.release("libz", "1.0.2", 40)
        self.agree("R1.43", "day 40 > fix_by: overdue and ×5 weight")

        self.scan("D9", {"libz": "1.0.0"}, 40)
        resp = self.call("POST", "/plans", "ops", {"day": 41, "slots": 1000})
        self.expect("R1.45", "plan day 41", resp, 201)
        self.model.accept(41)
        self.check_plan(resp["json"], 41, 1000)
        self.expect("R1.2", "a plan changes nothing a deployment runs",
                    self.call("GET", "/deployments/D9", "ops"), 200, body={"deployment": self.model.deployment("D9")})
        self.scan("d2", {}, 41)
        self.agree("R1.39", "an empty scan runs nothing and closes its exposures")
        self.release("zz-top", "1.0.0", 41)
        self.release("aa-lib", "0.0.1", 41)
        self.scan("d10", {"zz-top": "1.0.0", "libz": "2.0.0", "aa-lib": "0.0.1"}, 41)
        self.agree("R1.40", "packages in package order")

    def section_pagination(self) -> None:
        """R1.44 and R-7."""
        self.reset()
        self.release("pkg", "1.0.0", 0)
        for d in ("d1", "d10", "d2", "D9"):
            self.scan(d, {"pkg": "1.0.0"}, 0)
        for n in range(1, 31):
            self.advisory(f"A{n}", "pkg", [{"introduced": None, "fixed": None}], n * 3, 1)
        want = self.model.exposures()                 # 120 rows: past the default limit of 100
        resp = self.call("GET", "/exposures", "ops")
        self.expect("R1.44", "default limit is 100 with has_more", resp, 200,
                    body={"exposures": want[:100], "has_more": True})
        rows, after, pages = [], None, 0
        while pages < 40:
            pages += 1
            resp = self.call("GET", "/exposures", "ops", params={"limit": 7, **({"after": after} if after else {})})
            if resp["status"] != 200:
                break
            rows += resp["json"]["exposures"]
            if not resp["json"]["has_more"]:
                break
            after = f"{rows[-1]['deployment_id']}/{rows[-1]['advisory_id']}"
        self.same("R1.44", "pages of 7 joined are the whole list in string order", rows, want)
        self.same("R1.27", "order is by code point (D9 < d1 < d10 < d2; A1 < A10 < A2)",
                  [(r["deployment_id"], r["advisory_id"]) for r in want[:3]], [("D9", "A1"), ("D9", "A10"), ("D9", "A11")])
        self.expect("R1.44", "limit 500 returns all, has_more false", self.call(
            "GET", "/exposures", "ops", params={"limit": 500}), 200, body={"exposures": want, "has_more": False})
        self.expect("R1.44", "after a position that is not an exposure (R-7)", self.call(
            "GET", "/exposures", "ops", params={"after": "d10/A5", "limit": 3}), 200,
            body={"exposures": [r for r in want if (r["deployment_id"], r["advisory_id"]) > ("d10", "A5")][:3],
                  "has_more": True})
        self.expect("R1.44", "after the last row is empty", self.call(
            "GET", "/exposures", "ops", params={"after": "zz/zz"}), 200, body={"exposures": [], "has_more": False})
        self.expect("R1.44", "deployment_id filter", self.call(
            "GET", "/exposures", "ops", params={"deployment_id": "d10", "limit": 500}), 200,
            body={"exposures": self.model.exposures(deployment_id="d10"), "has_more": False})
        self.expect("R1.44", "team t2 sees only D9", self.call("GET", "/exposures", "t2", params={"limit": 500}),
                    200, body={"exposures": self.model.exposures(team="t2"), "has_more": False})
        self.expect("R1.44", "team t1 pages after D9 rows it cannot see", self.call(
            "GET", "/exposures", "t1", params={"limit": 2}), 200,
            body={"exposures": self.model.exposures(team="t1")[:2], "has_more": True})
        bad = [({"limit": "0"}, 422, "validation_failed"), ({"limit": "501"}, 422, "validation_failed"),
               ({"limit": "ten"}, 422, "validation_failed"), ({"limit": "-1"}, 422, "validation_failed"),
               ({"after": "d1"}, 422, "validation_failed"), ({"after": "d1/A1/x"}, 422, "validation_failed"),
               ({"after": "d 1/A1"}, 422, "validation_failed"), ({"page": "2"}, 422, "validation_failed"),
               ({"limit": "0", "deployment_id": "nope"}, 422, "validation_failed"),
               ({"deployment_id": "nope"}, 404, "not_found"), ({"deployment_id": "bad!id"}, 404, "not_found")]
        for params, status, code in bad:
            self.expect("R1.44", f"exposures query {params}", self.call("GET", "/exposures", "ops", params=params),
                        status, code)
        self.expect("R1.44", "repeated limit is 422 (R-7)",
                    self.call("GET", "/exposures", "ops", params=[("limit", "5"), ("limit", "6")]),
                    422, "validation_failed")
        self.agree("R1.48", "120 open exposures")

    # --- stage 2 ----------------------------------------------------------------

    def section_ecosystems(self) -> None:
        """R2.2-R2.7, R2-1: one name in four ecosystems is four packages."""
        self.reset()
        for eco, version in (("plain", "1.0.0"), ("wren", "1.0.0"), ("heron", "1.0"), ("crane", "1.0")):
            self.release((eco, "libz"), version, 0)
        self.release("aa", "1.0.0", 0)
        for eco, version in (("plain", "2.0.0"), ("wren", "2.0.0"), ("heron", "2.0"), ("crane", "2.0")):
            self.release((eco, "libz"), version, 0)
        self.expect("R2.5", "release without ecosystem answers ecosystem plain",
                    self.call("POST", "/releases", "feed", {"package": "bb", "version": "1.0.0", "day": 0}),
                    201, body={"release": {"ecosystem": "plain", "package": "bb", "version": "1.0.0", "day": 0}})
        self.model.release("bb", "1.0.0", 0)
        self.scan("d1", {("wren", "libz"): "1.0.0", "libz": "1.0.0", ("crane", "libz"): "1.0",
                         "aa": "1.0.0", ("heron", "libz"): "1.0"}, 1, rid="R2.6")
        self.scan("D9", {("heron", "libz"): "1.0", ("plain", "aa"): "1.0.0"}, 1)
        self.scan("d10", {("crane", "libz"): "2.0"}, 1)
        for n, (eco, fixed) in enumerate((("plain", "2.0.0"), ("wren", "2.0.0"), ("heron", "2.0"),
                                          ("crane", "2.0")), start=1):
            self.advisory(f"E{n}", (eco, "libz"), [{"introduced": None, "fixed": fixed}], 60 + n, 2)
        self.agree("R2.4", "each advisory reaches only its own ecosystem's libz")
        for eco in ECOSYSTEMS:
            self.expect("R2.7", f"t2's exposures in {eco}", self.call("GET", "/exposures", "t2",
                                                                       params={"ecosystem": eco}), 200,
                        body={"exposures": self.model.exposures(team="t2", ecosystem=eco), "has_more": False})
        self.expect("R2.7", "deployment and ecosystem filters together", self.call(
            "GET", "/exposures", "ops", params={"deployment_id": "d1", "ecosystem": "heron"}), 200,
            body={"exposures": self.model.exposures(deployment_id="d1", ecosystem="heron"), "has_more": False})
        for value in ("", "Heron", "npm", "plain ", "PLAIN"):
            self.expect("R2.7", f"ecosystem query {value!r} is 422", self.call(
                "GET", "/exposures", "ops", params={"ecosystem": value}), 422, "validation_failed")
        self.expect("R2.7", "repeated ecosystem query is 422", self.call(
            "GET", "/exposures", "ops", params=[("ecosystem", "plain"), ("ecosystem", "plain")]),
            422, "validation_failed")
        for value in (None, "", "npm", "Plain", 1, ["heron"], {"name": "heron"}):
            self.expect("R2.3", f"release with ecosystem {value!r} is 422", self.call(
                "POST", "/releases", "feed", {"ecosystem": value, "package": "cc", "version": "1.0.0", "day": 2}),
                422, "validation_failed")
            self.expect("R2.3", f"advisory with ecosystem {value!r} is 422", self.call(
                "POST", "/advisories", "feed", {"advisory_id": "BAD", "ecosystem": value, "package": "libz",
                                                "ranges": [{"introduced": None, "fixed": None}],
                                                "severity": 1, "likelihood": 1, "day": 2}),
                422, "validation_failed")
            self.expect("R2.3", f"scan entry with ecosystem {value!r} is 422", self.call(
                "POST", "/deployments/d2/scans", "scanner",
                {"day": 2, "packages": [{"ecosystem": value, "package": "libz", "version": "1.0.0"}]}),
                422, "validation_failed")
        self.expect("R2.2", "a scan naming one package twice (plain, implicit and explicit) is 422", self.call(
            "POST", "/deployments/d2/scans", "scanner",
            {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"},
                                    {"ecosystem": "plain", "package": "libz", "version": "2.0.0"}]}),
            422, "validation_failed")
        self.expect("R2.4", "already_released is per ecosystem", self.call(
            "POST", "/releases", "feed", {"ecosystem": "wren", "package": "libz", "version": "2.0.0", "day": 2}),
            409, "already_released")
        self.expect("R2.4", "plain aa's release is unknown to crane aa", self.call(
            "POST", "/deployments/d2/scans", "scanner",
            {"day": 2, "packages": [{"ecosystem": "crane", "package": "aa", "version": "1.0"}]}),
            409, "unknown_release")
        self.plan(3, 1000, "(one closing upgrade per ecosystem)")
        self.agree("R2.5", "after the plan")

    def section_versions(self) -> None:
        """R2.8-R2.18, R2-2, R2-3: version text, order and sameness over HTTP."""
        self.reset()
        self.release(("heron", "libz"), "2.0", 0, rid="R2.15")
        self.release(("wren", "libz"), "1.0.0-alpha", 0, rid="R2.13")
        self.release(("wren", "libz"), "1.0.0-1", 0, rid="R2.13")
        self.release(("wren", "libz"), "1.0.0+exp.7", 0, rid="R2.13")
        self.release(("crane", "libz"), "1.2", 0, rid="R2.17")
        self.release(("crane", "libz"), "2:0.9~rc1-1", 0, rid="R2.17")
        self.release(("crane", "libz"), "1." + "a" * 62, 0, rid="R2.8")
        self.release(("heron", "libz"), "1!0.3", 0, rid="R2.15")
        self.release(("heron", "libz"), "2.0.post3", 0, rid="R2.15")
        self.release(("heron", "libz"), "2.0rc1", 0, rid="R2.15")
        for eco, version, label in (("heron", "2.0.0", "2.0 == 2.0.0"), ("heron", "2.0.0.0.0", "zeros pad"),
                                    ("heron", "0!2.0", "epoch 0"), ("wren", "1.0.0+other", "build ignored"),
                                    ("wren", "1.0.0", "build ignored, no build"),
                                    ("crane", "1.2-0", "missing revision is 0"),
                                    ("crane", "01.2", "leading zeros"), ("crane", "0:1.2", "epoch 0")):
            self.expect("R2.9", f"{eco} {version}: the same version ({label}) is already_released", self.call(
                "POST", "/releases", "feed", {"ecosystem": eco, "package": "libz", "version": version, "day": 0}),
                409, "already_released")
        bad = [("plain", "1.0"), ("plain", "1.0.0-rc.1"), ("plain", "01.0.0"), ("wren", "1.0"),
               ("wren", "1.0.0-01"), ("wren", "1.0.0-"), ("wren", "1.0.0-a..b"), ("heron", "1.0.0-1"),
               ("heron", "1.2.3.4.5.6"), ("heron", "2.0RC1"), ("heron", "01!1.0"), ("heron", "1.0a1.post1"),
               ("crane", "1.0-rc-1"), ("crane", "a1"), ("crane", "1:2:3"), ("crane", "1.1234567890"),
               ("crane", "1_0"), ("crane", "1." + "a" * 63), ("wren", "1.0.0-" + "a" * 59),
               ("heron", "999999999!999999999.999999999.999999999.999999999.999999999.post99")]
        for eco, version in bad:
            self.expect("R2.8", f"{eco} {version[:30]!r} ({len(version)} chars) is not a version: 422", self.call(
                "POST", "/releases", "feed", {"ecosystem": eco, "package": "libz", "version": version, "day": 0}),
                422, "validation_failed")
            self.expect("R2.8", f"scan of {eco} {version[:30]!r} is 422", self.call(
                "POST", "/deployments/d1/scans", "scanner",
                {"day": 0, "packages": [{"ecosystem": eco, "package": "libz", "version": version}]}),
                422, "validation_failed")
        self.expect("R2.8", "a range bound in another ecosystem's text is 422", self.call(
            "POST", "/advisories", "feed", {"advisory_id": "X", "ecosystem": "crane", "package": "libz",
                                            "ranges": [{"introduced": "1.0-a-b", "fixed": None}],
                                            "severity": 1, "likelihood": 1, "day": 0}), 422, "validation_failed")
        self.expect("R2.9", "a range whose bounds are the same version is 422 (introduced not older)", self.call(
            "POST", "/advisories", "feed", {"advisory_id": "X", "ecosystem": "heron", "package": "libz",
                                            "ranges": [{"introduced": "2.0", "fixed": "2.0.0"}],
                                            "severity": 1, "likelihood": 1, "day": 0}), 422, "validation_failed")
        # A scan may write a released version another way; records keep the text as scanned (R2.10).
        self.scan("d1", {("heron", "libz"): "2.0.0", ("crane", "libz"): "1.2-0", ("wren", "libz"): "1.0.0-alpha"},
                  1, rid="R2.10")
        self.scan("D9", {("wren", "libz"): "1.0.0+zzz", ("crane", "libz"): "2:0.9~rc1-1"}, 1, rid="R2.10")
        self.expect("R2.9", "scan of an unreleased heron version is unknown_release", self.call(
            "POST", "/deployments/d2/scans", "scanner",
            {"day": 1, "packages": [{"ecosystem": "heron", "package": "libz", "version": "2.0.post2"}]}),
            409, "unknown_release")
        # Orders: heron .dev < a < b < rc < none < .post; crane ~; wren numeric > alphanumeric.
        self.advisory("H1", ("heron", "libz"), [{"introduced": "2.0rc1", "fixed": "2.0.post3"}], 80, 2, rid="R2.16")
        self.advisory("H2", ("heron", "libz"), [{"introduced": "2.0.post3", "fixed": None}], 50, 2, rid="R2.16")
        self.advisory("C1", ("crane", "libz"), [{"introduced": "1.2~", "fixed": "1.2a"}], 80, 2, rid="R2.18")
        self.advisory("C2", ("crane", "libz"), [{"introduced": "1:0", "fixed": None}], 30, 2, rid="R2.18")
        self.advisory("W1", ("wren", "libz"), [{"introduced": None, "fixed": "1.0.0-1"}], 95, 2, rid="R2.14")
        self.advisory("W2", ("wren", "libz"), [{"introduced": "1.0.0-alpha.beta", "fixed": "1.0.0-0"}], 40, 2,
                      rid="R2.14")
        self.agree("R2.16", "exposures follow each ecosystem's order")
        self.plan(3, 1000, "(oldest closers in ecosystem order)")
        self.agree("R2.10", "texts kept as written")

    def section_slots(self) -> None:
        """R2.19-R2.21, R2-4, R2-5: one slot per non-plain package and version."""
        self.reset()
        for eco, versions in (("heron", ("1.0", "2.0", "2.1")), ("crane", ("1.0", "2.0")),
                              ("plain", ("1.0.0", "2.0.0"))):
            for version in versions:
                self.release((eco, "libz"), version, 0)
        for d in ("d1", "D9", "d10", "d2"):
            self.scan(d, {("heron", "libz"): "1.0", ("crane", "libz"): "1.0", ("plain", "libz"): "1.0.0"}, 0)
        self.advisory("H", ("heron", "libz"), [{"introduced": None, "fixed": "2.0"}], 80, 0)
        self.advisory("C", ("crane", "libz"), [{"introduced": None, "fixed": "2.0"}], 80, 0)
        self.advisory("P", ("plain", "libz"), [{"introduced": None, "fixed": "2.0.0"}], 80, 0)
        # Day 1: d1 and D9 are in a window; d10 and d2 are not.
        self.plan(1, 1, "(one shared slot covers two deployments)")
        self.plan(2, 2, "(two slots)")
        self.plan(3, 3, "(three slots; d2 is in a window on day 3)")
        resp = self.call("POST", "/plans", "ops", {"day": 4, "slots": 2})
        self.expect("R1.45", "plan day 4 slots 2", resp, 201)
        self.model.accept(4)
        self.check_plan(resp["json"], 4, 2)
        ups = (resp["json"] or {}).get("plan", {}).get("upgrades", []) if isinstance(resp["json"], dict) else []
        heron = sorted(u["deployment_id"] for u in ups if u.get("ecosystem") == "heron")
        crane = sorted(u["deployment_id"] for u in ups if u.get("ecosystem") == "crane")
        plain = [u for u in ups if u.get("ecosystem") == "plain"]
        self.record("R2.19", "day 4, 2 slots: shared non-plain slots fill every allowed deployment",
                    all(len(group) in (0, 3) for group in (heron, crane)) and len(plain) <= 2,
                    {"day": 4, "slots": 2}, "heron/crane on all of d1, d2, D9 when chosen", ups)

    def section_yanks(self) -> None:
        """R2.22, R2.23, R2-2."""
        self.base_state()                              # plain libz 1.0.0, 1.1.0, 1.2.0, 2.0.0; d1 on A1
        self.yank("libz", "1.2.0", 3)
        self.expect("R2.22", "yanking again is already_yanked", self.call(
            "POST", "/yanks", "feed", {"package": "libz", "version": "1.2.0", "day": 3}), 409, "already_yanked")
        self.expect("R2.22", "an unreleased version is unknown_release", self.call(
            "POST", "/yanks", "feed", {"package": "libz", "version": "9.9.9", "day": 3}), 409, "unknown_release")
        self.expect("R2.22", "the release exists only in plain: heron is unknown_release", self.call(
            "POST", "/yanks", "feed", {"ecosystem": "heron", "package": "libz", "version": "1.1", "day": 3}),
            409, "unknown_release")
        for body, label in (({"package": "libz", "version": "1.1", "day": 3}, "plain text 1.1"),
                            ({"package": "libz", "version": "1.1.0", "day": -1}, "negative day"),
                            ({"package": "libz", "version": "1.1.0"}, "no day"),
                            ({"package": "libz", "version": "1.1.0", "day": 3, "x": 1}, "extra field"),
                            ({"ecosystem": None, "package": "libz", "version": "1.1.0", "day": 3}, "null ecosystem")):
            self.expect("R2.22", f"yank with {label} is 422", self.call("POST", "/yanks", "feed", body),
                        422, "validation_failed")
        self.expect("R2.22", "a stale yank is stale_time", self.call(
            "POST", "/yanks", "feed", {"package": "libz", "version": "1.1.0", "day": 2}), 409, "stale_time")
        self.release(("heron", "libz"), "2.0", 3)
        resp = self.yank(("heron", "libz"), "2.0.0", 3, key="K-yank")
        self.expect("R1.51", "a yank replays", self.call(
            "POST", "/yanks", "feed", {"ecosystem": "heron", "package": "libz", "version": "2.0.0", "day": 3},
            key="K-yank"), 200, body=resp["json"])
        self.expect("R2.22", "the same version written another way is already_yanked", self.call(
            "POST", "/yanks", "feed", {"ecosystem": "heron", "package": "libz", "version": "2", "day": 3}),
            409, "already_yanked")
        self.scan("d2", {"libz": "1.2.0"}, 3, rid="R2.23")        # a scan may report a yanked release
        self.plan(4, 1000, "(no upgrade to a yanked release)")
        self.agree("R2.23", "after yanks")

    def section_freezes(self) -> None:
        """R2.24, R2.25, R2-6."""
        self.base_state()                              # d1 runs libz 1.0.0, open on A1 [1.0.0, 1.2.0)
        self.scan("D9", {"libz": "1.0.0"}, 2)
        self.freeze("t1", "d1", 3, 5, 2)
        self.freeze("ops", "D9", 4, 4, 2)
        self.freeze("t2", "D9", 10, 12, 2, key="K-freeze")
        self.expect("R1.51", "a freeze replays", self.call(
            "POST", "/freezes", "t2", {"deployment_id": "D9", "from": 10, "until": 12, "day": 2}, key="K-freeze"),
            201, body={"freeze": {"deployment_id": "D9", "from": 10, "until": 12, "day": 2}})
        for caller, body, status, code, label in (
                ("t2", {"deployment_id": "d1", "from": 3, "until": 3, "day": 2}, 404, "not_found",
                 "another team's deployment"),
                ("ops", {"deployment_id": "nope", "from": 3, "until": 3, "day": 2}, 404, "not_found",
                 "unknown deployment"),
                ("feed", {"deployment_id": "d1", "from": 3, "until": 3, "day": 2}, 403, "forbidden", "the feed"),
                ("scanner", {"deployment_id": "d1", "from": 3, "until": 3, "day": 2}, 403, "forbidden",
                 "the scanner"),
                ("ops", {"deployment_id": "bad!id", "from": 3, "until": 3, "day": 2}, 422, "validation_failed",
                 "a deployment_id breaking the pattern (R2-6)"),
                ("ops", {"deployment_id": "d1", "from": 1, "until": 3, "day": 2}, 422, "validation_failed",
                 "from before day"),
                ("ops", {"deployment_id": "d1", "from": 4, "until": 3, "day": 2}, 422, "validation_failed",
                 "until before from"),
                ("ops", {"deployment_id": "d1", "from": 3, "until": 3, "day": 2, "x": 0}, 422,
                 "validation_failed", "an extra field"),
                ("ops", {"deployment_id": "d1", "from": 3.0, "until": 3, "day": 2}, 422, "validation_failed",
                 "a float day"),
                ("ops", {"deployment_id": "d1", "until": 3, "day": 2}, 422, "validation_failed", "no from"),
                ("t1", {"deployment_id": "d1", "from": 1, "until": 1, "day": 1}, 409, "stale_time",
                 "an earlier day"),
                ("t2", {"deployment_id": "d1", "from": 2, "until": 2, "day": 1}, 409, "stale_time",
                 "stale_time before state (R2-6)")):
            self.expect("R2.24", f"freeze by {caller}: {label}", self.call("POST", "/freezes", caller, body),
                        status, code)
        self.plan(3, 1000, "(d1 frozen 3..5)")
        self.plan(4, 1000, "(d1 and D9 frozen)")
        self.plan(6, 1000, "(d1 free again)")
        self.plan(10, 1000, "(D9 frozen 10..12)")
        self.agree("R2.25", "freezes do not change exposures")

    def section_dashboard(self) -> None:
        """R2.27, R2-8: the page is served by the service, with no token."""
        resp = self.client.get("/dashboard")
        request = {"method": "GET", "path": "/dashboard"}
        self.record("R2.27", "GET /dashboard without a token is 200", resp.status_code == 200, request, 200,
                    resp.status_code)
        ctype = resp.headers.get("content-type", "")
        self.record("R2.27", "content-type is text/html; charset=utf-8 (R2-8)",
                    ctype.replace(" ", "").lower() == "text/html;charset=utf-8", request, "text/html; charset=utf-8",
                    ctype)
        self.record("R2.27", "content-security-policy as R2-8", resp.headers.get("content-security-policy") == CSP,
                    request, CSP, resp.headers.get("content-security-policy"))
        text = resp.text
        for testid in DASHBOARD_IDS:
            name = testid.strip('"')
            self.record("R2.28", f"page names data-testid {name}", f'data-testid={testid}' in text
                        or f'data-testid="{name}"' in text, request, name, "absent")
        lowered = text.lower()
        self.record("R2.27", "page loads nothing from another host",
                    "http://" not in lowered and "https://" not in lowered and "src=\"//" not in lowered,
                    request, "no absolute URL", [w for w in ("http://", "https://") if w in lowered])

    def section_import_stage1(self) -> None:
        """R2.26, R2-7: a document exported by the stage-1 service imports as plain."""
        if self.stage1 is None:
            self.record("R2.26", "stage-1 service available for the import check", False, {}, "--stage1-base",
                        "not given")
            return
        s1 = self.stage1
        if s1.post("/_test/reset", json=FIXTURE).status_code != 204:
            raise RuntimeError("stage-1 reset failed")
        tokens = {"feed": "tok-feed", "scanner": "tok-scan", "ops": "tok-ops", "t1": "tok-t1", "t2": "tok-t2"}

        def s1_post(path: str, caller: str, body: dict, key: str) -> httpx.Response:
            return s1.post(path, json=body, headers={"Authorization": f"Bearer {tokens[caller]}",
                                                     "Idempotency-Key": key})
        writes = [("/releases", "feed", {"package": "libz", "version": v, "day": 0}, f"S1-rel-{v}")
                  for v in ("1.0.0", "1.1.0", "1.2.0")]
        writes += [("/advisories", "feed", {"advisory_id": "A1", "package": "libz",
                                            "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                                            "severity": 75, "likelihood": 100, "day": 1}, "S1-adv"),
                   ("/deployments/d1/scans", "scanner",
                    {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"}]}, "S1-scan"),
                   ("/deployments/D9/scans", "scanner",
                    {"day": 2, "packages": [{"package": "libz", "version": "1.1.0"}]}, "S1-scan-D9"),
                   ("/plans", "ops", {"day": 3, "slots": 1}, "S1-plan")]
        answers = {}
        for path, caller, body, key in writes:
            resp = s1_post(path, caller, body, key)
            if resp.status_code not in (200, 201):
                raise RuntimeError(f"stage-1 {path} answered {resp.status_code}")
            answers[key] = (path, caller, body, resp)
        ops = {"Authorization": "Bearer tok-ops"}
        s1_view = {"summary": s1.get("/summary", headers=ops).json(),
                   "exposures": s1.get("/exposures", headers=ops).json(),
                   "d1": s1.get("/deployments/d1", headers=ops).json()}
        document = s1.get("/_test/export").json()

        self.reset()
        imported = self.client.post("/_test/import", json=document)
        self.record("R2.26", "the stage-1 export imports (204)", imported.status_code == 204,
                    {"path": "/_test/import"}, 204, imported.status_code)
        self.tokens = dict(tokens)
        self.expect("R2.26", "summary continues from the export", self.call("GET", "/summary", "ops"), 200,
                    body=s1_view["summary"])
        want_rows = [{**row, "ecosystem": "plain"} for row in s1_view["exposures"]["exposures"]]
        rows, _ = self.all_exposures()
        self.same("R2.26", "exposures as exported, every package plain", rows, want_rows)
        d1 = copy.deepcopy(s1_view["d1"])
        d1["deployment"]["packages"] = [{"ecosystem": "plain", **p} for p in d1["deployment"]["packages"]]
        self.expect("R2.26", "d1's record as exported, its packages plain",
                    self.call("GET", "/deployments/d1", "ops"), 200, body=d1)
        for key, (path, caller, body, first) in answers.items():
            again = self.call("POST", path, caller, body, key=key)
            self.record("R2.26", f"stage-1 response {key} replays exactly as stage 1 wrote it (R2-7)",
                        again["status"] == first.status_code and again["json"] == first.json(),
                        again["request"], {"status": first.status_code, "json": first.json()},
                        {"status": again["status"], "json": again["json"]})
            self.record("R2.26", f"stage-1 response {key} replays byte for byte (R2-7)",
                        again["raw"] == first.content, again["request"], first.text[:300],
                        again["raw"][:300].decode("utf-8", "replace"))
        self.expect("R2.26", "the quarter continues: an earlier day is stale_time", self.call(
            "POST", "/releases", "feed", {"package": "libz", "version": "3.0.0", "day": 2}), 409, "stale_time")
        self.expect("R2.26", "the day-3 plan exists", self.call(
            "POST", "/plans", "ops", {"day": 3, "slots": 1}), 409, "already_planned")
        self.expect("R2.26", "a plain release made before the export is plain after it", self.call(
            "POST", "/releases", "feed", {"ecosystem": "plain", "package": "libz", "version": "1.1.0", "day": 3}),
            409, "already_released")
        self.expect("R2.26", "new responses use stage-2 shapes", self.call(
            "POST", "/releases", "feed", {"package": "libz", "version": "3.0.0", "day": 3}), 201,
            body={"release": {"ecosystem": "plain", "package": "libz", "version": "3.0.0", "day": 3}})
        for label, tampered in self.tamperings(document):
            before = self.call("GET", "/summary", "ops")["json"]
            resp = self.client.post("/_test/import", json=tampered)
            self.record("R2.26", f"tampered stage-1 export ({label}) is 422", resp.status_code == 422,
                        {"body": label}, 422, resp.status_code)
            self.same("R2.26", f"tampered stage-1 export ({label}) changed nothing",
                      self.call("GET", "/summary", "ops")["json"], before)

    def section_export(self) -> None:
        """R1.53, R-9, R2-6: export, reset, import, tampering; yanks and freezes travel."""
        self.section_lifecycle()
        self.yank("libz", "1.0.2", 41)
        self.freeze("t2", "D9", 42, 42, 41)
        exported_model, exported_tokens = self.model, dict(self.tokens)
        snapshot = self.snapshot()
        export = self.client.get("/_test/export")
        self.record("R1.53", "export answers 200 with JSON", export.status_code == 200,
                    {"path": "/_test/export"}, 200, export.status_code)
        document = export.json()

        self.reset()
        self.same("R1.53", "reset emptied the service", self.call("GET", "/summary", "ops")["json"]["open_exposures"], 0)
        for label, raw in (("a document the service did not produce", b'{"teams": []}'),
                           ("an empty object", b"{}"), ("a list", b"[]"), ("not JSON", b"{")):
            resp = self.client.post("/_test/import", content=raw, headers={"Content-Type": "application/json"})
            self.record("R1.53", f"import of {label} is 422", resp.status_code == 422, {"body": label},
                        422, resp.status_code)
        for label, tampered in self.tamperings(document):
            before = self.snapshot()
            resp = self.client.post("/_test/import", json=tampered)
            self.record("R1.53", f"tampered import ({label}) is 422", resp.status_code == 422,
                        {"body": label}, 422, resp.status_code)
            self.same("R1.53", f"tampered import ({label}) changed nothing", self.snapshot(), before)

        resp = self.client.post("/_test/import", json=document)
        self.model, self.tokens = exported_model, exported_tokens
        self.record("R1.53", "import of the export is 204", resp.status_code == 204, {"path": "/_test/import"},
                    204, resp.status_code)
        self.same("R1.53", "after import the service shows what it showed", self.snapshot(), snapshot)
        self.expect("R1.53", "after import the highest day is kept (stale_time)",
                    self.call("POST", "/releases", "feed", {"package": "libz", "version": "7.0.0", "day": 3}),
                    409, "stale_time")
        self.expect("R1.53", "after import the day-41 plan exists",
                    self.call("POST", "/plans", "ops", {"day": 41, "slots": 1}), 409, "already_planned")
        self.expect("R2.22", "after import the yank is kept (already_yanked)", self.call(
            "POST", "/yanks", "feed", {"package": "libz", "version": "1.0.2", "day": 41}), 409, "already_yanked")
        self.plan(42, 1000, "(after import: D9 frozen on day 42)")
        again = self.client.post("/_test/import", json=document)
        self.record("R1.53", "the same document imports twice", again.status_code == 204, {}, 204, again.status_code)

    def section_export_keys(self) -> None:
        """R1.53: tokens and completed responses travel with the export."""
        self.base_state()
        body = {"package": "libz", "version": "8.0.0", "day": 3}
        first = self.call("POST", "/releases", "feed", body, key="K-export")
        self.model.release("libz", "8.0.0", 3)
        self.call("POST", "/tokens", "ops", {"team_id": "t1", "token": "t1-exported", "day": 3})
        document = self.client.get("/_test/export").json()
        self.reset()
        self.client.post("/_test/import", json=document)
        self.tokens["t1"] = "t1-exported"
        self.expect("R1.53", "a token given before export works after import",
                    self.call("GET", "/deployments/d1", "t1"), 200)
        self.expect("R1.53", "the replaced token stays unknown after import",
                    self.call("GET", "/deployments/d1", auth="Bearer tok-t1"), 401, "unauthenticated")
        self.expect("R1.53", "a completed response replays after import",
                    self.call("POST", "/releases", "feed", body, key="K-export"), 201, body=first["json"])
        self.expect("R1.53", "token history survives import (token_taken)",
                    self.call("POST", "/tokens", "ops", {"team_id": "t2", "token": "tok-t1", "day": 3}),
                    409, "token_taken")

    @staticmethod
    def tamperings(document: Any) -> List[Tuple[str, Any]]:
        """Small edits a service must notice: an extra top-level field, a changed number,
        a changed string, a removed field."""
        out = []
        if isinstance(document, dict):
            out.append(("extra top-level field", {**document, "designer_extra": 1}))
            if document:
                first = sorted(document)[0]
                out.append((f"field {first!r} removed", {k: v for k, v in document.items() if k != first}))

        def edit(node: Any, kind: type) -> bool:
            if isinstance(node, dict):
                items = sorted(node.items(), key=lambda kv: str(kv[0]))
                for name, value in items:
                    if type(value) is kind:
                        node[name] = value + 1 if kind is int else value + "x"
                        return True
                    if edit(value, kind):
                        return True
            elif isinstance(node, list):
                for i, value in enumerate(node):
                    if type(value) is kind:
                        node[i] = value + 1 if kind is int else value + "x"
                        return True
                    if edit(value, kind):
                        return True
            return False

        for kind, label in ((int, "a number changed"), (str, "a string changed")):
            copied = copy.deepcopy(document)
            if edit(copied, kind):
                out.append((label, copied))
        return out

    def snapshot(self) -> dict:
        """Everything ops can read, plus team views, for before/after comparisons."""
        rows, _ = self.all_exposures()
        return {"summary": self.call("GET", "/summary", "ops")["json"], "exposures": rows,
                "deployments": {d: self.call("GET", f"/deployments/{d}", "ops")["json"] for d in self.model.deployments},
                "advisories": {a: self.call("GET", f"/advisories/{a}", "ops")["json"] for a in self.model.advisories}}

    # --- run ------------------------------------------------------------------

    SECTIONS = ("health", "reset", "matrix", "order", "tokens", "idempotency", "lifecycle", "pagination",
                "ecosystems", "versions", "slots", "yanks", "freezes", "dashboard", "export", "export_keys",
                "import_stage1")

    def run(self, only: Optional[List[str]] = None) -> dict:
        crashed = []
        for name in self.SECTIONS:
            if only and name not in only:
                continue
            try:
                getattr(self, f"section_{name}")()
            except Exception as error:  # a crash in one section must not hide the others
                crashed.append(f"{name}: {type(error).__name__}: {error}"[:400])
        failed = [r for r in self.results if not r["ok"]]
        return {"checks": len(self.results), "passed": len(self.results) - len(failed),
                "failed": len(failed), "crashed_sections": crashed,
                "failures_by_id": sorted({r["id"] for r in failed}), "failures": failed,
                "ok": not failed and not crashed}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--stage1-base")
    parser.add_argument("--out", default="/work/contract.json")
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    probe = Probe(args.base, args.stage1_base)
    report = probe.run(args.only)
    report["all"] = probe.results
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps({k: report[k] for k in ("ok", "checks", "passed", "failed", "failures_by_id", "crashed_sections")}))
    for failure in report["failures"][:25]:
        print(f"FAIL {failure['id']} {failure['check']}: expected {json.dumps(failure['expected'])[:200]} "
              f"got {json.dumps(failure['actual'])[:300]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
