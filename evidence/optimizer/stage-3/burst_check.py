"""Stage 3 burst check (no lost increments). Standard library only.

Builds the stage-3 image, runs it with --cpus 2 --memory 3g, and fires bursts of N
POST /counter/increment requests released together: each request on its own thread
and its own fresh connection, connected first, then all sent past one barrier.

For every burst from seed s (set with POST /_test/reset):
  - all N responses are 200 with Content-Type application/json, no transport error
  - the returned values are exactly {s+1 .. s+N}, each once
  - the next GET /counter reads s+N
Each (seed, N) is repeated --repeats times. The seeds include 0 and nonzero values
(7, 1_000_000 and random ones). Bursts run from a sibling container on the same Docker network (all --sizes, no
host port forwarding) and, smaller (--host-sizes), from the host through the
published port: each host connection costs the shared Windows host ephemeral ports
for minutes (TIME_WAIT), and exhausting them breaks every seat's host-side tests.

    python evidence/optimizer/stage-3/burst_check.py [--context stage-3] [--port 18240]
        [--sizes 20,50,100,200] [--repeats 3] [--seed 11] [--out report.json] [--rmi]

Exit 0 when every burst passes. Containers/networks/images are prefixed `optimizer-`
and removed at the end (the image only with --rmi).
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

# Runs both on the host and inside a sibling container: python - <host> <port> <plan-json>
BURST = r'''
import http.client, json, sys, threading, time
host, port, plan = sys.argv[1], int(sys.argv[2]), json.loads(sys.argv[3])

def conn_open(timeout):
    for _ in range(200):
        c = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            c.connect(); return c
        except OSError as e:
            c.close()
            # a Windows client out of ephemeral ports or socket buffers (10048, 10055)
            # fails before anything is sent: a client limit, so retry the connect
            if getattr(e, "winerror", None) not in (10048, 10055): raise
            time.sleep(0.05)
    raise OSError("client out of ephemeral ports")

def call(method, path, body=None, timeout=15):
    c = conn_open(timeout)
    try:
        c.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
        r = c.getresponse(); return r.status, r.read(), r.getheader("Content-Type") or ""
    finally:
        c.close()

def burst(n, timeout=15):
    res = [None] * n
    conns = [None] * n
    bar = threading.Barrier(n)
    def worker(i):
        try:
            conns[i] = conn_open(timeout)
        except Exception as e:
            res[i] = ("connect-error", repr(e), 0.0)
        try:
            bar.wait(30)
        except threading.BrokenBarrierError:
            pass
        if conns[i] is None:
            return
        t0 = time.perf_counter()
        try:
            conns[i].request("POST", "/counter/increment")
            r = conns[i].getresponse()
            body = r.read()
            res[i] = (r.status, body.decode("utf-8", "replace"), time.perf_counter() - t0,
                      r.getheader("Content-Type") or "")
        except Exception as e:
            res[i] = ("error", repr(e), time.perf_counter() - t0)
        finally:
            conns[i].close()
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in ts: t.start()
    for t in ts: t.join(60)
    return res

out = []
for seed, n in plan:
    st, _, _ = call("POST", "/_test/reset", json.dumps({"value": seed}).encode(), timeout=10)
    res = burst(n)
    final = json.loads(call("GET", "/counter")[1])["value"]
    statuses, values, errors, worst, bad_ct = {}, [], [], 0.0, 0
    for r in res:
        if r is None:
            errors.append("no result"); continue
        statuses[str(r[0])] = statuses.get(str(r[0]), 0) + 1
        worst = max(worst, r[2])
        if r[0] == 200:
            try:
                values.append(json.loads(r[1])["value"])
            except Exception as e:
                errors.append("bad body " + r[1][:80])
            if not r[3].startswith("application/json"):
                bad_ct += 1
        else:
            errors.append(str(r[0]) + " " + str(r[1])[:120])
    expected = list(range(seed + 1, seed + n + 1))
    ok = (st == 204 and statuses == {"200": n} and sorted(values) == expected
          and final == seed + n and bad_ct == 0)
    out.append({"seed": seed, "n": n, "ok": ok, "reset_status": st, "statuses": statuses,
                "distinct": len(set(values)), "missing": sorted(set(expected) - set(values))[:10],
                "duplicates": len(values) - len(set(values)), "final": final,
                "expected_final": seed + n, "max_ms": round(worst * 1000, 1),
                "bad_content_type": bad_ct, "errors": errors[:5]})
print(json.dumps(out))
'''


def sh(*args: str, check: bool = True, timeout: float = 600, stdin: str | None = None):
    p = subprocess.run(list(args), input=stdin, capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace",
                       stdin=None if stdin is not None else subprocess.DEVNULL)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:6])} -> {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def make_plan(sizes: list[int], repeats: int, rng: random.Random) -> list[list[int]]:
    plan = []
    for n in sizes:
        seeds = [0, 7, 1_000_000] + [rng.randint(1, 999_000) for _ in range(max(0, repeats - 1))]
        for s in seeds:
            for _ in range(repeats):
                plan.append([s, n])
    return plan


def summarize(where: str, rows: list[dict]) -> dict:
    fails = [r for r in rows if not r["ok"]]
    by_n: dict[int, dict] = {}
    for r in rows:
        d = by_n.setdefault(r["n"], {"bursts": 0, "failed": 0, "max_ms": 0.0})
        d["bursts"] += 1
        d["failed"] += not r["ok"]
        d["max_ms"] = max(d["max_ms"], r["max_ms"])
    return {"where": where, "ok": not fails and bool(rows), "bursts": len(rows),
            "failed": len(fails), "by_size": by_n, "first_failures": fails[:5]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default=str(REPO / "stage-3"))
    ap.add_argument("--image", default="optimizer-stage3:burst")
    ap.add_argument("--port", type=int, default=18240)
    ap.add_argument("--sizes", default="20,50,100,200", help="burst sizes, in-network leg")
    ap.add_argument("--host-sizes", default="20,50",
                    help="burst sizes for the host leg; kept small because every host "
                         "connection leaves sockets in TIME_WAIT for minutes and a "
                         "shared Windows host runs out of ephemeral ports (WinError 10048)")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--rmi", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    sizes = [int(x) for x in a.sizes.split(",")]
    plan = make_plan(sizes, a.repeats, rng)
    host_plan = make_plan([int(x) for x in a.host_sizes.split(",")], a.repeats, rng)

    results: list[dict] = []
    name = f"optimizer-s3-burst-{TAG}"
    net = f"optimizer-s3-net-{TAG}"
    srv = f"optimizer-s3-bsrv-{TAG}"
    try:
        if not a.no_build:
            sh("docker", "build", "-t", a.image, a.context, timeout=900)
        sh("docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
           "-p", f"127.0.0.1:{a.port}:8080", a.image)
        sh(sys.executable, "-c", "import time,urllib.request\nfor _ in range(600):\n try:\n"
           f"  urllib.request.urlopen('http://127.0.0.1:{a.port}/health',timeout=1);break\n"
           " except Exception: time.sleep(0.1)", timeout=120)
        p = sh(sys.executable, "-c", BURST, "127.0.0.1", str(a.port), json.dumps(host_plan),
               timeout=900)
        rows = json.loads(p.stdout.strip().splitlines()[-1])
        results.append(summarize("host", rows))

        sh("docker", "network", "create", net)
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2",
           "--memory", "3g", a.image)
        sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image, "-c",
           "import time,urllib.request\nfor _ in range(600):\n try:\n"
           f"  urllib.request.urlopen('http://{srv}:8080/health',timeout=1);break\n"
           " except Exception: time.sleep(0.1)", timeout=120)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", a.image,
               "-c", BURST, srv, "8080", json.dumps(plan), timeout=900)
        rows = json.loads(p.stdout.strip().splitlines()[-1])
        results.append(summarize("in-network", rows))
    except Exception as e:  # noqa: BLE001
        results.append({"where": "harness", "ok": False, "error": str(e)[-1500:]})
    finally:
        sh("docker", "rm", "-f", name, srv, check=False)
        sh("docker", "network", "rm", net, check=False)
        if a.rmi:
            sh("docker", "rmi", "-f", a.image, check=False)
    ok = bool(results) and all(r["ok"] for r in results)
    for r in results:
        print(json.dumps(r))
    report = {"ok": ok, "seed": a.seed, "sizes": sizes, "host_sizes": a.host_sizes,
              "repeats": a.repeats, "plan_len": len(plan), "host_plan_len": len(host_plan),
              "results": results}
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"RESULT {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
