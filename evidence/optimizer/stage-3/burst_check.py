"""Stage 3 burst check (WI-9: no lost increments). Standard library only.

Builds the stage-3 image, runs it with --cpus 2 --memory 3g, and fires bursts of N
POST /counter/increment requests released together: each client on its own thread and
its own fresh connection, connected first, held on one barrier, then sent at once.

A "sequence" is: reset to seed s (or, for the start-up sequence, no reset at all on a
freshly started container), then k back-to-back bursts of N without reset. Burst j must
return exactly {s+N(j-1)+1 .. s+Nj}, every response 200 application/json, and the
GET /counter after it must read s+Nj (R3.3, R3.4, R3.5, R3.8). Per request < 5 s (R3.9).

Legs (ruling for stage 3: host fresh-connection traffic <= 1,000 per run):
  in-network : sibling container on the Docker network. Start-up burst (1..20), then
               --rounds rounds of [3 bursts from 0, 3 bursts from a nonzero seed]
               (seeds 7, 1_000_000 and drawn ones), 50-client and 100-client bursts.
  host       : through the published port (Docker Desktop forwarding). Start-up burst,
               --host-rounds rounds of the same shape, one 50-client sequence.
Failures are classified:
  harness : the client could not get a local socket (WinError 10048 / 10055) before
            sending anything -- a host limit, not the product. Such connects are
            retried and counted as harness_retries; a connect that never succeeds is a
            harness error.
  product : anything after the request was sent: transport error, non-200, wrong
            Content-Type, a value missing or duplicated, a wrong final read, > 5 s.
At the end the run waits (max 3 min) until the host's TIME_WAIT count is < 2,000 and
reports it, so the next heavy job starts with free ports.

    python evidence/optimizer/stage-3/burst_check.py [--context stage-3] [--rounds 30]
        [--host-rounds 5] [--seed 11] [--out report.json] [--rmi]
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
TAG = uuid.uuid4().hex[:8]

# Runs on the host and inside a sibling container:  python -c BURST <host> <port> <plan-json>
# plan: list of {"seed": int|null, "n": int, "bursts": int}; seed null = no reset.
BURST = r'''
import http.client, json, sys, threading, time
host, port, plan = sys.argv[1], int(sys.argv[2]), json.loads(sys.argv[3])
LIMIT = 5.0
stats = {"harness_retries": 0, "fresh_connections": 0}
slock = threading.Lock()

class HarnessError(Exception):
    pass

def conn_open(timeout=15):
    for _ in range(300):
        c = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            c.connect()
            with slock: stats["fresh_connections"] += 1
            return c
        except OSError as e:
            c.close()
            if getattr(e, "winerror", None) not in (10048, 10055):
                raise
            with slock: stats["harness_retries"] += 1
            time.sleep(0.05)
    raise HarnessError("no local socket after 300 tries (WinError 10048/10055)")

def call(method, path, body=None):
    c = conn_open()
    try:
        c.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
        r = c.getresponse(); return r.status, r.read()
    finally:
        c.close()

def burst(n):
    res = [None] * n
    conns = [None] * n
    bar = threading.Barrier(n)
    def worker(i):
        try:
            conns[i] = conn_open()
        except HarnessError as e:
            res[i] = {"kind": "harness", "error": str(e)}
        except Exception as e:
            res[i] = {"kind": "product", "error": "connect " + repr(e)}
        try:
            bar.wait(60)
        except threading.BrokenBarrierError:
            pass
        if conns[i] is None:
            return
        t0 = time.perf_counter()
        try:
            conns[i].request("POST", "/counter/increment")
            r = conns[i].getresponse()
            body = r.read()
            res[i] = {"kind": "ok", "status": r.status, "body": body.decode("utf-8", "replace"),
                      "ct": r.getheader("Content-Type") or "", "s": time.perf_counter() - t0}
        except Exception as e:
            res[i] = {"kind": "product", "error": repr(e), "s": time.perf_counter() - t0}
        finally:
            conns[i].close()
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in ts: t.start()
    for t in ts: t.join(120)
    return res

rows, lat = [], []
for seq in plan:
    seed, n, k = seq["seed"], seq["n"], seq["bursts"]
    if seed is None:
        base = 0                      # fresh container, no reset: counter must start at 0
    else:
        st, _ = call("POST", "/_test/reset", json.dumps({"value": seed}).encode())
        if st != 204:
            rows.append({"seed": seed, "n": n, "burst": 0, "ok": False, "product": ["reset " + str(st)], "harness": []})
            continue
        base = seed
    for j in range(1, k + 1):
        res = burst(n)
        lo, hi = base + n * (j - 1) + 1, base + n * j
        values, product, harness = [], [], []
        for r in res:
            if r is None:
                product.append("no result"); continue
            if r["kind"] == "harness":
                harness.append(r["error"]); continue
            if "s" in r:
                lat.append(r["s"])
                if r["s"] >= LIMIT: product.append("slow %.2fs" % r["s"])
            if r["kind"] == "product":
                product.append(r["error"][:150]); continue
            if r["status"] != 200:
                product.append("status %s %s" % (r["status"], r["body"][:80])); continue
            if not r["ct"].startswith("application/json"):
                product.append("content-type " + r["ct"])
            try:
                values.append(json.loads(r["body"])["value"])
            except Exception:
                product.append("body " + r["body"][:80])
        st, body = call("GET", "/counter")
        final = json.loads(body)["value"] if st == 200 else None
        expected = list(range(lo, hi + 1))
        if not harness:
            if sorted(values) != expected:
                missing = sorted(set(expected) - set(values))
                product.append("permutation: missing %s duplicates %d extra %s" % (
                    missing[:5], len(values) - len(set(values)), sorted(set(values) - set(expected))[:5]))
            if final != hi:
                product.append("final read %s != %s" % (final, hi))
        rows.append({"seed": seed, "n": n, "burst": j, "lo": lo, "hi": hi, "final": final,
                     "ok": not product and not harness, "product": product[:5], "harness": harness[:3]})
lat.sort()
print(json.dumps({"rows": rows, "stats": stats, "requests": len(lat),
                  "p50_ms": round(lat[len(lat) // 2] * 1000, 1) if lat else None,
                  "p99_ms": round(lat[int(0.99 * (len(lat) - 1))] * 1000, 1) if lat else None,
                  "max_ms": round(lat[-1] * 1000, 1) if lat else None}))
'''


def sh(*args: str, check: bool = True, timeout: float = 600):
    p = subprocess.run(list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:6])} -> {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def time_wait_count() -> int:
    p = sh("netstat", "-an", check=False, timeout=60)
    return sum(1 for line in p.stdout.splitlines() if "TIME_WAIT" in line)


def make_plan(rounds: int, rng: random.Random, margins: list[int]) -> list[dict]:
    plan = [{"seed": None, "n": 20, "bursts": 1}]          # burst right after start: 1..20
    fixed = [7, 1_000_000]
    for r in range(rounds):
        nonzero = fixed[r] if r < len(fixed) else rng.randint(1, 999_000)
        plan.append({"seed": 0, "n": 20, "bursts": 3})
        plan.append({"seed": nonzero, "n": 20, "bursts": 3})
    for m in margins:
        plan.append({"seed": rng.randint(1, 999_000), "n": m, "bursts": 2})
    return plan


def fresh_connections(plan: list[dict]) -> int:
    # bursts + one GET per burst + one reset per sequence
    return sum(s["n"] * s["bursts"] + s["bursts"] + (s["seed"] is not None) for s in plan)


def summarize(where: str, out: dict, plan: list[dict]) -> dict:
    rows = out["rows"]
    prod = [r for r in rows if r["product"]]
    harn = [r for r in rows if r["harness"]]
    by_n: dict = {}
    for r in rows:
        d = by_n.setdefault(str(r["n"]), {"bursts": 0, "failed": 0})
        d["bursts"] += 1
        d["failed"] += not r["ok"]
    startup = rows[0] if rows else {}
    return {"where": where, "ok": bool(rows) and not prod and not harn,
            "sequences": len(plan), "bursts": len(rows), "requests": out["requests"],
            "product_failures": len(prod), "harness_failures": len(harn),
            "harness_retries": out["stats"]["harness_retries"],
            "fresh_connections": out["stats"]["fresh_connections"],
            "permutations_exact": sum(1 for r in rows if r["ok"]),
            "startup_burst": {k: startup.get(k) for k in ("lo", "hi", "final", "ok")},
            "by_size": by_n, "p50_ms": out["p50_ms"], "p99_ms": out["p99_ms"],
            "max_ms": out["max_ms"], "first_product_failures": prod[:5],
            "first_harness_failures": harn[:3]}


def wait_health_cmd(url: str) -> str:
    return ("import time,urllib.request\nfor _ in range(600):\n try:\n"
            f"  urllib.request.urlopen('{url}',timeout=1);break\n"
            " except Exception: time.sleep(0.1)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default=str(REPO / "stage-3"))
    ap.add_argument("--image", default="optimizer-stage3:burst")
    ap.add_argument("--port", type=int, default=18240)
    ap.add_argument("--rounds", type=int, default=30, help="in-network rounds")
    ap.add_argument("--host-rounds", type=int, default=5, help="host rounds (<= 1,000 connections)")
    ap.add_argument("--margins", default="50,100", help="in-network margin burst sizes")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--rmi", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    net_plan = make_plan(a.rounds, rng, [int(x) for x in a.margins.split(",") if x])
    host_plan = make_plan(a.host_rounds, rng, [50])
    host_budget = fresh_connections(host_plan)
    if host_budget > 1000:
        print(f"host plan needs {host_budget} fresh connections > 1,000 cap", file=sys.stderr)
        return 2

    results: list[dict] = []
    name, net, srv = f"optimizer-s3-burst-{TAG}", f"optimizer-s3-net-{TAG}", f"optimizer-s3-bsrv-{TAG}"
    tw_before = time_wait_count()
    try:
        if not a.no_build:
            sh("docker", "build", "-t", a.image, a.context, timeout=900)
        # in-network leg first: it is the high-volume one and costs the host no ports
        sh("docker", "network", "create", net)
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2",
           "--memory", "3g", a.image)
        sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image, "-c",
           wait_health_cmd(f"http://{srv}:8080/health"), timeout=120)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image,
               "-c", BURST, srv, "8080", json.dumps(net_plan), timeout=900)
        results.append(summarize("in-network", json.loads(p.stdout.strip().splitlines()[-1]), net_plan))

        sh("docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
           "-p", f"127.0.0.1:{a.port}:8080", a.image)
        sh(sys.executable, "-c", wait_health_cmd(f"http://127.0.0.1:{a.port}/health"), timeout=120)
        p = sh(sys.executable, "-c", BURST, "127.0.0.1", str(a.port), json.dumps(host_plan), timeout=900)
        results.append(summarize("host", json.loads(p.stdout.strip().splitlines()[-1]), host_plan))
    except Exception as e:  # noqa: BLE001
        results.append({"where": "harness", "ok": False, "error": str(e)[-1500:]})
    finally:
        sh("docker", "rm", "-f", name, srv, check=False)
        sh("docker", "network", "rm", net, check=False)
        if a.rmi:
            sh("docker", "rmi", "-f", a.image, check=False)
    tw_end = time_wait_count()
    t0 = time.time()
    tw = tw_end
    while tw >= 2000 and time.time() - t0 < 180:
        time.sleep(10)
        tw = time_wait_count()
    ok = bool(results) and all(r["ok"] for r in results)
    for r in results:
        print(json.dumps(r))
    report = {"ok": ok, "seed": a.seed, "rounds": a.rounds, "host_rounds": a.host_rounds,
              "host_fresh_connection_budget": host_budget,
              "time_wait": {"before": tw_before, "at_end": tw_end, "released_at": tw,
                            "waited_s": round(time.time() - t0, 1)},
              "results": results}
    print(json.dumps(report["time_wait"]))
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"RESULT {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
