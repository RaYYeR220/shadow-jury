"""Stage-4 requests at full data volume (§2 limits), run after limits_check.py has built the 180-day fleet
and after its kill-and-restart check:

    python limits4.py load  --out /out/limits4.json                          # stage-4 requests, 50 in flight
    python limits4.py after --state /out/limits4.json --out /out/limits4-after.json   # after kill+start

At full volume: reading the past as known (`as_of` with `known`, every page), 50 late scans in flight,
acceptances, amendments and withdrawals in flight. Every answer within 1 s; every answer read before the
kill is the same after it; repeats of stage-4 requests answer the first response after the kill.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import limits_check as L  # noqa: E402

OPS, SCAN, FEED = L.OPS, L.SCAN, L.FEED


def key():
    return f"l4-{random.getrandbits(96):024x}"


def post(path, body, token, k=None):
    h = {"Authorization": f"Bearer {token}", "Idempotency-Key": k or key()}
    t0 = time.monotonic()
    r = L.client().post(path, json=body, headers=h)
    el = time.monotonic() - t0
    with L.LOCK:
        L.STATS["requests"] += 1
        if el > L.STATS["slowest"]:
            L.STATS["slowest"], L.STATS["slowest_what"] = el, f"POST {path}"
        if el > L.LIMIT:
            L.STATS["late"] += 1
            L.fail(f"POST {path} took {el:.2f}s > 1s")
    return r


def snapshot(H):
    snap = {"summary": L.call("GET", "/summary", OPS).json()}
    for a, k in ((H - 30, H - 20), (H - 10, H - 3), (H - 3, H), (H, H)):
        snap[f"sum {a} {k}"] = L.call("GET", "/summary", OPS, params={"as_of": a, "known": k}).json()
        r = L.call("GET", "/exposures", OPS, params={"as_of": a, "known": k, "limit": 500})
        snap[f"page {a} {k}"] = r.json()
    snap["known full"] = L.all_exposures(as_of=H - 10, known=H - 3)
    snap["page now"] = L.call("GET", "/exposures", OPS, params={"limit": 500}).json()
    return snap


def phase_load(out):
    t0 = time.time()
    res = {"ok": False}
    H = L.call("GET", "/summary", OPS).json()["day"]
    res["day"] = H
    exps = L.all_exposures()
    res["open_before"] = len(exps)
    # reading the past as known, at full volume
    before = snapshot(H)
    # 50 late scans in flight: each deployment re-reported, as it ran 10 days ago, 10 days late
    deps = sorted({e["deployment_id"] for e in exps})[:50]

    def late_scan(d):
        r = L.call("GET", f"/deployments/{d}", OPS, params={"as_of": H - 10})
        if r.status_code != 200:
            L.fail(f"GET deployment {d} as_of: {r.status_code}")
            return None
        pk = r.json()["deployment"]["packages"]
        r = post(f"/deployments/{d}/scans", {"day": H - 10, "packages": pk}, SCAN)
        if r.status_code != 200:
            L.fail(f"late scan {d} day {H - 10}: {r.status_code} {r.text[:200]}")
        return r.status_code

    L.parallel(50, deps, late_scan)
    # acceptances in flight on 100 open exposures
    acc = exps[::max(1, len(exps) // 100)][:100]

    def accept(e):
        k = key()
        r = post("/acceptances", {"deployment_id": e["deployment_id"], "advisory_id": e["advisory_id"],
                                  "until": H + 30, "day": H}, OPS, k)
        if r.status_code != 201:
            L.fail(f"acceptance {e['deployment_id']}/{e['advisory_id']}: {r.status_code} {r.text[:200]}")
        return [k, e["deployment_id"], e["advisory_id"], r.status_code, r.text]

    res["acceptances"] = L.parallel(50, acc, accept)
    # amendments and withdrawals in flight
    advs = sorted({e["advisory_id"] for e in exps})
    amend = advs[:20]
    withdraw = advs[20:23]

    def do_amend(a):
        k = key()
        r = post(f"/advisories/{a}/amendments", {"day": H, "severity": 95}, FEED, k)
        if r.status_code != 200:
            L.fail(f"amend {a}: {r.status_code} {r.text[:200]}")
        return [k, a, r.status_code, r.text]

    def do_withdraw(a):
        r = post(f"/advisories/{a}/withdrawal", {"day": H}, FEED)
        if r.status_code != 200:
            L.fail(f"withdraw {a}: {r.status_code} {r.text[:200]}")
        return r.status_code

    res["amendments"] = L.parallel(20, amend, do_amend)
    L.parallel(3, withdraw, do_withdraw)
    # what holds now: accepted, amended, withdrawn
    now = L.all_exposures()
    byk = {(e["deployment_id"], e["advisory_id"]): e for e in now}
    for _, d, a, st, _ in res["acceptances"]:
        e = byk.get((d, a))
        if a in withdraw:
            if e is not None:
                L.fail(f"withdrawn {a} still exposes {d}")
        elif e is None or e.get("accepted_until") != H + 30 or e.get("overdue") is not False:
            L.fail(f"acceptance not shown on {d}/{a}: {e}")
    for e in now:
        if e["advisory_id"] in withdraw:
            L.fail(f"withdrawn advisory still exposes: {e}")
            break
    res["open_after"] = len(now)
    # the past before the late scans was read; the past as known at H is unchanged by later requests
    again = snapshot(H)
    for k in [k for k in before if k.startswith(("sum", "page")) and k.endswith(f" {H - 20}")]:
        if again[k] != before[k]:
            L.fail(f"known read {k} changed after later requests")
    res["snapshot"] = again
    res["seconds"] = round(time.time() - t0, 1)
    res.update(L.STATS)
    res["failures"] = L.FAILS[:40]
    res["ok"] = not L.FAILS
    with open(out, "w") as f:
        json.dump(res, f)
    print(json.dumps({k: res[k] for k in ("ok", "day", "open_before", "open_after", "requests", "slowest",
                                          "slowest_what", "late", "seconds")}))
    for x in L.FAILS[:20]:
        print(x)
    return res["ok"]


def phase_after(state, out):
    rec = json.load(open(state))
    H = rec["day"]
    now = snapshot(H)
    for k, v in rec["snapshot"].items():
        if now.get(k) != v:
            L.fail(f"after restart, read {k!r} changed")
    for k, d, a, st, text in rec["acceptances"][:10]:
        r = post("/acceptances", {"deployment_id": d, "advisory_id": a, "until": H + 30, "day": H}, OPS, k)
        if (r.status_code, r.json()) != (st, json.loads(text)):
            L.fail(f"acceptance repeat after restart {d}/{a}: {r.status_code} {r.text[:200]}")
    for k, a, st, text in rec["amendments"][:10]:
        r = post(f"/advisories/{a}/amendments", {"day": H, "severity": 95}, FEED, k)
        if (r.status_code, r.json()) != (st, json.loads(text)):
            L.fail(f"amendment repeat after restart {a}: {r.status_code} {r.text[:200]}")
    res = {"ok": not L.FAILS, "failures": L.FAILS[:40], **L.STATS}
    with open(out, "w") as f:
        json.dump(res, f)
    print(json.dumps({k: res[k] for k in ("ok", "requests", "slowest", "slowest_what", "late")}))
    for x in L.FAILS[:20]:
        print(x)
    return res["ok"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["load", "after"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--state")
    a = ap.parse_args()
    try:
        ok = phase_load(a.out) if a.phase == "load" else phase_after(a.state, a.out)
    except Exception as e:  # noqa: BLE001
        print(f"{type(e).__name__}: {e}")
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
