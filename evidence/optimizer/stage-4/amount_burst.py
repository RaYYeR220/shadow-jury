"""Stage 4 amount-burst check: nothing lost when 20 clients increment by different amounts.

Standard library only. Builds the stage-4 image, runs it with --cpus 2 --memory 3g and
fires bursts of POST /counter/increment with bodies {"by": a_i}, every client on its own
fresh connection, held on a barrier, released together.

A burst from value s with amounts A passes when (spec stage 4):
  - every response is 200 application/json, no transport error, each < 5 s
  - all returned values are distinct ("no two of them may be told the same value")
  - the responses form one chain: sorted by value, the first equals s + its by, and
    every next one equals the previous value + its own by. So each client got the
    value immediately after its own increment, and nothing was added twice or lost.
  - the next GET /counter equals s + sum(A)   (1..20 -> +210)
Burst kinds: by 1..20 shuffled (seeds 0, 7, 1,000,000); 20 and 50 random amounts in
1..1000; 25 clients of which 5 send the spec's invalid amounts (0, -1, "5", 1.5, true);
25 clients of which 5 send invalid bodies drawn from ruling R-9 (2.0, null, false,
arrays, objects, invalid JSON, non-object JSON); and a mix where some clients send no
body, {} or {"by": 1} (each must add exactly 1). Invalid ones must get 400 and change
nothing; the valid ones must still form a correct chain. Each burst kind repeats 3
times back to back without reset; a start-up burst (no reset, by 1..20) must reach 210.

Legs: a sibling container on the Docker network (all --rounds) and the host through
the published port (one sequence of each shape, <= 1,000 fresh connections per run). Failures split
into harness (no local socket: WinError 10048/10055 before sending) and product.
At the end the run waits (max 3 min) until host TIME_WAIT < 2,000.

    python evidence/optimizer/stage-4/amount_burst.py [--context stage-4] [--rounds 20]
        [--seed 21] [--out report.json] [--rmi]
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

NO_BODY = "__none__"   # marker: send no body at all

# python -c BURST <host> <port> <plan-json>
# plan: [{"seed": int|null, "bodies": [[<json body or NO_BODY>, <expected add or null>], ...],
#         "bursts": k}]; expected add null = must be rejected with 400.
BURST = r'''
import http.client, json, sys, threading, time
host, port, plan = sys.argv[1], int(sys.argv[2]), json.loads(sys.argv[3])
NO_BODY = "__none__"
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
    raise HarnessError("no local socket (WinError 10048/10055)")

def call(method, path, body=None):
    c = conn_open()
    try:
        c.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
        r = c.getresponse(); return r.status, r.read()
    finally:
        c.close()

def burst(bodies):
    n = len(bodies)
    res, conns = [None] * n, [None] * n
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
        body = bodies[i][0]
        if body == NO_BODY:
            payload = None
        elif isinstance(body, dict) and "__raw__" in body:
            payload = body["__raw__"].encode()
        else:
            payload = json.dumps(body).encode()
        t0 = time.perf_counter()
        try:
            conns[i].request("POST", "/counter/increment", body=payload,
                             headers={"Content-Type": "application/json"} if payload is not None else {})
            r = conns[i].getresponse()
            data = r.read()
            res[i] = {"kind": "ok", "status": r.status, "body": data.decode("utf-8", "replace"),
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
    seed, bodies, k = seq["seed"], seq["bodies"], seq["bursts"]
    if seed is None:
        cur = 0
    else:
        st, _ = call("POST", "/_test/reset", json.dumps({"value": seed}).encode())
        if st != 204:
            rows.append({"seed": seed, "ok": False, "product": ["reset %s" % st], "harness": []}); continue
        cur = seed
    for j in range(1, k + 1):
        res = burst(bodies)
        product, harness, chain = [], [], []
        for (body, add), r in zip(bodies, res):
            if r is None:
                product.append("no result"); continue
            if r["kind"] == "harness":
                harness.append(r["error"]); continue
            if "s" in r:
                lat.append(r["s"])
                if r["s"] >= LIMIT: product.append("slow %.2fs" % r["s"])
            if r["kind"] == "product":
                product.append(r["error"][:150]); continue
            if add is None:
                if r["status"] != 400:
                    product.append("invalid %s -> %s %s" % (json.dumps(body), r["status"], r["body"][:60]))
                continue
            if r["status"] != 200:
                product.append("valid %s -> %s %s" % (json.dumps(body), r["status"], r["body"][:60])); continue
            if not r["ct"].startswith("application/json"):
                product.append("content-type " + r["ct"])
            try:
                chain.append((json.loads(r["body"])["value"], add))
            except Exception:
                product.append("body " + r["body"][:80])
        total = sum(a for _, a in bodies if a is not None)
        st, b = call("GET", "/counter")
        final = json.loads(b)["value"] if st == 200 else None
        if not harness:
            vals = [v for v, _ in chain]
            if len(set(vals)) != len(vals):
                product.append("duplicate values told: %d" % (len(vals) - len(set(vals))))
            prev = cur
            for v, a in sorted(chain):
                if v - a != prev:
                    product.append("chain break: value %d by %d after %d" % (v, a, prev)); break
                prev = v
            if final != cur + total:
                product.append("final %s != %s" % (final, cur + total))
        rows.append({"seed": seed, "burst": j, "n": len(bodies), "start": cur, "sum": total,
                     "final": final, "ok": not product and not harness,
                     "product": product[:5], "harness": harness[:3]})
        cur = final if final is not None else cur + total
lat.sort()
print(json.dumps({"rows": rows, "stats": stats, "requests": len(lat),
                  "p50_ms": round(lat[len(lat) // 2] * 1000, 1) if lat else None,
                  "p99_ms": round(lat[int(0.99 * (len(lat) - 1))] * 1000, 1) if lat else None,
                  "max_ms": round(lat[-1] * 1000, 1) if lat else None}))
'''

# Ruling R-9: a valid by is a JSON int >= 1 and not a bool; everything else is 400.
INVALID = [{"by": 0}, {"by": -1}, {"by": "5"}, {"by": 1.5}, {"by": True},
           {"by": 2.0}, {"by": None}, {"by": [1]}, {"by": {"n": 1}}, {"by": False},
           {"__raw__": "{\"by\": "}, {"__raw__": "[1]"}, {"__raw__": "5"}, {"__raw__": "null"}]
SPEC_INVALID = INVALID[:5]   # the spec's own examples: 0, -1, "5", 1.5, true


def bodies_1_to_20(rng):
    b = [[{"by": a}, a] for a in range(1, 21)]
    rng.shuffle(b)
    return b


def bodies_random(rng, n=20):
    return [[{"by": a}, a] for a in (rng.randint(1, 1000) for _ in range(n))]


def bodies_random_50(rng):
    return bodies_random(rng, 50)


def bodies_mixed_default(rng):
    b = [[NO_BODY, 1], [NO_BODY, 1], [{}, 1], [{}, 1], [{"by": 1}, 1], [{"by": 1}, 1]]
    b += [[{"by": a}, a] for a in range(2, 16)]
    rng.shuffle(b)
    return b


def bodies_spec_invalid(rng):
    """25 clients: the spec's 5 invalid amounts + 20 valid ones."""
    b = [[x, None] for x in SPEC_INVALID] + [[{"by": a}, a] for a in rng.sample(range(1, 1000), 20)]
    rng.shuffle(b)
    return b


def bodies_ruling_invalid(rng):
    """25 clients: 5 drawn from the wider R-9 invalid set + 20 valid ones."""
    b = [[x, None] for x in rng.sample(INVALID, 5)] + [[{"by": a}, a] for a in rng.sample(range(1, 1000), 20)]
    rng.shuffle(b)
    return b


KINDS = [bodies_1_to_20, bodies_random, bodies_spec_invalid, bodies_random_50,
         bodies_mixed_default, bodies_ruling_invalid]


def make_plan(rounds: int, rng: random.Random) -> list[dict]:
    plan = [{"seed": None, "bodies": [[{"by": a}, a] for a in range(1, 21)], "bursts": 1}]
    for r in range(rounds):
        kind = KINDS[r % len(KINDS)]
        for seed in (0, 7, 1_000_000) if kind is bodies_1_to_20 else (0, rng.randint(1, 999_000)):
            plan.append({"seed": seed, "bodies": kind(rng), "bursts": 3})
    return plan


def host_plan_for(rng: random.Random) -> list[dict]:
    """Small host leg (<= 1,000 fresh connections): one of each shape, seeds 0/7/1e6."""
    plan = [{"seed": None, "bodies": [[{"by": a}, a] for a in range(1, 21)], "bursts": 1}]
    for seed in (0, 7, 1_000_000):
        plan.append({"seed": seed, "bodies": bodies_1_to_20(rng), "bursts": 3})
    plan.append({"seed": 7, "bodies": bodies_random_50(rng), "bursts": 2})
    plan.append({"seed": 0, "bodies": bodies_spec_invalid(rng), "bursts": 3})
    plan.append({"seed": 1_000_000, "bodies": bodies_ruling_invalid(rng), "bursts": 3})
    plan.append({"seed": 7, "bodies": bodies_mixed_default(rng), "bursts": 3})
    return plan


def fresh_connections(plan):
    return sum(len(s["bodies"]) * s["bursts"] + s["bursts"] + (s["seed"] is not None) for s in plan)


def sh(*args: str, check: bool = True, timeout: float = 600):
    p = subprocess.run(list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:6])} -> {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def time_wait_count() -> int:
    return sum(1 for line in sh("netstat", "-an", check=False, timeout=60).stdout.splitlines()
               if "TIME_WAIT" in line)


def wait_health_cmd(url: str) -> str:
    return ("import time,urllib.request\nfor _ in range(600):\n try:\n"
            f"  urllib.request.urlopen('{url}',timeout=1);break\n"
            " except Exception: time.sleep(0.1)")


def summarize(where: str, out: dict) -> dict:
    rows = out["rows"]
    prod = [r for r in rows if r["product"]]
    harn = [r for r in rows if r["harness"]]
    return {"where": where, "ok": bool(rows) and not prod and not harn, "bursts": len(rows),
            "requests": out["requests"], "exact_chains": sum(1 for r in rows if r["ok"]),
            "product_failures": len(prod), "harness_failures": len(harn),
            "harness_retries": out["stats"]["harness_retries"],
            "fresh_connections": out["stats"]["fresh_connections"],
            "startup_burst": {k: rows[0].get(k) for k in ("start", "sum", "final", "ok")} if rows else None,
            "p50_ms": out["p50_ms"], "p99_ms": out["p99_ms"], "max_ms": out["max_ms"],
            "first_product_failures": prod[:5], "first_harness_failures": harn[:3]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default=str(REPO / "stage-4"))
    ap.add_argument("--image", default="optimizer-stage4:amount")
    ap.add_argument("--port", type=int, default=18250)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--rmi", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    net_plan = make_plan(a.rounds, rng)
    host_plan = host_plan_for(rng)
    budget = fresh_connections(host_plan)
    if budget > 1000:
        print(f"host plan needs {budget} fresh connections > 1,000", file=sys.stderr)
        return 2

    results: list[dict] = []
    name, net, srv = f"optimizer-s4-amt-{TAG}", f"optimizer-s4-net-{TAG}", f"optimizer-s4-asrv-{TAG}"
    tw_before = time_wait_count()
    try:
        if not a.no_build:
            sh("docker", "build", "-t", a.image, a.context, timeout=900)
        sh("docker", "network", "create", net)
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2", "--memory", "3g", a.image)
        sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image, "-c",
           wait_health_cmd(f"http://{srv}:8080/health"), timeout=120)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image,
               "-c", BURST, srv, "8080", json.dumps(net_plan), timeout=900)
        results.append(summarize("in-network", json.loads(p.stdout.strip().splitlines()[-1])))

        sh("docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
           "-p", f"127.0.0.1:{a.port}:8080", a.image)
        sh(sys.executable, "-c", wait_health_cmd(f"http://127.0.0.1:{a.port}/health"), timeout=120)
        p = sh(sys.executable, "-c", BURST, "127.0.0.1", str(a.port), json.dumps(host_plan), timeout=900)
        results.append(summarize("host", json.loads(p.stdout.strip().splitlines()[-1])))
    except Exception as e:  # noqa: BLE001
        results.append({"where": "harness", "ok": False, "error": str(e)[-1500:]})
    finally:
        sh("docker", "rm", "-f", name, srv, check=False)
        sh("docker", "network", "rm", net, check=False)
        if a.rmi:
            sh("docker", "rmi", "-f", a.image, check=False)
    tw_end = tw = time_wait_count()
    t0 = time.time()
    while tw >= 2000 and time.time() - t0 < 180:
        time.sleep(10)
        tw = time_wait_count()
    ok = bool(results) and all(r["ok"] for r in results)
    for r in results:
        print(json.dumps(r))
    report = {"ok": ok, "seed": a.seed, "rounds": a.rounds,
              "host_fresh_connection_budget": budget,
              "time_wait": {"before": tw_before, "at_end": tw_end, "released_at": tw,
                            "waited_s": round(time.time() - t0, 1)}, "results": results}
    print(json.dumps(report["time_wait"]))
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"RESULT {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
