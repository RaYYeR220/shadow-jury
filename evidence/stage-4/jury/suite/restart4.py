"""Stage-4 state across a kill with no chance to shut down (§2): amendments, withdrawals, late exploit flags,
late scans, acceptances, the past as known, and §12 repeats of the stage-4 requests.

    python restart4.py before --state S    # build stage-4 state, record every answer
    python restart4.py after  --state S    # after kill+start: every answer still true
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import OPS, Api, new_key, std_doc  # noqa: E402

FAILS: list[str] = []
OPEN = [{"introduced": None, "fixed": None}]


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def reads(api):
    out = {"now": api.all_exposures(), "summary": api.summary().json,
           "advisories": {a: api.get(f"/advisories/{a}", token=OPS).json for a in ("A1", "A2", "A3")},
           "deployments": {d: api.deployment(d).json for d in ("d1", "d2", "d3")}}
    for a, k in ((5, 5), (5, 12), (8, 20), (15, 20)):
        out[f"ex {a} {k}"] = api.all_exposures(as_of=a, known=k)
        out[f"sum {a} {k}"] = api.summary(as_of=a, known=k).json
    for a in (3, 8, 12, 19):
        out[f"ex {a}"] = api.all_exposures(as_of=a)
        out[f"dep {a}"] = api.deployment("d1", as_of=a).json
    return out


def phase_before(path):
    api = Api(carried=False)
    api.reset(std_doc())
    rec = {"keys": {}}

    def ok(name, r, status=(200, 201)):
        check(r.status in status, f"{name}: {r}")
        return r

    for p in ("libz", "libq"):
        for v in ("1.0.0", "2.0.0"):
            ok(f"release {p} {v}", api.release(p, v, day=0))
    ok("advisory A1", api.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=50, day=1))
    ok("advisory A2", api.advisory("A2", "libq", OPEN, severity=80, day=1))
    ok("advisory A3", api.advisory("A3", "libz", OPEN, severity=30, day=2))
    ok("scan d1", api.scan("d1", [("libz", "1.0.0"), ("libq", "1.0.0")], day=10))
    ok("scan d3", api.scan("d3", [("libz", "1.0.0")], day=12))
    for d in (12, 20):
        ok(f"tick {d}", api.release("tick", f"{d}.0.0", day=d))
    k = new_key()
    rec["keys"]["late scan"] = [k, ok("late scan d1", api.scan("d1", [("libz", "1.0.0"), ("libq", "1.0.0")], day=7, key=k)).json]
    ok("late scan d2", api.scan("d2", [("libq", "1.0.0")], day=9))
    k = new_key()
    rec["keys"]["amend"] = [k, ok("amend A1", api.amend("A1", 20, severity=95, key=k)).json]
    k = new_key()
    rec["keys"]["withdraw"] = [k, ok("withdraw A3", api.withdraw("A3", 20, key=k)).json]
    k = new_key()
    rec["keys"]["flag"] = [k, ok("flag A2", api.exploited("A2", 20, since=14, key=k)).json]
    k = new_key()
    rec["keys"]["accept"] = [k, ok("accept d1 A2", api.accept("d1", "A2", 40, 20, key=k)).json]
    rec["reads"] = reads(api)
    with open(path, "w") as f:
        json.dump(rec, f)


def phase_after(path):
    rec = json.load(open(path))
    api = Api(carried=False)
    now = reads(api)
    for k, v in rec["reads"].items():
        check(now.get(k) == v, f"after restart, read {k!r} changed: {v!r} -> {now.get(k)!r}")
    k, body = rec["keys"]["late scan"]
    r = api.scan("d1", [("libz", "1.0.0"), ("libq", "1.0.0")], day=7, key=k)
    check(r.status == 200 and r.json == body, f"late scan repeat after restart: {r}")
    k, body = rec["keys"]["amend"]
    r = api.amend("A1", 20, severity=95, key=k)
    check(r.status == 200 and r.json == body, f"amendment repeat after restart: {r}")
    k, body = rec["keys"]["withdraw"]
    r = api.withdraw("A3", 20, key=k)
    check(r.status == 200 and r.json == body, f"withdrawal repeat after restart: {r}")
    k, body = rec["keys"]["flag"]
    r = api.exploited("A2", 20, since=14, key=k)
    check(r.status == 200 and r.json == body, f"flag repeat after restart: {r}")
    k, body = rec["keys"]["accept"]
    r = api.accept("d1", "A2", 40, 20, key=k)
    check(r.status == 201 and r.json == body, f"acceptance repeat after restart: {r}")
    r = api.amend("A3", 20, severity=1)
    check(r.status == 409 and r.code == "withdrawn", f"withdrawal lost after restart: {r}")
    r = api.scan("d2", [("libq", "2.0.0")], day=5)
    check(r.status == 409 and r.code == "stale_time", f"late-scan window after restart (day 5 < 20 - 14): {r}")
    r = api.scan("d2", [("libq", "2.0.0")], day=6)
    check(r.status == 200, f"late-scan window after restart (day 6 = 20 - 14): {r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["before", "after"])
    ap.add_argument("--state", default="/out/restart4-state.json")
    a = ap.parse_args()
    try:
        {"before": phase_before, "after": phase_after}[a.phase](a.state)
    except Exception as e:  # noqa: BLE001
        FAILS.append(f"{type(e).__name__}: {e}")
    for f in FAILS:
        print(f)
    print(json.dumps({"phase": a.phase, "ok": not FAILS, "failures": len(FAILS)}))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
