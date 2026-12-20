"""§2 limits at their stated maximum, run from inside the service's Docker network.

    python limits_check.py load   --out /out/limits.json     # full data volume, 180 days, 50 in flight
    python limits_check.py after  --out /out/limits-after.json --state /out/limits.json   # after kill+start

Data volume: 20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories,
30 packages per deployment, 180 days. Stage 2: the 100 packages are spread over the four ecosystems. Every response must come within 1 s (10 s for reset and
import), the plans must obey rules 3 and 4, exposures must match an independent model, and 50
requests in flight must all be answered correctly in time.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import functools
import json
import os
import random
import sys
import threading
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from model import Model, cmp, key_of, split_key  # noqa: E402

ECOS = ("plain", "wren", "heron", "crane")


def entry(key, v):
    eco, name = split_key(key)
    return {"ecosystem": eco, "package": name, "version": v}


def make_version(eco, j, rnd):
    a, b = 1 + j // 10, j % 10
    odd = j % 7 == 0
    if eco == "plain":
        return f"{a}.{b}.{rnd.randint(0, 3) if odd else 0}"
    if eco == "wren":
        return f"{a}.{b}.0-rc.{rnd.randint(1, 3)}" if odd else f"{a}.{b}.0"
    if eco == "heron":
        return f"{a}.{b}{rnd.choice(['rc1', '.post1', '.dev0', 'a2'])}" if odd else f"{a}.{b}"
    return f"{a}.{b}~rc1-1" if odd else f"{a}.{b}-{rnd.randint(1, 3)}"

BASE = os.environ.get("EXPOSURE_BASE", "http://127.0.0.1:18401").rstrip("/")
LIMIT = 1.0
BIG_LIMIT = 10.0
FEED, SCAN, OPS = "lim-feed", "lim-scan", "lim-ops"
FAILS: list[str] = []
STATS = {"requests": 0, "slowest": 0.0, "slowest_what": "", "late": 0}
LOCK = threading.Lock()
LOCAL = threading.local()


def client():
    c = getattr(LOCAL, "c", None)
    if c is None:
        c = LOCAL.c = httpx.Client(base_url=BASE, timeout=30)
    return c


def call(method, path, token=None, body=None, params=None, limit=LIMIT, key=True):
    h = {}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if method == "POST" and key and not path.startswith("/_test/"):
        h["Idempotency-Key"] = f"lim-{random.getrandbits(96):024x}"
    t0 = time.monotonic()
    if isinstance(body, (bytes, str)):
        r = client().request(method, path, content=body, headers={**h, "Content-Type": "application/json"},
                             params=params)
    else:
        r = client().request(method, path, json=body, headers=h, params=params)
    el = time.monotonic() - t0
    with LOCK:
        STATS["requests"] += 1
        if el > STATS["slowest"]:
            STATS["slowest"], STATS["slowest_what"] = el, f"{method} {path}"
        if el > limit:
            STATS["late"] += 1
            if STATS["late"] <= 10:
                FAILS.append(f"{method} {path} took {el:.2f}s > {limit}s")
    return r


def fail(msg):
    with LOCK:
        if len(FAILS) < 60:
            FAILS.append(msg)


def world(seed):
    rnd = random.Random(seed)
    teams = [{"team_id": f"team-{i:02d}", "token": f"lim-team-{i:02d}"} for i in range(20)]
    deps = [{"deployment_id": f"dep-{i:03d}", "team_id": teams[i % 20]["team_id"],
             "criticality": rnd.randint(1, 5), "windows": sorted(rnd.sample(range(7), rnd.randint(1, 3)))}
            for i in range(300)]
    pkgs = [key_of(ECOS[i % 4], f"pkg-{i:03d}") for i in range(100)]
    versions = {}
    for p in pkgs:   # 30 distinct versions, oldest first
        eco = split_key(p)[0]
        vs = sorted({make_version(eco, j, rnd) for j in range(30)}, key=functools.cmp_to_key(
            lambda x, y, e=eco: cmp(e, x, y)))
        assert len(vs) == 30
        versions[p] = vs
    advs = []
    for a in range(600):
        p = pkgs[a % 100]
        vs = versions[p]
        ranges = []
        for _ in range(rnd.randint(1, 10)):
            i = rnd.randrange(0, 28)
            j = rnd.randrange(i + 1, 30)
            ranges.append({"introduced": vs[i] if rnd.random() < 0.9 else None,
                           "fixed": vs[j] if rnd.random() < 0.95 else None})
        eco, name = split_key(p)
        advs.append({"advisory_id": f"ADV-{a:04d}", "ecosystem": eco, "package": name, "ranges": ranges,
                     "severity": rnd.randint(0, 100), "likelihood": rnd.randint(0, 1000)})
    running = {}
    for d in deps:
        chosen = rnd.sample(pkgs, 30)
        running[d["deployment_id"]] = {p: versions[p][rnd.randrange(0, 20)] for p in chosen}
    return teams, deps, pkgs, versions, advs, running


def parallel(n, items, fn):
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(fn, items))


def all_exposures(token=OPS, **extra):
    out, after = [], None
    while True:
        p = {"limit": 500, **extra}
        if after:
            p["after"] = after
        r = call("GET", "/exposures", token, params=p)
        if r.status_code != 200:
            fail(f"GET /exposures {r.status_code} {r.text[:200]}")
            return out
        j = r.json()
        out.extend(j["exposures"])
        if not j["has_more"]:
            return out
        after = f"{j['exposures'][-1]['deployment_id']}/{j['exposures'][-1]['advisory_id']}"


PLAN_MARGIN = 0.5   # margin under §2's 1 s for every full-volume plan, before and right after a restart
                    # (the Examiner's latency margin; the Lead asked for it after finding F3-1)


def play_days(m, rnd, days):
    """A plan every day, checked against rules 3 and 4; scans carry out part of each plan."""
    plans_checked, slowest = 0, 0.0
    for day in days:
        slots = rnd.choice([12, 36, 1000]) if day % 5 else 1000
        t0 = time.monotonic()
        r = call("POST", "/plans", OPS, {"day": day, "slots": slots})
        slowest = max(slowest, time.monotonic() - t0)
        if r.status_code != 201:
            fail(f"plan day {day}: {r.status_code} {r.text[:200]}")
            continue
        ups = r.json()["plan"]["upgrades"]
        bad = m.check_plan(day, slots, ups)
        plans_checked += 1
        if bad:
            fail(f"plan day {day} slots {slots}: {bad[:3]}")
        carried = {}
        for u in ups[: rnd.randint(0, 40)]:
            carried.setdefault(u["deployment_id"], dict(m.deps[u["deployment_id"]]["runs"]))[
                key_of(u.get("ecosystem", "plain"), u["package"])] = u["version"]
        for dep, pk in sorted(carried.items()):
            r = call("POST", f"/deployments/{dep}/scans", SCAN,
                     {"day": day, "packages": [entry(p, v) for p, v in sorted(pk.items())]})
            if r.status_code != 200:
                fail(f"scan day {day} {dep}: {r.status_code} {r.text[:200]}")
            m.scan(dep, [entry(p, v) for p, v in pk.items()])
        if day % 30 == 29:
            s = call("GET", "/summary", OPS)
            if s.status_code != 200 or s.json().get("day") != day:
                fail(f"summary day {day}: {s.status_code} {s.text[:200]}")
            if s.status_code == 200 and s.json().get("open_exposures") != len(m.open_exposures()):
                fail(f"summary open_exposures {s.json().get('open_exposures')} != {len(m.open_exposures())}")
    return plans_checked, round(slowest, 3)


def phase_load(out_path):
    t_start = time.time()
    teams, deps, pkgs, versions, advs, running = world(20261219)
    reset = {"teams": teams, "deployments": deps, "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS}
    r = call("POST", "/_test/reset", body=reset, limit=BIG_LIMIT)
    if r.status_code != 204:
        fail(f"reset at full volume: {r.status_code} {r.text[:200]}")
        return {}
    m = Model(deps)
    rels = [(p, v) for p in pkgs for v in versions[p]]
    assert len(rels) == 3000

    def rel(pv):
        r = call("POST", "/releases", FEED, {**entry(pv[0], pv[1]), "day": 0})
        if r.status_code != 201:
            fail(f"release {pv}: {r.status_code} {r.text[:200]}")
    parallel(8, rels, rel)
    for p, v in rels:
        m.release(split_key(p)[1], v, split_key(p)[0])

    def adv(a):
        r = call("POST", "/advisories", FEED, {**a, "day": 0})
        if r.status_code != 201:
            fail(f"advisory {a['advisory_id']}: {r.status_code} {r.text[:200]}")
    parallel(8, advs, adv)
    for a in advs:
        m.advisory(a["advisory_id"], a["package"], a["ranges"], a["severity"], a["ecosystem"])

    def scan(dep):
        pk = [entry(p, v) for p, v in sorted(running[dep].items())]
        r = call("POST", f"/deployments/{dep}/scans", SCAN, {"day": 0, "packages": pk})
        if r.status_code != 200:
            fail(f"scan {dep}: {r.status_code} {r.text[:200]}")
    parallel(8, sorted(running), scan)
    for dep, pk in running.items():
        m.scan(dep, [entry(p, v) for p, v in pk.items()])
    loaded = time.time() - t_start

    # exposures equal the model
    got = all_exposures()
    want = sorted(m.open_exposures(), key=lambda t: (t[0].encode(), t[1].encode()))
    if [(e["deployment_id"], e["advisory_id"]) for e in got] != want:
        fail(f"full-volume exposures differ: {len(got)} listed, {len(want)} expected")
    n_open = len(want)

    # days 0-119 before the kill (days 120-179 are played right after it, in phase "after")
    plans_checked, plan_slowest = play_days(m, random.Random(77), range(0, 120))
    if plan_slowest > PLAN_MARGIN:
        fail(f"POST /plans at full volume took {plan_slowest:.3f}s; the margin under the 1 s limit requires "
             f"<= {PLAN_MARGIN}s")

    # 50 requests in flight, mixed reads and writes
    team_tok = {t["team_id"]: t["token"] for t in teams}
    dep_ids = [d["deployment_id"] for d in deps]

    def burst(i):
        k = i % 5
        d = dep_ids[(i * 37) % 300]
        if k == 0:
            r = call("GET", "/exposures", OPS, params={"limit": 500})
        elif k == 1:
            r = call("GET", f"/deployments/{d}", team_tok[deps[(i * 37) % 300]["team_id"]])
        elif k == 2:
            r = call("GET", "/summary", OPS)
        elif k == 3:
            r = call("GET", "/exposures", team_tok[deps[(i * 37) % 300]["team_id"]],
                     params={"deployment_id": d})
        else:
            r = call("GET", f"/advisories/ADV-{i % 600:04d}", OPS)
        if r.status_code != 200:
            fail(f"burst {i}: {r.status_code} {r.text[:120]}")
    t0 = time.time()
    for _ in range(6):
        parallel(50, range(50 * 4), burst)
    burst_s = time.time() - t0

    # concurrent writes at full volume: 50 scans in flight
    def wscan(i):
        dep = dep_ids[i % 300]
        pk = m.deps[dep]["runs"]
        r = call("POST", f"/deployments/{dep}/scans", SCAN,
                 {"day": 119, "packages": [entry(p, v) for p, v in sorted(pk.items())]})
        if r.status_code != 200:
            fail(f"concurrent scan {dep}: {r.status_code} {r.text[:120]}")
    parallel(50, range(300), wscan)

    # export and import at full volume within 10 s
    exp = call("GET", "/_test/export", limit=LIMIT)   # §2: only reset and import get 10 s
    if exp.status_code != 200:
        fail(f"export: {exp.status_code}")
    else:
        before = all_exposures()
        imp = call("POST", "/_test/import", body=exp.content, limit=BIG_LIMIT)
        if imp.status_code != 204:
            fail(f"import at full volume: {imp.status_code} {imp.text[:200]}")
        if all_exposures() != before:
            fail("exposures differ after import at full volume")
    summary = call("GET", "/summary", OPS).json()
    # stage 3, reading the past at full volume: every page within 1 s; the end of day 119 is the live state
    past = {}
    for day in (0, 30, 60, 90, 119):
        rows = all_exposures(as_of=day)
        s_past = call("GET", "/summary", OPS, params={"as_of": day})
        if s_past.status_code != 200:
            fail(f"summary as_of {day}: {s_past.status_code} {s_past.text[:200]}")
            continue
        d_past = call("GET", f"/deployments/{dep_ids[day % 300]}", OPS, params={"as_of": day})
        if d_past.status_code != 200:
            fail(f"deployment as_of {day}: {d_past.status_code} {d_past.text[:200]}")
        if s_past.json().get("open_exposures") != len(rows) or s_past.json().get("day") != day:
            fail(f"summary as_of {day} {s_past.json()} does not match {len(rows)} exposures listed")
        past[str(day)] = {"n": len(rows), "head": rows[:20], "summary": s_past.json()}
    if past.get("119", {}).get("summary") != summary:
        fail(f"summary as_of 119 {past.get('119', {}).get('summary')} differs from the live summary {summary}")
    state = {"summary": summary, "exposures_head": all_exposures()[:50], "open": n_open, "past": past,
             "load_seconds": round(loaded, 1), "burst_seconds": round(burst_s, 1), "plans_checked": plans_checked,
             "plan_slowest_before_kill": plan_slowest}
    return state


def phase_after(state_path):
    st = json.load(open(state_path))
    s = call("GET", "/summary", OPS)
    if s.status_code != 200 or s.json() != st["summary"]:
        fail(f"summary after kill at full volume differs: {s.status_code} {s.text[:200]} vs {st['summary']}")
    head = all_exposures()[:50]
    if head != st["exposures_head"]:
        fail("exposures after kill at full volume differ")
    for day, want in (st.get("past") or {}).items():
        rows = all_exposures(as_of=int(day))
        sp = call("GET", "/summary", OPS, params={"as_of": int(day)})
        if len(rows) != want["n"] or rows[:20] != want["head"] or sp.status_code != 200 or sp.json() != want["summary"]:
            fail(f"reading the past as of day {day} differs after a kill at full volume")
    r = call("POST", "/plans", OPS, {"day": 119, "slots": 5})
    if not (r.status_code == 409 and r.json()["error"]["code"] == "already_planned"):
        fail(f"plan of day 119 lost after kill: {r.status_code} {r.text[:200]}")
    # days 120-179 right after the kill: rebuild the model from the world and the records, then plan on
    teams, deps, pkgs, versions, advs, _ = world(20261219)
    m = Model(deps)
    for p in pkgs:
        for v in versions[p]:
            m.release(split_key(p)[1], v, split_key(p)[0])
    for a in advs:
        m.advisory(a["advisory_id"], a["package"], a["ranges"], a["severity"], a["ecosystem"])
    for d in deps:
        g = call("GET", f"/deployments/{d['deployment_id']}", OPS)
        if g.status_code != 200:
            fail(f"deployment {d['deployment_id']} after kill: {g.status_code}")
            return {}
        m.scan(d["deployment_id"], g.json()["deployment"]["packages"])
    checked, slowest = play_days(m, random.Random(78), range(120, 180))
    if slowest > PLAN_MARGIN:
        fail(f"POST /plans right after a restart at full volume took {slowest:.3f}s; the margin under the 1 s "
             f"limit requires <= {PLAN_MARGIN}s")
    return {"plans_checked_after_kill": checked, "plan_slowest_after_kill": slowest}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["load", "after"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--state")
    a = ap.parse_args()
    t0 = time.time()
    extra = {}
    try:
        extra = phase_load(a.out) if a.phase == "load" else phase_after(a.state)
    except Exception as e:
        FAILS.append(f"{a.phase} crashed: {type(e).__name__}: {e}")
    res = {"phase": a.phase, "ok": not FAILS, "failures": FAILS, **STATS, "seconds": round(time.time() - t0, 1),
           **(extra or {})}
    if a.phase == "after":
        res_path = a.out
    else:
        res_path = a.out
    with open(res_path, "w") as fh:
        json.dump(res, fh)
    for f in FAILS:
        print("FAIL", f)
    print(json.dumps({k: v for k, v in res.items() if k not in ("failures", "summary", "exposures_head")}))
    sys.exit(0 if not FAILS else 1)


if __name__ == "__main__":
    main()
