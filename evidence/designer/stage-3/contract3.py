"""Black-box contract probe for the Exposure service, stage 3 (WI-21).

Written from the specifications (stage 1, as changed by stages 2 and 3) and the Lead's rulings
(R-*, R2-*, R3-1..R3-11) only. It does two things.

1. It re-runs every section of the stage-2 probe (``../stage-2/contract.py``) against the
   stage-3 service (R3.1). The two fields stage 3 adds are checked on the way through,
   then removed so that the stage-2 comparisons still apply:
   - every release record carries ``requires``, ``[]`` in those sections (R3.3, R3.7);
   - every exposure row carries ``via``, ``[package]`` in those sections, because nothing
     requires anything there and so every package is top-level (R3.9, R3.10).
2. It runs the stage-3 sections: ``requires`` (R3.2-R3.7), ``via`` (R3.8-R3.10, R3-3),
   ``as_of`` parsing (R3.14, R3.19, R3-6, R3-11), ``past`` reads (R3.15-R3.19, R3-7) and
   ``import_older`` (R3.20, R3.21, R3-8) from the stage-2 and stage-1 services.

Run it inside df-harness-runner:latest on the service network, with the instruments at
/instruments and evidence/designer mounted at /probe:

    python /probe/stage-3/contract3.py --base http://designer-svc:8080 \\
        --stage1-base http://designer-svc1:8080 --stage2-base http://designer-svc2:8080 \\
        [--out /work/contract.json] [--only section ...]

Exit status 0 means every check passed.
"""

import argparse
import json
import pathlib
import sys
from typing import Any, Dict, List, Optional

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "stage-2"))
import contract as c2  # noqa: E402  (the stage-2 probe this one extends)

FIXTURE = c2.FIXTURE
FEED = {"Authorization": "Bearer tok-feed"}


def wren(package: str, version: str, day: int, requires: Optional[list] = None) -> dict:
    body = {"ecosystem": "wren", "package": package, "version": version, "day": day}
    if requires is not None:
        body["requires"] = requires
    return body


def need(package: str, introduced: Optional[str], fixed: Optional[str]) -> dict:
    return {"package": package, "range": {"introduced": introduced, "fixed": fixed}}


class Probe(c2.Probe):
    def __init__(self, base: str, stage1_base: Optional[str] = None, stage2_base: Optional[str] = None):
        super().__init__(base, stage1_base)
        self.stage2 = httpx.Client(base_url=stage2_base, timeout=10.0) if stage2_base else None
        self.legacy = False          # inside a stage-2 section: check, then strip, the new fields

    # --- the stage-2 sections, with the stage-3 fields checked and removed -------

    def call(self, method: str, path: str, caller: Optional[str] = None, body: Any = None, **kw) -> dict:
        resp = super().call(method, path, caller, body, **kw)
        if self.legacy and isinstance(resp["json"], dict):
            replayed_stage1 = str(resp["request"].get("key") or "").startswith("S1-")
            self._strip(resp, replayed_stage1)
        return resp

    def _strip(self, resp: dict, replayed_stage1: bool) -> None:
        body = resp["json"]
        record = body.get("release")
        if isinstance(record, dict) and not replayed_stage1:
            self.record("R3.7", "a release record shows requires, [] when none was given",
                        record.get("requires") == [], resp["request"], [], record.get("requires", "(missing)"))
        if isinstance(record, dict):
            body["release"] = {k: v for k, v in record.items() if k != "requires"}
        rows = body.get("exposures")
        if isinstance(rows, list) and rows:
            bad = [r for r in rows if not isinstance(r, dict) or r.get("via") != [r.get("package")]]
            self.record("R3.10", "every exposure row shows via; with no requirements it is [its package]",
                        not bad, resp["request"], "via == [package]", bad[:3])
            body["exposures"] = [{k: v for k, v in r.items() if k != "via"} if isinstance(r, dict) else r
                                 for r in rows]

    # --- helpers for the stage-3 sections ----------------------------------------

    def post_release(self, body: dict, key: str = "auto") -> dict:
        return self.call("POST", "/releases", "feed", body, key=key)

    def scan_wren(self, deployment_id: str, packages: Dict[str, str], day: int) -> dict:
        listed = [{"ecosystem": "wren", "package": p, "version": v} for p, v in packages.items()]
        resp = self.call("POST", f"/deployments/{deployment_id}/scans", "scanner", {"day": day, "packages": listed})
        self.expect("R1.39", f"scan {deployment_id} day {day}", resp, 200)
        return resp

    def rows(self, caller: str = "ops", **params) -> List[dict]:
        rows, responses = self.all_exposures(caller, **params)
        if responses[-1]["status"] != 200:
            raise RuntimeError(f"/exposures {params} answered {responses[-1]['status']}")
        return rows

    def via_of(self, deployment: str, advisory: str, **params) -> Any:
        row = next((r for r in self.rows(**params)
                    if (r["deployment_id"], r["advisory_id"]) == (deployment, advisory)), None)
        return None if row is None else row.get("via", "(missing)")

    def ok(self, rid: str, label: str, resp: dict) -> dict:
        self.expect(rid, label, resp, 201 if resp["request"]["path"] in ("/releases", "/advisories") else 200)
        return resp

    def status(self, path: str, caller: str = "ops", **params) -> int:
        return self.call("GET", path, caller, params=params)["status"]

    # --- requires: R3.2-R3.7, R3-1 -------------------------------------------------

    def section_requires(self) -> None:
        self.reset()
        given = [need("libz", "1.2.0", "2.0.0"), need("aaa", None, "3.0.0")]
        resp = self.post_release(wren("app", "2.1.0", 3, given), key="K-req")
        self.expect("R3.2", "a release with requires is 201 and echoes them in the order given", resp, 201,
                    body={"release": wren("app", "2.1.0", 3, given)})
        self.expect("R1.51", "a release with requires replays", self.post_release(
            wren("app", "2.1.0", 3, given), key="K-req"), 201, body=resp["json"])
        self.expect("R3.6", "requiring packages that have no release is fine (libz, aaa)", resp, 201)
        self.expect("R3.3", "a release without requires shows requires: []", self.post_release(
            wren("libz", "1.0.0", 3)), 201, body={"release": wren("libz", "1.0.0", 3, [])})
        self.expect("R3.3", "requires: [] is accepted and shown", self.post_release(
            wren("libz", "1.1.0", 3, [])), 201, body={"release": wren("libz", "1.1.0", 3, [])})
        ten = [need(f"p{i}", None, "1.0.0") for i in range(10)]
        self.expect("R3.2", "10 requirements is 201", self.post_release(wren("big", "1.0.0", 3, ten)), 201,
                    body={"release": wren("big", "1.0.0", 3, ten)})
        heron = {"ecosystem": "heron", "package": "hx", "version": "1.0", "day": 3,
                 "requires": [need("hy", "1.0rc1", "2.0")]}
        self.expect("R3.4", "a heron range in heron's grammar is 201", self.post_release(heron), 201,
                    body={"release": heron})
        plain = {"package": "px", "version": "1.0.0", "day": 3, "requires": [need("py", "1.0.0", None)]}
        self.expect("R3.2", "a plain release (no ecosystem field) may require", self.post_release(plain), 201,
                    body={"release": {"ecosystem": "plain", **plain}})

        bad = [
            ("11 requirements", wren("big", "2.0.0", 3, ten + [need("p10", None, "1.0.0")])),
            ("its own package", wren("own", "1.0.0", 3, [need("own", None, "2.0.0")])),
            ("the same package twice", wren("dup", "1.0.0", 3, [need("libz", None, "2.0.0"),
                                                                 need("libz", "3.0.0", None)])),
            ("requires: null", wren("n", "1.0.0", 3) | {"requires": None}),
            ("requires as an object", wren("n", "1.0.0", 3) | {"requires": need("libz", None, "2.0.0")}),
            ("requires as a string", wren("n", "1.0.0", 3) | {"requires": "libz"}),
            ("an entry that is not an object", wren("n", "1.0.0", 3, ["libz"])),
            ("an entry without range", wren("n", "1.0.0", 3, [{"package": "libz"}])),
            ("an entry without package", wren("n", "1.0.0", 3, [{"range": {"introduced": None, "fixed": "1"}}])),
            ("an entry with an extra key", wren("n", "1.0.0", 3, [need("libz", None, "2.0.0") | {"x": 1}])),
            ("a bad package name", wren("n", "1.0.0", 3, [need("Bad Name!", None, "2.0.0")])),
            ("a version wren cannot parse", wren("n", "1.0.0", 3, [need("libz", "not a version", None)])),
            ("introduced not older than fixed", wren("n", "1.0.0", 3, [need("libz", "2.0.0", "1.0.0")])),
            ("a range that is not an object", wren("n", "1.0.0", 3, [{"package": "libz", "range": "1.0.0"}])),
        ]
        before = self.call("GET", "/_test/export")["raw"]
        for label, body in bad:
            self.expect("R3.5" if "own" in label or "twice" in label else "R3.2",
                        f"a release with {label} is 422", self.post_release(body), 422, "validation_failed")
        self.same("R1.12", "refused releases change nothing (export unchanged)",
                  self.call("GET", "/_test/export")["raw"] == before, True)
        self.expect("R2.22", "a yank carrying requires is 422", self.call(
            "POST", "/yanks", "feed", {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 3,
                                        "requires": []}), 422, "validation_failed")

        document = self.call("GET", "/_test/export")["json"]
        self.client.post("/_test/reset", json=FIXTURE)
        imported = self.client.post("/_test/import", json=document)
        self.record("R3.7", "the export with requires imports (204)", imported.status_code == 204,
                    {"path": "/_test/import"}, 204, imported.status_code)
        self.expect("R3.7", "after export and import, the release replays with its requires", self.post_release(
            wren("app", "2.1.0", 3, given), key="K-req"), 201, body=resp["json"])
        self.expect("R3.5", "after import, app 2.1.0 is still released (a new key is 409)", self.post_release(
            wren("app", "2.1.0", 3, given)), 409)

    # --- via: R3.8-R3.10, R3-3 ------------------------------------------------------

    def section_via(self) -> None:
        self.reset()
        releases = [wren("libz", v, 0) for v in ("1.0.0", "1.1.0", "2.0.0")] + [
            wren("worker", "1.0.0", 0, [need("libz", None, "1.1.0")]),
            wren("api", "1.0.0", 0, [need("libz", None, "1.1.0")]),
            wren("app2", "1.0.0", 0, [need("libz", "5.0.0", None)]),          # never holds
            wren("cyc-a", "1.0.0", 0, [need("cyc-b", "1.0.0", None)]),
            wren("cyc-b", "1.0.0", 0, [need("cyc-a", "1.0.0", None)]),
            wren("ghost", "1.0.0", 0, [need("unrun", "1.0.0", None)])]
        for body in releases:
            self.ok("R3.2", f"release {body['package']} {body['version']}", self.post_release(body))
        for advisory_id, package, fixed in (("A1", "libz", "1.1.0"), ("A2", "cyc-a", None), ("A3", "ghost", None)):
            self.ok("R1.37", f"publish {advisory_id}", self.call("POST", "/advisories", "feed", {
                "advisory_id": advisory_id, "ecosystem": "wren", "package": package, "severity": 90,
                "likelihood": 100, "day": 1, "ranges": [{"introduced": "1.0.0", "fixed": fixed}]}))
        self.scan_wren("d1", {"libz": "1.0.0", "worker": "1.0.0", "api": "1.0.0"}, 2)
        self.scan_wren("D9", {"libz": "1.0.0"}, 2)
        self.scan_wren("d10", {"libz": "1.0.0", "app2": "1.0.0"}, 2)
        self.scan_wren("d2", {"cyc-a": "1.0.0", "cyc-b": "1.0.0", "ghost": "1.0.0"}, 2)
        cases = [
            ("d1", "A1", ["api", "worker"], "the spec example: two clients bring libz in, in package order"),
            ("D9", "A1", ["libz"], "a package nothing requires is its own top-level"),
            ("d10", "A1", ["app2"], "an edge counts even when the requirement does not hold"),
            ("d2", "A2", [], "a cycle with no top-level package gives []"),
            ("d2", "A3", ["ghost"], "a requirement on a package the deployment does not run adds no edge"),
        ]
        for deployment_id, advisory_id, want, label in cases:
            self.same("R3.10", f"via {deployment_id}/{advisory_id}: {label}", self.via_of(deployment_id, advisory_id),
                      want, {"path": "/exposures"})
        self.same("R3.10", "via also on team views (t1 sees d1/A1)",
                  next((r.get("via") for r in self.rows("t1") if r["deployment_id"] == "d1"), None),
                  ["api", "worker"], {"path": "/exposures", "caller": "t1"})
        self.scan_wren("d1", {"libz": "1.0.0", "api": "1.0.0"}, 3)
        self.same("R3.10", "via is worked out again after a scan (worker gone)", self.via_of("d1", "A1"),
                  ["api"], {"path": "/exposures"})
        self.same("R3.10", "the deployment_id filter keeps via", self.via_of("d1", "A1", deployment_id="d1"),
                  ["api"], {"path": "/exposures", "params": {"deployment_id": "d1"}})

    # --- as_of parsing: R3.14, R3.19, R3-6, R3-11 -------------------------------------

    def section_as_of(self) -> None:
        self.reset()
        self.expect("R3.14", "after reset, as_of=0 reads day 0", self.call(
            "GET", "/summary", "ops", params={"as_of": "0"}), 200)
        self.expect("R3.14", "after reset, as_of=1 is after the highest accepted day", self.call(
            "GET", "/summary", "ops", params={"as_of": "1"}), 422, "validation_failed")
        self.post_release(wren("libz", "1.0.0", 5))
        bad = ["-1", "+3", " 3", "3 ", "1.0", "1e3", "", "x", "0x3", "1234567890", "6"]
        for path in ("/exposures", "/summary", "/deployments/d1"):
            for value in bad:
                self.expect("R3.14", f"{path}?as_of={value!r} is 422", self.call(
                    "GET", path, "ops", params={"as_of": value}), 422, "validation_failed")
            self.expect("R3.14", f"{path} with as_of twice is 422", self.call(
                "GET", path, "ops", params=[("as_of", "1"), ("as_of", "1")]), 422, "validation_failed")
            for value, label in (("5", "the highest accepted day"), ("0", "0"), ("05", "05, read like limit")):
                self.expect("R3.14", f"{path}?as_of={value} ({label}) is 200", self.call(
                    "GET", path, "ops", params={"as_of": value}), 200)
        day5 = self.call("GET", "/summary", "ops", params={"as_of": "05"})["json"]
        self.same("R3.17", "as_of=05 reads day 5 (R3-11)", (day5 or {}).get("day"), 5)
        self.expect("R3.14", "limit is checked before as_of (both bad: 422)", self.call(
            "GET", "/exposures", "ops", params={"limit": "0", "as_of": "x"}), 422, "validation_failed")
        self.expect("R3.14", "as_of is checked before the deployment_id 404", self.call(
            "GET", "/exposures", "ops", params={"deployment_id": "nope", "as_of": "x"}), 422, "validation_failed")
        self.expect("R3.14", "a bad after is still 422 with a good as_of", self.call(
            "GET", "/exposures", "ops", params={"after": "no-slash", "as_of": "1"}), 422, "validation_failed")
        self.expect("R3.18", "an unknown deployment_id with a good as_of is 404", self.call(
            "GET", "/exposures", "ops", params={"deployment_id": "nope", "as_of": "1"}), 404)
        self.expect("R3.19", "/deployments/{unknown}?as_of=x is 404 (path before query)", self.call(
            "GET", "/deployments/nope", "ops", params={"as_of": "x"}), 404)
        self.expect("R3-11", "/summary ignores other query parameters", self.call(
            "GET", "/summary", "ops", params={"as_of": "1", "junk": "x"}), 200)
        self.expect("R3-11", "/deployments/{id} ignores other query parameters", self.call(
            "GET", "/deployments/d1", "ops", params={"as_of": "1", "junk": "x"}), 200)
        for caller in ("t1", "t2", "feed", "scanner"):
            for path in ("/summary", "/exposures", "/deployments/d1"):
                want = self.status(path, caller)
                self.same("R3-6", f"{path}?as_of=1 by {caller}: the same status as without as_of ({want})",
                          self.status(path, caller, as_of="1"), want, {"path": path, "caller": caller})
        self.post_release(wren("libz", "0.9.0", 4))          # refused: stale, so the day stays 5
        self.expect("R3-7", "a refused request does not move the highest day", self.call(
            "GET", "/summary", "ops", params={"as_of": "6"}), 422, "validation_failed")

    # --- past reads: R3.15-R3.19, R3-7 ---------------------------------------------------

    def past_world(self) -> None:
        self.reset()
        self.ok("R3.2", "release libz 1.0.0", self.post_release(wren("libz", "1.0.0", 0)))
        self.ok("R3.2", "release libz 1.1.0", self.post_release(wren("libz", "1.1.0", 0)))
        self.ok("R1.37", "publish A1", self.call("POST", "/advisories", "feed", {
            "advisory_id": "A1", "ecosystem": "wren", "package": "libz", "severity": 90, "likelihood": 100,
            "day": 1, "ranges": [{"introduced": None, "fixed": "1.1.0"}]}))
        self.scan_wren("d1", {"libz": "1.0.0"}, 2)
        self.ok("R1.41", "change d1 on day 3", self.call(
            "POST", "/deployments/d1/changes", "ops", {"day": 3, "criticality": 5, "windows": [1]}))
        self.ok("R1.38", "flag A1 exploited on day 4", self.call(
            "POST", "/advisories/A1/exploited", "feed", {"day": 4}))
        self.scan_wren("d1", {"libz": "1.1.0"}, 6)
        self.scan_wren("D9", {"libz": "1.0.0"}, 7)
        self.ok("R1.39", "scan d2 on day 40", self.call(
            "POST", "/deployments/d2/scans", "scanner", {"day": 40, "packages": []}))

    @staticmethod
    def row(deployment_id: str, opened: int, version: str, day: int, exploited_day: int = 4) -> dict:
        due = c2.fix_by(opened, 90)
        return {"deployment_id": deployment_id, "advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                "version": version, "opened_day": opened, "fix_by": due, "exploited": exploited_day <= day,
                "overdue": day > due, "via": ["libz"]}

    def section_past(self) -> None:
        self.past_world()
        crit = {"d1": lambda d: 3 if d < 3 else 5, "D9": lambda d: 4}
        expected_rows = {1: [], 2: [self.row("d1", 2, "1.0.0", 2)], 3: [self.row("d1", 2, "1.0.0", 3)],
                         4: [self.row("d1", 2, "1.0.0", 4)], 5: [self.row("d1", 2, "1.0.0", 5)],
                         6: [], 7: [self.row("D9", 7, "1.0.0", 7)], 13: [self.row("D9", 7, "1.0.0", 13)],
                         15: [self.row("D9", 7, "1.0.0", 15)], 40: [self.row("D9", 7, "1.0.0", 40)]}
        for day, want in expected_rows.items():
            got = self.rows(as_of=day)
            self.same("R3.16", f"exposures as of day {day}", got, want, {"path": "/exposures", "as_of": day})
            risk = sum(crit[r["deployment_id"]](day) * 90 * (10 if r["exploited"] else 1) * (5 if r["overdue"] else 1)
                       for r in want)
            summary = {"day": day, "open_exposures": len(want), "overdue": sum(r["overdue"] for r in want),
                       "exploited_open": sum(r["exploited"] for r in want), "risk": risk}
            self.expect("R3.17", f"summary as of day {day}", self.call(
                "GET", "/summary", "ops", params={"as_of": day}), 200, body=summary)
        self.expect("R3.17", "without as_of the summary is today's (day 40)", self.call(
            "GET", "/summary", "ops"), 200, body={"day": 40, "open_exposures": 1, "overdue": 1, "exploited_open": 1,
                                                  "risk": 4 * 90 * 10 * 5})
        self.same("R3.18", "the team scope applies as of day 4 (t2 sees nothing of d1)", self.rows("t2", as_of=4), [])
        self.same("R3.18", "the team scope applies as of day 4 (t1 sees d1)", self.rows("t1", as_of=4),
                  expected_rows[4])
        self.same("R3.18", "the ecosystem filter applies as of day 4", self.rows(ecosystem="plain", as_of=4), [])
        self.same("R3.18", "the deployment_id filter applies as of day 7",
                  self.rows(deployment_id="D9", as_of=7), expected_rows[7])
        first = self.call("GET", "/exposures", "ops", params={"limit": 1, "as_of": 7})
        self.same("R3.18", "limit applies with as_of", (first["json"] or {}).get("exposures"), expected_rows[7])

        def record(windows: list, criticality: int, packages: list, scanned: Optional[int]) -> dict:
            return {"deployment": {"deployment_id": "d1", "team_id": "t1", "criticality": criticality,
                                   "windows": windows, "packages": packages, "last_scan_day": scanned}}
        libz = lambda v: [{"ecosystem": "wren", "package": "libz", "version": v}]  # noqa: E731
        every = [0, 1, 2, 3, 4, 5, 6]
        for day, want in ((1, record(every, 3, [], None)), (2, record(every, 3, libz("1.0.0"), 2)),
                          (3, record([1], 5, libz("1.0.0"), 2)), (6, record([1], 5, libz("1.1.0"), 6)),
                          (40, record([1], 5, libz("1.1.0"), 6))):
            self.expect("R3.19", f"deployment d1 as of day {day}", self.call(
                "GET", "/deployments/d1", "ops", params={"as_of": day}), 200, body=want)

        reads = {day: self.call("GET", "/exposures", "ops", params={"as_of": day, "limit": 500})["raw"]
                 for day in (2, 4, 7)}
        document = self.call("GET", "/_test/export")["json"]
        self.reset()
        self.expect("R3-7", "after reset the history is gone (as_of=2 is 422)", self.call(
            "GET", "/summary", "ops", params={"as_of": 2}), 422, "validation_failed")
        imported = self.client.post("/_test/import", json=document)
        self.record("R3-7", "the stage-3 export imports (204)", imported.status_code == 204,
                    {"path": "/_test/import"}, 204, imported.status_code)
        for day, raw in reads.items():
            self.same("R3-7", f"reads as of day {day} survive export and import",
                      self.call("GET", "/exposures", "ops", params={"as_of": day, "limit": 500})["raw"], raw)
        self.expect("R3-8", "a stage-3 import has no floor: as_of=1 is 200", self.call(
            "GET", "/summary", "ops", params={"as_of": 1}), 200)

    # --- importing older documents: R3.20, R3.21, R3-8 ---------------------------------

    def older(self, client: Optional[httpx.Client], label: str, writes: list) -> Optional[tuple]:
        if client is None:
            self.record("R3.20", f"{label} service available for the import check", False, {}, "given", "not given")
            return None
        if client.post("/_test/reset", json=FIXTURE).status_code != 204:
            raise RuntimeError(f"{label} reset failed")
        tokens = {"feed": "tok-feed", "scanner": "tok-scan", "ops": "tok-ops"}
        answers = {}
        for path, caller, body, key in writes:
            resp = client.post(path, json=body, headers={"Authorization": f"Bearer {tokens[caller]}",
                                                         "Idempotency-Key": key})
            if resp.status_code not in (200, 201):
                raise RuntimeError(f"{label} {path} answered {resp.status_code}: {resp.text[:200]}")
            answers[key] = (path, caller, body, resp.content)
        document = client.get("/_test/export").json()
        imported = self.client.post("/_test/import", json=document)
        self.record("R3.20", f"the {label} export imports (204)", imported.status_code == 204,
                    {"path": "/_test/import"}, 204, imported.status_code)
        self.tokens = {"feed": "tok-feed", "scanner": "tok-scan", "ops": "tok-ops", "t1": "tok-t1", "t2": "tok-t2"}
        for key, (path, caller, body, raw) in answers.items():
            again = self.call("POST", path, caller, body, key=key)
            self.same("R3.20", f"{label} response {key} repeats byte for byte", again["raw"], raw,
                      again["request"])
        return answers, document

    def section_import_older(self) -> None:
        writes2 = [
            ("/releases", "feed", wren("libz", "1.0.0", 0), "S2-rel-1"),
            ("/releases", "feed", {"ecosystem": "heron", "package": "hz", "version": "1.0", "day": 0}, "S2-rel-2"),
            ("/advisories", "feed", {"advisory_id": "A1", "ecosystem": "wren", "package": "libz", "severity": 90,
                                     "likelihood": 100, "day": 1,
                                     "ranges": [{"introduced": None, "fixed": "1.1.0"}]}, "S2-adv"),
            ("/deployments/d1/scans", "scanner", {"day": 3, "packages": [
                {"ecosystem": "wren", "package": "libz", "version": "1.0.0"},
                {"ecosystem": "heron", "package": "hz", "version": "1.0"}]}, "S2-scan"),
        ]
        if self.older(self.stage2, "stage-2", writes2) is not None:
            self.expect("R3.21", "after a stage-2 import, as_of below its highest day (2 < 3) is 422", self.call(
                "GET", "/summary", "ops", params={"as_of": 2}), 422, "validation_failed")
            self.expect("R3.21", "after a stage-2 import, as_of at its highest day (3) is 200", self.call(
                "GET", "/summary", "ops", params={"as_of": 3}), 200)
            self.expect("R3.21", "/exposures obeys the floor too", self.call(
                "GET", "/exposures", "ops", params={"as_of": 0}), 422, "validation_failed")
            self.expect("R3.21", "/deployments/{id} obeys the floor too", self.call(
                "GET", "/deployments/d1", "ops", params={"as_of": 1}), 422, "validation_failed")
            self.same("R3.20", "imported packages keep their ecosystem and get via",
                      [(r["ecosystem"], r["package"], r.get("via")) for r in self.rows()],
                      [("wren", "libz", ["libz"])])
            self.expect("R3.20", "the quarter continues: a release requiring an imported package", self.post_release(
                wren("api", "1.0.0", 4, [need("libz", None, "2.0.0")])), 201)
            self.scan_wren("d1", {"libz": "1.0.0", "api": "1.0.0"}, 4)
            self.same("R3.20", "imported releases require nothing; the new one does", self.via_of("d1", "A1"), ["api"])
        writes1 = [("/releases", "feed", {"package": "libz", "version": "1.0.0", "day": 0}, "S1-rel"),
                   ("/deployments/d1/scans", "scanner",
                    {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"}]}, "S1-scan")]
        if self.older(self.stage1, "stage-1", writes1) is not None:
            self.expect("R3-8", "after a stage-1 import, as_of 1 (below 2) is 422", self.call(
                "GET", "/summary", "ops", params={"as_of": 1}), 422, "validation_failed")
            self.expect("R3-8", "after a stage-1 import, as_of 2 is 200", self.call(
                "GET", "/summary", "ops", params={"as_of": 2}), 200)

    # --- run --------------------------------------------------------------------------

    STAGE3 = ("requires", "via", "as_of", "past", "import_older")

    def run(self, only: Optional[List[str]] = None) -> dict:
        crashed = []
        for name in c2.Probe.SECTIONS + self.STAGE3:
            if only and name not in only:
                continue
            self.legacy = name in c2.Probe.SECTIONS
            try:
                getattr(self, f"section_{name}")()
            except Exception as error:  # pylint: disable=broad-except
                crashed.append(f"{name}: {type(error).__name__}: {error}"[:400])
        self.legacy = False
        failed = [r for r in self.results if not r["ok"]]
        return {"checks": len(self.results), "passed": len(self.results) - len(failed),
                "failed": len(failed), "crashed_sections": crashed,
                "failures_by_id": sorted({r["id"] for r in failed}), "failures": failed,
                "ok": not failed and not crashed}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--stage1-base")
    parser.add_argument("--stage2-base")
    parser.add_argument("--out", default="/work/contract.json")
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    probe = Probe(args.base, args.stage1_base, args.stage2_base)
    report = probe.run(args.only)
    report["all"] = probe.results
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump(report, out, indent=2, default=lambda b: b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b))
    print(json.dumps({k: report[k] for k in ("ok", "checks", "passed", "failed", "failures_by_id", "crashed_sections")}))
    for failure in report["failures"][:30]:
        print(f"FAIL {failure['id']} {failure['check']}: expected {json.dumps(failure['expected'], default=str)[:200]} "
              f"got {json.dumps(failure['actual'], default=str)[:300]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
