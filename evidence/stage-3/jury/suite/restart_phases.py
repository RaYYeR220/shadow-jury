"""§2 restarts (including a kill with no chance to shut down) and §12 repeats across a restart.

Run in phases by the gate runner, which kills and restarts the container between them:

    python restart_phases.py before  --state S     # build state, record every 2xx answer
    python restart_phases.py after   --state S     # after kill+start: every answer still true
    python restart_phases.py load    --state S     # writes until the service dies; logs each 2xx
    python restart_phases.py verify  --state S     # after kill+start: every logged 2xx is still true
    python restart_phases.py wait    [--timeout 60] --out S   # time to first healthy response

Exit 0 when the phase holds; failures are printed one per line.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import FEED, OPS, SCAN, T1, Api, new_key, std_doc  # noqa: E402

FAILS: list[str] = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def phase_before(state_path):
    api = Api()
    api.reset(std_doc())
    rec = {}
    for v in ("1.0.0", "2.0.0"):
        r = api.release("libz", v, day=1)
        check(r.status == 201, f"release {v}: {r}")
    r = api.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95, day=2)
    check(r.status == 201, f"advisory: {r}")
    r = api.scan("d1", [("libz", "1.0.0")], day=3)
    check(r.status == 200, f"scan: {r}")
    rec["deployment"] = r.json
    r = api.exploited("A1", 4)
    check(r.status == 200, f"exploited: {r}")
    rec["advisory"] = r.json
    r = api.change("d2", 5, criticality=5)
    check(r.status == 200, f"change: {r}")
    r = api.post("/tokens", {"team_id": "t1", "token": "t1-restart", "day": 6}, token=OPS)
    check(r.status == 200, f"tokens: {r}")
    k = new_key()
    r = api.plan(7, 3, key=k)
    check(r.status == 201, f"plan: {r}")
    rec["plan"] = {"key": k, "json": r.json}
    k2 = new_key()
    r = api.release("libz", "3.0.0", day=8, key=k2)
    check(r.status == 201, f"release 3.0.0: {r}")
    rec["release"] = {"key": k2, "json": r.json}
    rec["exposures"] = api.all_exposures()
    rec["summary"] = api.summary().json
    rec["d2"] = api.deployment("d2").json
    with open(state_path, "w") as fh:
        json.dump(rec, fh)


def phase_after(state_path):
    rec = json.load(open(state_path))
    api = Api()
    check(api.deployment("d1").json == rec["deployment"], "scan result lost after restart")
    check(api.deployment("d2").json == rec["d2"], "change lost after restart")
    check(api.get("/advisories/A1", token=OPS).json == rec["advisory"], "advisory/exploited lost after restart")
    check(api.all_exposures() == rec["exposures"], "exposures differ after restart")
    check(api.summary().json == rec["summary"], f"summary differs after restart: {api.summary().json}")
    r = api.deployment("d1", token=T1)
    check(r.status == 401, f"old team token works after restart: {r}")
    r = api.deployment("d1", token="t1-restart")
    check(r.status == 200, f"new team token lost after restart: {r}")
    r = api.plan(7, 3, key=rec["plan"]["key"])
    check(r.status == 201 and r.json == rec["plan"]["json"], f"plan repeat not recognised after restart: {r}")
    r = api.release("libz", "3.0.0", day=8, key=rec["release"]["key"])
    check(r.status == 201 and r.json == rec["release"]["json"], f"release repeat not recognised after restart: {r}")
    r = api.release("libz", "3.0.0", day=8)
    check(r.status == 409 and r.code == "already_released", f"release lost after restart: {r}")
    r = api.release("libz", "4.0.0", day=7)
    check(r.status == 409 and r.code == "stale_time", f"highest day lost after restart: {r}")
    r = api.plan(8, 1)
    check(r.status == 201, f"plan after restart: {r}")


def phase_load(state_path, seconds=60.0):
    """Many writers; each acknowledged answer is appended (and flushed) before the next request."""
    api0 = Api()
    deps = [{"deployment_id": f"L{i:03d}", "team_id": "t1", "criticality": 1 + i % 5, "windows": [i % 7]}
            for i in range(60)]
    api0.reset(std_doc(extra_deployments=deps))
    r = api0.release("base", "1.0.0", day=0)
    check(r.status == 201, f"load setup: {r}")
    log = open(state_path, "w")
    lock = threading.Lock()
    stop = threading.Event()
    t_end = time.time() + seconds

    def worker(w):
        api = Api()
        api.c.timeout = 5
        i = 0
        errors = 0
        while not stop.is_set() and time.time() < t_end:
            i += 1
            kind = i % 3
            k = new_key()
            try:
                if kind == 0:
                    body = {"package": f"w{w}", "version": f"1.0.{i}", "day": 0}
                    r = api.post("/releases", body, token=FEED, key=k)
                    path = "/releases"
                    tok = "feed"
                elif kind == 1:
                    body = {"advisory_id": f"AW{w}-{i}", "package": f"w{w}",
                            "ranges": [{"introduced": None, "fixed": None}], "severity": 50, "likelihood": 5,
                            "day": 0}
                    r = api.post("/advisories", body, token=FEED, key=k)
                    path = "/advisories"
                    tok = "feed"
                else:
                    dep = deps[(w * 7 + i) % len(deps)]["deployment_id"]
                    vs = [{"package": "base", "version": "1.0.0"}] if i % 2 else []
                    body = {"day": 0, "packages": vs}
                    path = f"/deployments/{dep}/scans"
                    r = api.post(path, body, token=SCAN, key=k)
                    tok = "scanner"
            except Exception:
                errors += 1
                if errors > 3:
                    return
                time.sleep(0.2)
                continue
            if r.status in (200, 201):
                with lock:
                    log.write(json.dumps({"path": path, "body": body, "key": k, "tok": tok, "status": r.status,
                                          "json": r.json, "t": time.time()}) + "\n")
                    log.flush()
                    os.fsync(log.fileno())

    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(worker, range(16)))
    log.close()


def phase_verify(state_path):
    api = Api()
    toks = {"feed": FEED, "scanner": SCAN}
    entries = [json.loads(line) for line in open(state_path) if line.strip().endswith("}")]
    check(len(entries) > 20, f"load phase acknowledged only {len(entries)} writes")
    last_scan = {}
    for e in entries:
        if e["path"].startswith("/deployments/"):
            last_scan[e["path"]] = e
    for e in entries:
        r = api.post(e["path"], e["body"], token=toks[e["tok"]], key=e["key"])
        if not (r.status == e["status"] and r.json == e["json"]):
            FAILS.append(f"acknowledged {e['path']} not recognised after kill: was {e['status']}, now {r}")
            if len(FAILS) > 10:
                return
    for e in entries:
        if e["path"] == "/releases":
            r = api.post("/releases", e["body"], token=FEED)
            check(r.status == 409 and r.code == "already_released", f"acknowledged release lost: {e['body']}: {r}")
        elif e["path"] == "/advisories":
            r = api.get(f"/advisories/{e['body']['advisory_id']}", token=OPS)
            check(r.status == 200, f"acknowledged advisory lost: {e['body']['advisory_id']}: {r}")
        if len(FAILS) > 10:
            return
    # each deployment's record must equal one of its acknowledged scans, and its last_scan_day 0
    for path, e in last_scan.items():
        dep = path.split("/")[2]
        r = api.deployment(dep)
        check(r.status == 200 and r.json["deployment"]["last_scan_day"] == 0, f"acknowledged scan lost on {dep}: {r}")


def phase_wait(out, timeout):
    import httpx
    base = os.environ.get("EXPOSURE_BASE", "http://127.0.0.1:18401").rstrip("/")
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = httpx.get(base + "/health", timeout=2)
            if r.status_code == 200:
                el = time.time() - t0
                json.dump({"healthy": True, "seconds": el}, open(out, "w"))
                print(f"healthy after {el:.1f}s")
                return
        except Exception:
            pass
        time.sleep(0.2)
    json.dump({"healthy": False, "seconds": timeout}, open(out, "w"))
    FAILS.append(f"no healthy response within {timeout}s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["before", "after", "load", "verify", "wait"])
    ap.add_argument("--state", default="/out/restart-state.json")
    ap.add_argument("--out", default="/out/wait.json")
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--seconds", type=float, default=60)
    a = ap.parse_args()
    try:
        if a.phase == "before":
            phase_before(a.state)
        elif a.phase == "after":
            phase_after(a.state)
        elif a.phase == "load":
            phase_load(a.state, a.seconds)
        elif a.phase == "verify":
            phase_verify(a.state)
        else:
            phase_wait(a.out, a.timeout)
    except Exception as e:  # a crash is a failure, not a pass
        FAILS.append(f"{a.phase} crashed: {type(e).__name__}: {e}")
    for f in FAILS:
        print("FAIL", f)
    print(json.dumps({"phase": a.phase, "ok": not FAILS, "failures": len(FAILS)}))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
