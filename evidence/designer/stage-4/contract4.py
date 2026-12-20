"""Black-box contract probe for the Exposure service, stage 4 (WI-25).

Written from the specifications (stages 1-4) and the Lead's rulings (R-*, R2-*, R3-*,
R4-1..R4-12) only. It does two things.

1. It re-runs every section of the stage-3 probe (``../stage-3/contract3.py``, which itself
   re-runs stage 2's) against the stage-4 service (R4.1). The fields stage 4 adds are
   checked on the way through, then removed so the earlier comparisons still apply: every
   advisory record carries ``amended_day`` and ``withdrawn_day``, both null there, and every
   exposure row carries ``accepted_until``, null there. Checks whose meaning stage 4 changes
   on purpose (a scan up to 14 days late is now accepted, R4-5) are listed in ``CHANGED``
   and reported apart, not as failures.
2. It runs the stage-4 sections: ``amendments`` (R4-1), ``withdrawals`` (R4-2), ``since``
   (R4-3), ``late_scans`` (R4-4, R4-5), ``known`` (R4-6), ``acceptances`` (R4-7) and
   ``import_stage3`` (R4-10).

    python /probe/stage-4/contract4.py --base http://designer-svc:8080 \\
        --stage1-base http://designer-svc1:8080 --stage2-base http://designer-svc2:8080 \\
        --stage3-base http://designer-svc3:8080 [--out /work/contract.json] [--only section ...]
"""

import argparse
import json
import pathlib
import sys
from typing import Any, List, Optional

import httpx

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "stage-3"))
sys.path.insert(0, str(HERE.parent / "stage-2"))
import contract3 as c3  # noqa: E402  (the stage-3 probe this one extends)

FIXTURE = c3.FIXTURE
c2 = c3.c2

# Earlier-stage checks whose expectation stage 4 changes on purpose (R4-5: a scan may be up
# to 14 days late). Each is reported in "changed_by_stage_4" with what came back.
CHANGED = ("stale", "stale_time")


def adv_body(advisory_id: str, package: str, ranges: list, severity: int, day: int, ecosystem: str = "plain") -> dict:
    return {"advisory_id": advisory_id, "ecosystem": ecosystem, "package": package, "ranges": ranges,
            "severity": severity, "likelihood": 100, "day": day}


def rng(introduced: Optional[str], fixed: Optional[str]) -> dict:
    return {"introduced": introduced, "fixed": fixed}


class Probe(c3.Probe):
    def __init__(self, base: str, stage1_base=None, stage2_base=None, stage3_base=None):
        super().__init__(base, stage1_base, stage2_base)
        self.stage3 = httpx.Client(base_url=stage3_base, timeout=10.0) if stage3_base else None
        self.inherited = False
        self.changed: List[dict] = []

    # --- earlier sections: check and strip the stage-4 fields --------------------------

    def call(self, method: str, path: str, caller: Optional[str] = None, body: Any = None, **kw) -> dict:
        resp = super().call(method, path, caller, body, **kw)
        if self.inherited and isinstance(resp["json"], dict):
            replayed = str(resp["request"].get("key") or "").startswith(("S1-", "S2-"))
            self._strip4(resp, replayed)
        return resp

    def _strip4(self, resp: dict, replayed: bool) -> None:
        body = resp["json"]
        record = body.get("advisory")
        if isinstance(record, dict):
            if not replayed:
                got = {k: record.get(k, "(missing)") for k in ("amended_day", "withdrawn_day")}
                self.record("R4-1", "an advisory record shows amended_day and withdrawn_day, null when never revised",
                            got == {"amended_day": None, "withdrawn_day": None}, resp["request"],
                            {"amended_day": None, "withdrawn_day": None}, got)
            body["advisory"] = {k: v for k, v in record.items() if k not in ("amended_day", "withdrawn_day")}
        rows = body.get("exposures")
        if isinstance(rows, list) and rows:
            bad = [r for r in rows if isinstance(r, dict) and r.get("accepted_until", "(missing)") is not None]
            self.record("R4-7", "every exposure row shows accepted_until, null with no acceptance", not bad,
                        resp["request"], None, bad[:3])
            body["exposures"] = [{k: v for k, v in r.items() if k != "accepted_until"} if isinstance(r, dict) else r
                                 for r in rows]

    def record(self, rid: str, name: str, ok: bool, request: Any, expected: Any, actual: Any) -> bool:
        if self.inherited and not ok and any(word in name for word in CHANGED) and "scan" in name.lower():
            self.changed.append({"id": rid, "check": name, "request": request, "earlier_expectation": expected,
                                 "now": actual})
            return True
        return super().record(rid, name, ok, request, expected, actual)

    # --- helpers --------------------------------------------------------------------------

    def created(self, rid: str, label: str, resp: dict, status: int) -> dict:
        self.expect(rid, label, resp, status)
        return resp

    def publish(self, body: dict, rid: str = "R1.37") -> dict:
        return self.created(rid, f"publish {body['advisory_id']}", self.call("POST", "/advisories", "feed", body), 201)

    def rel(self, package: str, version: str, day: int = 0) -> None:
        self.created("R1.36", f"release {package} {version}", self.call(
            "POST", "/releases", "feed", {"package": package, "version": version, "day": day}), 201)

    def scan_plain(self, deployment_id: str, packages: dict, day: int, status: int = 200, key: str = "auto") -> dict:
        body = {"day": day, "packages": [{"package": p, "version": v} for p, v in packages.items()]}
        resp = self.call("POST", f"/deployments/{deployment_id}/scans", "scanner", body, key=key)
        self.expect("R4-5", f"scan {deployment_id} day {day} → {status}", resp, status)
        return resp

    def bump(self, day: int) -> None:
        """Move the highest accepted day with a scan of d10, which no stage-4 section exposes."""
        self.scan_plain("d10", {}, day)

    def advisory_record(self, advisory_id: str) -> dict:
        resp = self.call("GET", f"/advisories/{advisory_id}", "ops")
        return (resp["json"] or {}).get("advisory", {})

    def exposure(self, deployment_id: str, advisory_id: str, caller: str = "ops", **params) -> Optional[dict]:
        rows = self.rows(caller, **params)
        return next((r for r in rows if (r["deployment_id"], r["advisory_id"]) == (deployment_id, advisory_id)), None)

    def summary(self, **params) -> dict:
        return self.call("GET", "/summary", "ops", params=params or None)["json"] or {}

    # --- amendments: R4-1 ------------------------------------------------------------------

    def libz_world(self) -> None:
        self.reset()
        for version in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "2.0.0"):
            self.rel("libz", version)
        self.publish(adv_body("A1", "libz", [rng("1.0.0", "1.2.0")], 75, 1))
        self.scan_plain("d1", {"libz": "1.1.0"}, 2)

    def section_amendments(self) -> None:
        self.libz_world()
        self.same("R4-4", "before any amendment fix_by follows severity 75 (opened 2 + 30)",
                  (self.exposure("d1", "A1") or {}).get("fix_by"), 32)
        first = self.call("POST", "/advisories/A1/amendments", "feed", {"day": 3, "severity": 95}, key="K-am1")
        want = {"advisory_id": "A1", "ecosystem": "plain", "package": "libz", "ranges": [rng("1.0.0", "1.2.0")],
                "severity": 95, "likelihood": 100, "published_day": 1, "exploited_day": None,
                "amended_day": 3, "withdrawn_day": None}
        self.expect("R4-1", "a severity amendment is 200 with the current values and amended_day", first, 200,
                    body={"advisory": want})
        self.expect("R4-1", "an amendment replays", self.call(
            "POST", "/advisories/A1/amendments", "feed", {"day": 3, "severity": 95}, key="K-am1"), 200,
            body=first["json"])
        self.same("R4-4", "fix_by follows the new severity on the day read (opened 2 + 7)",
                  (self.exposure("d1", "A1") or {}).get("fix_by"), 9)
        self.same("R4-4", "as of day 2 fix_by follows day 2's severity (2 + 30)",
                  (self.exposure("d1", "A1", as_of=2) or {}).get("fix_by"), 32)
        self.expect("R4-1", "GET /advisories/A1 shows the amendment", self.call("GET", "/advisories/A1", "ops"),
                    200, body={"advisory": want})
        self.expect("R4-1", "a ranges amendment is 200", self.call(
            "POST", "/advisories/A1/amendments", "feed", {"day": 4, "ranges": [rng("1.0.0", "1.1.0")]}), 200,
            body={"advisory": {**want, "ranges": [rng("1.0.0", "1.1.0")], "amended_day": 4}})
        self.same("R4-4", "the narrower ranges close d1's exposure (1.1.0 is now fixed)", self.exposure("d1", "A1"), None)
        self.same("R4-4", "as of day 3 the exposure still shows", (self.exposure("d1", "A1", as_of=3) or {}).get("version"),
                  "1.1.0")
        self.expect("R4-1", "an amendment repeating the current values is accepted and sets amended_day", self.call(
            "POST", "/advisories/A1/amendments", "feed", {"day": 5, "severity": 95}), 200,
            body={"advisory": {**want, "ranges": [rng("1.0.0", "1.1.0")], "amended_day": 5}})
        bad = [({"day": 6}, "day only"), ({}, "an empty body"), ({"severity": 50}, "no day"),
               ({"day": 6, "severity": None}, "severity null"), ({"day": 6, "ranges": None}, "ranges null"),
               ({"day": 6, "severity": 101}, "severity 101"), ({"day": 6, "ranges": []}, "no ranges"),
               ({"day": 6, "severity": 50, "likelihood": 3}, "likelihood"),
               ({"day": 6, "severity": 50, "package": "libz"}, "package"),
               ({"day": 6, "severity": 50, "ecosystem": "plain"}, "ecosystem"),
               ({"day": 6, "ranges": [rng("1.0rc1", None)]}, "a range plain cannot parse"),
               ({"day": 6, "ranges": [rng("2.0.0", "1.0.0")]}, "introduced not older than fixed")]
        for body, label in bad:
            self.expect("R4-1", f"an amendment with {label} is 422", self.call(
                "POST", "/advisories/A1/amendments", "feed", body), 422, "validation_failed")
        self.expect("R4-1", "an unknown advisory is 404 (before the body)", self.call(
            "POST", "/advisories/NOPE/amendments", "feed", {}), 404)
        self.expect("R4-1", "a stale amendment is stale_time", self.call(
            "POST", "/advisories/A1/amendments", "feed", {"day": 4, "severity": 50}), 409, "stale_time")
        for caller in ("scanner", "ops", "t1"):
            self.expect("R4-1", f"{caller} may not amend", self.call(
                "POST", "/advisories/A1/amendments", caller, {"day": 6, "severity": 50}), 403)

    # --- withdrawals: R4-2 ------------------------------------------------------------------

    def section_withdrawals(self) -> None:
        self.libz_world()
        self.publish(adv_body("A2", "libz", [rng("1.0.0", "2.0.0")], 50, 3))
        self.call("POST", "/advisories/A2/exploited", "feed", {"day": 3})
        self.same("R4-2", "d1 is exposed to A2 before the withdrawal", (self.exposure("d1", "A2") or {}).get("opened_day"), 3)
        resp = self.call("POST", "/advisories/A2/withdrawal", "feed", {"day": 6}, key="K-wd")
        record = (resp["json"] or {}).get("advisory", {})
        self.expect("R4-2", "a withdrawal is 200", resp, 200)
        self.same("R4-2", "the record keeps its ranges and severity and sets withdrawn_day",
                  {k: record.get(k) for k in ("ranges", "severity", "withdrawn_day", "amended_day", "exploited_day")},
                  {"ranges": [rng("1.0.0", "2.0.0")], "severity": 50, "withdrawn_day": 6, "amended_day": None,
                   "exploited_day": 3})
        self.expect("R4-2", "a withdrawal replays", self.call(
            "POST", "/advisories/A2/withdrawal", "feed", {"day": 6}, key="K-wd"), 200, body=resp["json"])
        self.expect("R4-2", "GET of a withdrawn advisory still works", self.call("GET", "/advisories/A2", "ops"),
                    200, body=resp["json"])
        self.same("R4-2", "the withdrawal closes the exposure", self.exposure("d1", "A2"), None)
        self.same("R4-2", "as of day 5 the exposure still shows", (self.exposure("d1", "A2", as_of=5) or {}).get("opened_day"), 3)
        for path, body in (("amendments", {"day": 7, "severity": 10}), ("withdrawal", {"day": 7}),
                           ("exploited", {"day": 7})):
            self.expect("R4-2", f"{path} on a withdrawn advisory is 409 withdrawn", self.call(
                "POST", f"/advisories/A2/{path}", "feed", body), 409, "withdrawn")
        self.expect("R4-2", "stale_time comes before withdrawn", self.call(
            "POST", "/advisories/A2/withdrawal", "feed", {"day": 5}), 409, "stale_time")
        self.expect("R4-2", "a withdrawal body with any other key is 422", self.call(
            "POST", "/advisories/A1/withdrawal", "feed", {"day": 7, "reason": "x"}), 422, "validation_failed")
        self.expect("R4-2", "a withdrawal of an unknown advisory is 404", self.call(
            "POST", "/advisories/NOPE/withdrawal", "feed", {"day": 7}), 404)
        self.scan_plain("d2", {"libz": "1.0.0"}, 7)
        self.same("R4-2", "a withdrawn advisory exposes nothing new", self.exposure("d2", "A2"), None)
        self.same("R4-2", "an advisory not withdrawn still exposes", (self.exposure("d2", "A1") or {}).get("opened_day"), 7)

    # --- since: R4-3 ------------------------------------------------------------------------

    def section_since(self) -> None:
        self.libz_world()
        self.publish(adv_body("A3", "libz", [rng("1.0.0", "2.0.0")], 50, 7))
        self.bump(9)
        resp = self.call("POST", "/advisories/A3/exploited", "feed", {"day": 10, "since": 8})
        self.expect("R4-3", "a flag with since is 200", resp, 200)
        self.same("R4-3", "exploited_day becomes since", (resp["json"] or {}).get("advisory", {}).get("exploited_day"), 8)
        self.same("R4-3", "as of day 7 the exposure is not exploited",
                  (self.exposure("d1", "A3", as_of=7) or {}).get("exploited"), False)
        self.same("R4-3", "as of day 8 it is exploited (since 8 ≤ 8)",
                  (self.exposure("d1", "A3", as_of=8) or {}).get("exploited"), True)
        self.same("R4-6", "as of day 8 known on day 9 it is not exploited: the flag came on day 10",
                  (self.exposure("d1", "A3", as_of=8, known=9) or {}).get("exploited"), False)
        self.same("R4-6", "as of day 8 known on day 10 it is exploited",
                  (self.exposure("d1", "A3", as_of=8, known=10) or {}).get("exploited"), True)
        self.expect("R4-3", "flagging again is already_exploited", self.call(
            "POST", "/advisories/A3/exploited", "feed", {"day": 10, "since": 9}), 409, "already_exploited")
        for body, label in (({"day": 10, "since": 11}, "since after day"), ({"day": 10, "since": -1}, "since -1"),
                            ({"day": 10, "since": None}, "since null"), ({"day": 10, "since": "8"}, "since a string"),
                            ({"day": 10, "since": 8.5}, "since a fraction")):
            self.expect("R4-3", f"a flag with {label} is 422", self.call(
                "POST", "/advisories/A1/exploited", "feed", body), 422, "validation_failed")
        self.publish(adv_body("A4", "libz", [rng("1.0.0", "2.0.0")], 50, 10))
        self.expect("R4-3", "since before publication is 409 before_publication", self.call(
            "POST", "/advisories/A4/exploited", "feed", {"day": 10, "since": 9}), 409, "before_publication")
        self.expect("R4-3", "since equal to publication is fine", self.call(
            "POST", "/advisories/A4/exploited", "feed", {"day": 10, "since": 10}), 200)
        self.expect("R4-3", "a flag without since still uses its day", self.call(
            "POST", "/advisories/A1/exploited", "feed", {"day": 10}), 200)
        self.same("R4-3", "...so A1's exploited_day is 10", self.advisory_record("A1").get("exploited_day"), 10)

    # --- late scans: R4-4, R4-5 --------------------------------------------------------------

    def section_late_scans(self) -> None:
        self.reset()
        for version in ("1.0.0", "1.1.0", "1.3.0"):
            self.rel("libz", version)
        self.publish(adv_body("A1", "libz", [rng("1.0.0", "1.2.0")], 75, 1))
        self.scan_plain("d1", {"libz": "1.3.0"}, 2)
        self.bump(20)
        self.same("R4-6", "before the late scans, d1 is not exposed as of day 12", self.exposure("d1", "A1", as_of=12), None)
        self.scan_plain("d1", {"libz": "1.0.0"}, 10, key="K-late")
        self.same("R4-5", "a scan 10 days late opens the exposure from its day",
                  (self.exposure("d1", "A1") or {}).get("opened_day"), 10)
        self.same("R4-4", "fix_by from the late opened_day (10 + 30)", (self.exposure("d1", "A1") or {}).get("fix_by"), 40)
        self.same("R4-5", "a late scan does not move the highest accepted day", self.summary().get("day"), 20)
        self.scan_plain("d1", {"libz": "1.3.0"}, 15)
        self.same("R4-5", "a later late scan closes it today", self.exposure("d1", "A1"), None)
        self.same("R4-4", "as of day 12 it shows (between the two late scans)",
                  (self.exposure("d1", "A1", as_of=12) or {}).get("version"), "1.0.0")
        self.same("R4-4", "as of day 15 it is closed", self.exposure("d1", "A1", as_of=15), None)
        self.same("R4-4", "as of day 9 it had not opened", self.exposure("d1", "A1", as_of=9), None)
        self.scan_plain("d1", {"libz": "1.1.0"}, 6)
        self.same("R4-5", "a scan 14 days late (6 = 20 - 14) is accepted, and it changes days 6-9 only",
                  [(self.exposure("d1", "A1", as_of=d) or {}).get("version") for d in (5, 6, 9, 12, 16)],
                  [None, "1.1.0", "1.1.0", "1.0.0", None])
        self.same("R4-4", "as of day 12 the exposure opened on day 6 (one period from 6 to 15)",
                  (self.exposure("d1", "A1", as_of=12) or {}).get("opened_day"), 6)
        self.expect("R4-5", "a scan 15 days late is stale_time", self.call(
            "POST", "/deployments/d1/scans", "scanner", {"day": 5, "packages": []}), 409, "stale_time")
        self.expect("R4-5", "a retry of a late scan replays", self.call(
            "POST", "/deployments/d1/scans", "scanner", {"day": 10, "packages": [{"package": "libz", "version": "1.0.0"}]},
            key="K-late"), 200)
        deployment = (self.call("GET", "/deployments/d1", "ops")["json"] or {}).get("deployment", {})
        self.same("R4-5", "the record runs what the latest-day scan said and last_scan_day is the highest day",
                  {k: deployment.get(k) for k in ("packages", "last_scan_day")},
                  {"packages": [{"ecosystem": "plain", "package": "libz", "version": "1.3.0"}], "last_scan_day": 15})
        self.expect("R4-5", "every other request still needs the highest day: a release on day 19", self.call(
            "POST", "/releases", "feed", {"package": "libz", "version": "9.0.0", "day": 19}), 409, "stale_time")
        self.same("R4-6", "known=19 reads day 12 as known before the day-20 request: nothing then",
                  self.exposure("d1", "A1", as_of=12, known=19), None)
        self.same("R4-6", "known=20 equals the read without known",
                  self.call("GET", "/exposures", "ops", params={"as_of": 12, "known": 20})["raw"],
                  self.call("GET", "/exposures", "ops", params={"as_of": 12})["raw"])

    # --- known: R4-6 --------------------------------------------------------------------------

    def section_known(self) -> None:
        self.libz_world()
        self.bump(10)
        for path in ("/exposures", "/summary"):
            for params, label in (({"known": "5"}, "known without as_of"), ({"as_of": "5", "known": "4"}, "known < as_of"),
                                  ({"as_of": "5", "known": "11"}, "known after the highest day"),
                                  ({"as_of": "5", "known": "x"}, "known not a number"),
                                  ({"as_of": "5", "known": ""}, "known empty"),
                                  ({"as_of": "5", "known": "-6"}, "known negative"),
                                  ({"as_of": "5", "known": "6.0"}, "known 6.0")):
                self.expect("R4-6", f"{path} with {label} is 422", self.call("GET", path, "ops", params=params),
                            422, "validation_failed")
            self.expect("R4-6", f"{path} with known twice is 422", self.call(
                "GET", path, "ops", params=[("as_of", "5"), ("known", "6"), ("known", "6")]), 422, "validation_failed")
            for known in ("5", "7", "10", "07"):
                self.expect("R4-6", f"{path}?as_of=5&known={known} is 200", self.call(
                    "GET", path, "ops", params={"as_of": "5", "known": known}), 200)
        self.expect("R4-6", "/deployments/{id} ignores known", self.call(
            "GET", "/deployments/d1", "ops", params={"as_of": "5", "known": "x"}), 200)
        self.expect("R4-6", "known is checked after as_of (both bad is 422)", self.call(
            "GET", "/exposures", "ops", params={"as_of": "99", "known": "x"}), 422, "validation_failed")
        self.same("R4-6", "the summary with known reports day as_of", self.summary(as_of=5, known=7).get("day"), 5)

    # --- acceptances: R4-7 ---------------------------------------------------------------------

    def section_acceptances(self) -> None:
        self.reset()
        self.rel("libz", "1.0.0")
        self.publish(adv_body("A1", "libz", [rng("1.0.0", None)], 95, 1))
        self.scan_plain("d1", {"libz": "1.0.0"}, 1)
        self.scan_plain("D9", {"libz": "1.0.0"}, 1)
        self.bump(10)
        before = self.exposure("d1", "A1") or {}
        self.same("R4-7", "before acceptance d1/A1 is overdue (fix_by 8 < 10)",
                  {k: before.get(k) for k in ("fix_by", "overdue", "accepted_until")},
                  {"fix_by": 8, "overdue": True, "accepted_until": None})
        body = {"deployment_id": "d1", "advisory_id": "A1", "until": 20, "day": 10}
        resp = self.call("POST", "/acceptances", "t1", body, key="K-acc")
        self.expect("R4-7", "a team accepts its own exposure: 201", resp, 201,
                    body={"acceptance": {"deployment_id": "d1", "advisory_id": "A1", "from": 10, "until": 20}})
        self.expect("R4-7", "an acceptance replays", self.call("POST", "/acceptances", "t1", body, key="K-acc"),
                    201, body=resp["json"])
        after = self.exposure("d1", "A1") or {}
        self.same("R4-7", "accepted: accepted_until 20 and not overdue",
                  {k: after.get(k) for k in ("overdue", "accepted_until")}, {"overdue": False, "accepted_until": 20})
        summary = self.summary()
        self.same("R4-7", "the summary: the accepted exposure counts as open, not overdue, and weighs 0",
                  {k: summary.get(k) for k in ("open_exposures", "overdue", "risk")},
                  {"open_exposures": 2, "overdue": 1, "risk": 4 * 95 * 5})
        past = self.exposure("d1", "A1", as_of=9) or {}
        self.same("R4-7", "as of day 9 (before from) it was not accepted",
                  {k: past.get(k) for k in ("overdue", "accepted_until")}, {"overdue": True, "accepted_until": None})
        self.expect("R4-7", "ops may accept too, with a longer until", self.call(
            "POST", "/acceptances", "ops", {**body, "until": 30, "day": 12}), 201)
        self.same("R4-7", "accepted_until is the highest until covering the day",
                  (self.exposure("d1", "A1") or {}).get("accepted_until"), 30)
        self.same("R4-7", "as of day 11 only the first acceptance covers it",
                  (self.exposure("d1", "A1", as_of=11) or {}).get("accepted_until"), 20)
        self.bump(31)
        late = self.exposure("d1", "A1") or {}
        self.same("R4-7", "after until, the exposure is overdue again",
                  {k: late.get(k) for k in ("overdue", "accepted_until")}, {"overdue": True, "accepted_until": None})
        cases = [("feed", body | {"day": 31, "until": 40}, 403, None, "feed may not accept"),
                 ("scanner", body | {"day": 31, "until": 40}, 403, None, "scanner may not accept"),
                 ("feed", {"x": 1}, 403, None, "permission comes before the body"),
                 ("t2", body | {"day": 31, "until": 40}, 404, None, "another team's deployment is 404 to a team"),
                 ("t2", body | {"day": 31, "until": 30}, 422, "validation_failed", "the body comes before the 404"),
                 ("ops", body | {"deployment_id": "nope", "day": 31, "until": 40}, 404, None, "an unknown deployment"),
                 ("ops", body | {"advisory_id": "A9", "day": 31, "until": 40}, 409, "not_exposed", "an unknown advisory"),
                 ("ops", body | {"deployment_id": "d2", "day": 31, "until": 40}, 409, "not_exposed",
                  "a deployment with no exposure to it"),
                 ("ops", body | {"day": 30, "until": 40}, 409, "stale_time", "a stale day"),
                 ("ops", body | {"day": 31, "until": 30}, 422, "validation_failed", "until before day"),
                 ("ops", {k: v for k, v in body.items() if k != "until"}, 422, "validation_failed", "no until"),
                 ("ops", body | {"day": 31, "until": 40, "from": 31}, 422, "validation_failed", "an extra key"),
                 ("ops", body | {"day": 31, "until": "40"}, 422, "validation_failed", "until a string"),
                 ("ops", body | {"day": 31, "until": 1000000000}, 422, "validation_failed", "until of 10 digits"),
                 ("ops", body | {"deployment_id": "d 1", "day": 31, "until": 40}, 422, "validation_failed",
                  "an ill-formed id")]
        for caller, sent, status, code, label in cases:
            self.expect("R4-7", f"acceptance: {label} → {status}", self.call("POST", "/acceptances", caller, sent),
                        status, code)
        self.expect("R4-7", "until equal to day is fine", self.call(
            "POST", "/acceptances", "t1", body | {"day": 31, "until": 31}), 201)

    # --- import of a stage-3 export: R4-10 --------------------------------------------------------

    def section_import_stage3(self) -> None:
        writes3 = [
            ("/releases", "feed", {"package": "libz", "version": "1.0.0", "day": 0}, "S3-rel"),
            ("/advisories", "feed", adv_body("A1", "libz", [rng("1.0.0", None)], 75, 1), "S3-adv"),
            ("/deployments/d1/scans", "scanner", {"day": 3, "packages": [{"package": "libz", "version": "1.0.0"}]},
             "S3-scan"),
        ]
        if self.older(self.stage3, "stage-3", writes3) is None:
            return
        self.same("R4-10", "an imported advisory has amended_day and withdrawn_day null",
                  {k: self.advisory_record("A1").get(k, "(missing)") for k in ("amended_day", "withdrawn_day")},
                  {"amended_day": None, "withdrawn_day": None})
        self.same("R4-10", "imported exposures carry accepted_until null",
                  [(r["deployment_id"], r.get("accepted_until", "(missing)")) for r in self.rows()], [("d1", None)])
        self.expect("R4-10", "a scan below the document's highest day is stale_time, even within 14 days", self.call(
            "POST", "/deployments/d2/scans", "scanner", {"day": 2, "packages": []}), 409, "stale_time")
        self.expect("R4-10", "a stage-3 document has history: as_of 1 is 200", self.call(
            "GET", "/summary", "ops", params={"as_of": 1}), 200)
        self.expect("R4-10", "known below the document's highest day is 422", self.call(
            "GET", "/summary", "ops", params={"as_of": 1, "known": 2}), 422, "validation_failed")
        self.expect("R4-10", "known at the document's highest day is 200", self.call(
            "GET", "/summary", "ops", params={"as_of": 1, "known": 3}), 200)
        self.expect("R4-10", "the quarter continues: an acceptance on day 3", self.call(
            "POST", "/acceptances", "ops", {"deployment_id": "d1", "advisory_id": "A1", "until": 9, "day": 3}), 201)

    # --- run ----------------------------------------------------------------------------------------

    STAGE4 = ("amendments", "withdrawals", "since", "late_scans", "known", "acceptances", "import_stage3")

    def run(self, only: Optional[List[str]] = None) -> dict:
        crashed = []
        earlier = c2.Probe.SECTIONS + c3.Probe.STAGE3
        for name in earlier + self.STAGE4:
            if only and name not in only:
                continue
            self.legacy = name in c2.Probe.SECTIONS
            self.inherited = name in earlier
            try:
                getattr(self, f"section_{name}")()
            except Exception as error:  # pylint: disable=broad-except
                crashed.append(f"{name}: {type(error).__name__}: {error}"[:400])
        self.legacy = self.inherited = False
        failed = [r for r in self.results if not r["ok"]]
        return {"checks": len(self.results), "passed": len(self.results) - len(failed),
                "failed": len(failed), "crashed_sections": crashed,
                "failures_by_id": sorted({r["id"] for r in failed}), "failures": failed,
                "changed_by_stage_4": self.changed, "ok": not failed and not crashed}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    for n in (1, 2, 3):
        parser.add_argument(f"--stage{n}-base")
    parser.add_argument("--out", default="/work/contract.json")
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args()
    probe = Probe(args.base, args.stage1_base, args.stage2_base, args.stage3_base)
    report = probe.run(args.only)
    report["all"] = probe.results
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump(report, out, indent=2, default=lambda b: b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b))
    print(json.dumps({k: report[k] for k in ("ok", "checks", "passed", "failed", "failures_by_id", "crashed_sections")}
                     | {"changed_by_stage_4": len(report["changed_by_stage_4"])}))
    for change in report["changed_by_stage_4"]:
        print(f"CHANGED {change['id']} {change['check']}: now {json.dumps(change['now'], default=str)[:160]}")
    for failure in report["failures"][:40]:
        print(f"FAIL {failure['id']} {failure['check']}: expected {json.dumps(failure['expected'], default=str)[:200]} "
              f"got {json.dumps(failure['actual'], default=str)[:300]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
