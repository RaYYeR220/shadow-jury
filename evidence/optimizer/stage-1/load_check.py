"""Stage 1 load, limits and packaging check (WI-3). Standard library only.

Builds the stage-1 image and checks, under the spec's resource limits
(--cpus 2 --memory 3g):

  image      : verification code is not in the image; image sets no PORT   (R1.1, R1.5)
  startup    : container start -> first 200 on /health, must be < 60 s      (R1.6)
  healthcheck: Docker HEALTHCHECK reports "healthy"                          (R1.6)
  port       : with -e PORT=9123 the service listens on 9123                (R1.5)
  increments : reset v, N concurrent increments from N fresh connections;
               returned values are exactly {v+1..v+N}, final read is v+N    (R1.16, R1.19)
  load       : W workers, M mixed requests; max latency < 5 s (reset < 10 s) (R1.7)
               once through the host port mapping, once from a sibling container
               (2W workers, 2M requests) to isolate server latency
  offline    : container on an --internal network (no egress) still becomes
               healthy, probed from a sibling container                     (R1.8)

    python evidence/optimizer/stage-1/load_check.py [--context stage-1] [--port 18210]
        [--workers 32] [--requests 2000] [--increments 400] [--out report.json] [--rmi]

Exit code 0 when every check passes, 1 otherwise. Every container, network and image
it creates is prefixed `optimizer-` and removed at the end (the image only with --rmi).
Run it under `python factory/tools/bg.py run --lock heavy --timeout 900 -- ...`.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import http.client
import json
import random
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
TAG = uuid.uuid4().hex[:8]


def sh(*args: str, check: bool = True, timeout: float = 600) -> subprocess.CompletedProcess:
    p = subprocess.run(list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} -> {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def request(port: int, method: str, path: str, body: bytes | None = None,
            timeout: float = 15.0) -> tuple[int, bytes, str, float]:
    """One request on a fresh connection. Returns (status, body, content-type, seconds).

    A Windows client can run out of ephemeral ports (WinError 10048, sockets in
    TIME_WAIT from earlier runs); that is a client limit, so the connect is retried and
    the clock starts at the attempt that got a local port."""
    for _ in range(100):
        t0 = time.perf_counter()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.connect()
            break
        except OSError as e:
            conn.close()
            if getattr(e, "winerror", None) != 10048 and e.errno not in (98, 10048):
                raise
            time.sleep(0.1)
    else:
        raise OSError("client ran out of ephemeral ports")
    try:
        headers = {"Content-Type": "application/json"} if body else {}
        conn.request(method, path, body=body, headers=headers)
        r = conn.getresponse()
        data = r.read()
        return r.status, data, r.getheader("Content-Type") or "", time.perf_counter() - t0
    finally:
        conn.close()


def wait_health(port: int, limit: float) -> float | None:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit:
        try:
            st, body, _, _ = request(port, "GET", "/health", timeout=2)
            if st == 200 and json.loads(body) == {"status": "ok"}:
                return time.perf_counter() - t0
        except Exception:
            pass
        time.sleep(0.05)
    return None


def run_container(image: str, name: str, host_port: int, container_port: int | None) -> None:
    args = ["docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
            "-p", f"127.0.0.1:{host_port}:{container_port or 8080}"]
    if container_port is not None:
        args += ["-e", f"PORT={container_port}"]
    sh(*args, image)


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, name: str, ok: bool, reqs: str, **detail) -> None:
        self.checks.append({"check": name, "ok": bool(ok), "requirements": reqs, **detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} ({reqs}) {json.dumps(detail)}", flush=True)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c["ok"] for c in self.checks)


def check_image(rep: Report, image: str) -> None:
    p = sh("docker", "run", "--rm", "--entrypoint", "python", image, "-c",
           "import os;print(os.getcwd());print(sorted(os.listdir('/srv')));"
           "print(os.path.exists('/srv/app/server.py'));print(os.environ.get('PORT'))")
    cwd, listing, has_server, port_env = p.stdout.strip().splitlines()[:4]
    rep.add("image_layout", cwd == "/srv" and listing == "['app']" and has_server == "True"
            and port_env == "None", "R1.1 R1.5",
            workdir=cwd, srv_contents=listing, server_present=has_server, port_env=port_env)


def check_startup_and_healthcheck(rep: Report, image: str, port: int) -> str:
    name = f"optimizer-s1-main-{TAG}"
    t0 = time.perf_counter()
    run_container(image, name, port, None)
    up = wait_health(port, 60)
    total = time.perf_counter() - t0
    rep.add("startup_first_health_200", up is not None and total < 60, "R1.6",
            seconds_from_docker_run=round(total, 3))
    status = ""
    deadline = time.perf_counter() + 60
    while time.perf_counter() < deadline:
        status = sh("docker", "inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip()
        if status in ("healthy", "unhealthy"):
            break
        time.sleep(0.5)
    rep.add("docker_healthcheck", status == "healthy", "R1.6", status=status,
            seconds_from_docker_run=round(time.perf_counter() - t0, 3))
    return name


def check_port_env(rep: Report, image: str, port: int) -> None:
    name = f"optimizer-s1-port-{TAG}"
    try:
        run_container(image, name, port, 9123)
        up = wait_health(port, 60)
        status = ""
        deadline = time.perf_counter() + 60
        while up is not None and time.perf_counter() < deadline:
            status = sh("docker", "inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip()
            if status in ("healthy", "unhealthy"):
                break
            time.sleep(0.5)
        rep.add("port_env_9123", up is not None and status == "healthy", "R1.5",
                seconds=None if up is None else round(up, 3), healthcheck=status)
    finally:
        sh("docker", "rm", "-f", name, check=False)


def check_increments(rep: Report, port: int, n: int, workers: int) -> None:
    v = random.randint(0, 500_000)
    st, body, _, _ = request(port, "POST", "/_test/reset", json.dumps({"value": v}).encode())
    ok_reset = st == 204 and body == b""
    with cf.ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(lambda _: request(port, "POST", "/counter/increment"), range(n)))
    statuses = {r[0] for r in results}
    values = [json.loads(r[1])["value"] for r in results if r[0] == 200]
    st2, body2, _, _ = request(port, "GET", "/counter")
    final = json.loads(body2).get("value") if st2 == 200 else None
    ok = (ok_reset and statuses == {200} and sorted(values) == list(range(v + 1, v + n + 1))
          and final == v + n)
    rep.add("concurrent_increments_exact", ok, "R1.16 R1.19", seed_value=v, increments=n,
            workers=workers, statuses=sorted(statuses), distinct_values=len(set(values)),
            min=min(values) if values else None, max=max(values) if values else None,
            final=final, expected_final=v + n)


def check_load(rep: Report, port: int, total: int, workers: int, seed: int) -> None:
    mix = (["inc"] * 50) + (["get"] * 35) + (["health"] * 10) + (["reset"] * 5)
    rng = random.Random(seed)
    plan = [(rng.choice(mix), rng.randint(0, 1_000_000)) for _ in range(total)]

    # Host side: one keep-alive HTTP/1.1 connection per worker thread (reopened after any
    # error), so the shared Windows host does not run out of ephemeral ports. Fresh
    # connection per request is covered by the increments check and the in-network load.
    local = threading.local()
    req = {"inc": ("POST", "/counter/increment"), "get": ("GET", "/counter"),
           "health": ("GET", "/health"), "reset": ("POST", "/_test/reset")}

    def one(item):
        kind, v = item
        method, path = req[kind]
        body = json.dumps({"value": v}).encode() if kind == "reset" else (b"{}" if kind == "inc" else None)
        t0 = time.perf_counter()
        try:
            conn = getattr(local, "conn", None)
            if conn is None:
                conn = local.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            conn.request(method, path, body=body,
                         headers={"Content-Type": "application/json"} if body else {})
            r = conn.getresponse()
            r.read()
            if r.getheader("Connection", "").lower() == "close":
                conn.close()
                local.conn = None
            return kind, r.status, time.perf_counter() - t0
        except Exception as e:  # timeout or reset connection counts as a failure
            if getattr(local, "conn", None) is not None:
                local.conn.close()
            local.conn = None
            return kind, f"error:{type(e).__name__}:{e}"[:120], 99.0

    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(workers) as ex:
        out = list(ex.map(one, plan))
    wall = time.perf_counter() - t0
    expect = {"inc": 200, "get": 200, "health": 200, "reset": 204}
    bad = [(k, s) for k, s, _ in out if s != expect[k]]
    lat = {k: [d for kk, _, d in out if kk == k] for k in expect}
    summary = {k: {"n": len(v), "p50_ms": round(pct(v, .5) * 1000, 1),
                   "p99_ms": round(pct(v, .99) * 1000, 1),
                   "max_ms": round(max(v) * 1000, 1) if v else 0} for k, v in lat.items()}
    worst_nonreset = max((d for k, _, d in out if k != "reset"), default=0)
    worst_reset = max(lat["reset"], default=0)
    ok = not bad and worst_nonreset < 5 and worst_reset < 10
    rep.add("mixed_load_latency", ok, "R1.7", requests=total, workers=workers, seed=seed,
            wall_s=round(wall, 2), rps=round(total / wall, 1), bad_statuses=bad[:10],
            per_kind=summary)
    # After the storm the counter must still be coherent: reset then read back exactly.
    st, _, _, _ = request(port, "POST", "/_test/reset", b'{"value": 7}')
    a = json.loads(request(port, "POST", "/counter/increment")[1])["value"]
    b = json.loads(request(port, "POST", "/counter/increment")[1])["value"]
    c = json.loads(request(port, "GET", "/counter")[1])["value"]
    rep.add("post_load_sequence_7_8_9_9", st == 204 and (a, b, c) == (8, 9, 9), "R1.16",
            observed=[a, b, c])


IN_NETWORK_LOAD = r"""
import concurrent.futures as cf, http.client, json, random, sys, time
host, total, workers, seed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
rng = random.Random(seed)
mix = ["inc"] * 50 + ["get"] * 35 + ["health"] * 10 + ["reset"] * 5
plan = [(rng.choice(mix), rng.randint(0, 1000000)) for _ in range(total)]
REQ = {"inc": ("POST", "/counter/increment"), "get": ("GET", "/counter"),
       "health": ("GET", "/health"), "reset": ("POST", "/_test/reset")}
WANT = {"inc": 200, "get": 200, "health": 200, "reset": 204}
def one(item):
    k, v = item
    t = time.perf_counter()
    try:
        c = http.client.HTTPConnection(host, 8080, timeout=15)
        m, p = REQ[k]
        c.request(m, p, body=json.dumps({"value": v}).encode() if k == "reset" else None)
        r = c.getresponse(); r.read(); c.close()
        return k, r.status == WANT[k], time.perf_counter() - t
    except Exception:
        return k, False, 99.0
t0 = time.perf_counter()
with cf.ThreadPoolExecutor(workers) as ex:
    out = list(ex.map(one, plan))
res = {"wall_s": round(time.perf_counter() - t0, 2), "bad": sum(1 for _, ok, _ in out if not ok)}
for k in WANT:
    d = sorted(x[2] for x in out if x[0] == k)
    if d:
        res[k] = {"n": len(d), "p50_ms": round(d[len(d) // 2] * 1000, 1),
                  "p99_ms": round(d[int(.99 * (len(d) - 1))] * 1000, 1), "max_ms": round(d[-1] * 1000, 1)}
print(json.dumps(res))
"""


def check_in_network_load(rep: Report, image: str, total: int, workers: int, seed: int) -> None:
    """Same mixed load from a sibling container: server latency without Docker Desktop's
    host port forwarding, which on Windows adds multi-second tail spikes of its own."""
    net = f"optimizer-s1-lnet-{TAG}"
    srv = f"optimizer-s1-lsrv-{TAG}"
    try:
        sh("docker", "network", "create", net)
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2",
           "--memory", "3g", image)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", image,
               "-c", "import time,urllib.request\nfor _ in range(600):\n try:\n"
               f"  urllib.request.urlopen('http://{srv}:8080/health',timeout=1);break\n"
               " except Exception: time.sleep(0.1)", timeout=120)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", image,
               "-c", IN_NETWORK_LOAD, srv, str(total), str(workers), str(seed), timeout=600)
        res = json.loads(p.stdout.strip().splitlines()[-1])
        worst = max((v["max_ms"] for k, v in res.items() if isinstance(v, dict) and k != "reset"),
                    default=0)
        worst_reset = res.get("reset", {}).get("max_ms", 0)
        rep.add("in_network_load_latency", res["bad"] == 0 and worst < 5000 and worst_reset < 10000,
                "R1.7", requests=total, workers=workers, seed=seed, **res)
    finally:
        sh("docker", "rm", "-f", srv, check=False)
        sh("docker", "network", "rm", net, check=False)


def check_memory(rep: Report, name: str) -> None:
    p = sh("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name, check=False)
    rep.add("memory_info", True, "R1.7", mem_usage=p.stdout.strip())


def check_offline(rep: Report, image: str) -> None:
    net = f"optimizer-s1-net-{TAG}"
    srv = f"optimizer-s1-off-{TAG}"
    probe = f"optimizer-s1-probe-{TAG}"
    probe_code = (
        "import json,socket,time,urllib.request\n"
        "egress=True\n"
        "try:\n socket.create_connection(('1.1.1.1',80),timeout=3).close()\n"
        "except OSError:\n egress=False\n"
        "t0=time.time();up=None\n"
        "while time.time()-t0<60:\n"
        " try:\n"
        f"  r=urllib.request.urlopen('http://{srv}:8080/health',timeout=2)\n"
        "  if r.status==200 and json.loads(r.read())=={'status':'ok'}:\n   up=time.time()-t0;break\n"
        " except Exception: pass\n"
        " time.sleep(0.1)\n"
        "print(json.dumps({'egress':egress,'health_after_s':up}))\n"
    )
    try:
        sh("docker", "network", "create", "--internal", net)
        t0 = time.perf_counter()
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2",
           "--memory", "3g", image)
        p = sh("docker", "run", "--rm", "--name", probe, "--network", net, "--entrypoint",
               "python", image, "-c", probe_code, timeout=120)
        res = json.loads(p.stdout.strip().splitlines()[-1])
        rep.add("offline_startup_internal_network", (not res["egress"])
                and res["health_after_s"] is not None, "R1.8",
                egress_possible=res["egress"], health_after_s=res["health_after_s"],
                seconds_from_docker_run=round(time.perf_counter() - t0, 3))
    finally:
        sh("docker", "rm", "-f", srv, probe, check=False)
        sh("docker", "network", "rm", net, check=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default=str(REPO / "stage-1"))
    ap.add_argument("--image", default="optimizer-stage1:check")
    ap.add_argument("--port", type=int, default=18210)
    ap.add_argument("--port2", type=int, default=18211)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--requests", type=int, default=2000)
    ap.add_argument("--increments", type=int, default=400)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--rmi", action="store_true", help="remove the image at the end")
    ap.add_argument("--out")
    a = ap.parse_args()
    random.seed(a.seed)

    rep = Report()
    main_name = None
    try:
        if not a.no_build:
            t0 = time.perf_counter()
            sh("docker", "build", "-t", a.image, a.context, timeout=900)
            rep.add("docker_build", True, "R1.1", context=a.context,
                    seconds=round(time.perf_counter() - t0, 2))
        check_image(rep, a.image)
        main_name = check_startup_and_healthcheck(rep, a.image, a.port)
        check_increments(rep, a.port, a.increments, a.workers)
        check_load(rep, a.port, a.requests, a.workers, a.seed)
        check_memory(rep, main_name)
        sh("docker", "rm", "-f", main_name, check=False)
        main_name = None
        check_in_network_load(rep, a.image, a.requests * 2, a.workers * 2, a.seed + 1)
        check_port_env(rep, a.image, a.port2)
        check_offline(rep, a.image)
    except Exception as e:  # noqa: BLE001 - report any failure as a failed check
        rep.add("harness_error", False, "-", error=str(e)[-1500:])
    finally:
        if main_name:
            sh("docker", "rm", "-f", main_name, check=False)
        if a.rmi:
            sh("docker", "rmi", "-f", a.image, check=False)
    result = {"ok": rep.ok, "seed": a.seed, "checks": rep.checks}
    if a.out:
        Path(a.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"RESULT {'PASS' if rep.ok else 'FAIL'} ({sum(c['ok'] for c in rep.checks)}/{len(rep.checks)})")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
