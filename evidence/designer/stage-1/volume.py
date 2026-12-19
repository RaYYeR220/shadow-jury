"""Full-volume timing of the state-transfer and reset endpoints (WI-9; R1.15, R1.16, R1.53).

Runs inside df-harness-runner:latest on the service's Docker network, driven by
volcheck.py. It builds the largest state §2 allows, then times

    GET  /_test/export    (limit 1 s)
    POST /_test/import    (limit 10 s)
    POST /_test/reset     (limit 10 s)

each alone and while a burst of 50 reads is in flight, and checks that an
import restores what the service showed before.

``--mode plans`` (WI-12; R1.16) instead builds a state with wide advisory
ranges (about 40k open exposures), asks the host for a SIGKILL restart
(/work/kill-now -> /work/restarted), then times 180 daily plans with slots
cycling 12/36/1000, up to 40 upgrades scanned back per day, and a burst of 50
reads in flight during every third plan.

    python volume.py --base URL [--mode transfer|plans] [--seed 7] [--repeats 3] [--out /work/volume.json]
"""

import argparse
import json
import os
import random
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

TEAMS, DEPLOYMENTS, PACKAGES, RELEASES_PER_PACKAGE = 20, 300, 100, 30
ADVISORIES, PACKAGES_PER_DEPLOYMENT, DAYS, SLOTS = 600, 30, 180, 40
LIMITS = {"export": 1.0, "import": 10.0, "reset": 10.0, "read": 1.0}
WORKERS = 16
BURST = 50


def version(i: int) -> str:
    return f"1.{i}.0"


class Builder:
    """Drives the service to full volume through its own API."""

    def __init__(self, base: str, seed: int, wide: bool = False):
        self.base = base
        self.wide = wide
        self.rng = random.Random(seed)
        self.local = threading.local()
        self.keys = 0
        self.lock = threading.Lock()
        self.calls = 0
        self.slowest_calls = []            # (seconds, "POST path day")
        self.reset_body = {
            "teams": [{"team_id": f"team{t:02d}", "token": f"tok-team{t:02d}"} for t in range(TEAMS)],
            "deployments": [{"deployment_id": f"dep{d:03d}", "team_id": f"team{d % TEAMS:02d}",
                             "criticality": self.rng.randint(1, 5),
                             "windows": sorted(self.rng.sample(range(7), self.rng.randint(1, 4)))}
                            for d in range(DEPLOYMENTS)],
            "feed_token": "tok-feed", "scanner_token": "tok-scanner", "ops_token": "tok-ops",
        }
        self.packages = [f"pkg{p:03d}" for p in range(PACKAGES)]
        self.running = {}

    def client(self) -> httpx.Client:
        if not hasattr(self.local, "client"):
            self.local.client = httpx.Client(base_url=self.base, timeout=30.0)
        return self.local.client

    def post(self, path: str, token: str, body: dict, ok: int) -> dict:
        with self.lock:
            self.keys += 1
            key = f"v{self.keys}"
        started = time.monotonic()
        resp = self.client().post(path, json=body, headers={"Authorization": f"Bearer {token}",
                                                            "Idempotency-Key": key})
        elapsed = time.monotonic() - started
        with self.lock:
            self.calls += 1
            self.slowest_calls = sorted(self.slowest_calls + [(elapsed, f"POST {path} day {body.get('day')}")],
                                        reverse=True)[:5]
        if resp.status_code != ok:
            raise RuntimeError(f"POST {path} {str(body)[:120]} -> {resp.status_code} {resp.text[:200]}")
        return resp.json()

    def parallel(self, fn, items) -> list:
        with ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(fn, items))

    def scan(self, deployment_id: str, day: int) -> None:
        packages = [{"package": p, "version": v} for p, v in sorted(self.running[deployment_id].items())]
        self.post(f"/deployments/{deployment_id}/scans", "tok-scanner", {"day": day, "packages": packages}, 200)

    def build_base(self) -> None:
        """Reset, every release and advisory, and a 30-package scan of every deployment, all on day 0."""
        resp = self.client().post("/_test/reset", json=self.reset_body)
        if resp.status_code != 204:
            raise RuntimeError(f"reset -> {resp.status_code} {resp.text[:200]}")
        self.parallel(lambda pv: self.post("/releases", "tok-feed",
                                           {"package": pv[0], "version": version(pv[1]), "day": 0}, 201),
                      [(p, i) for p in self.packages for i in range(RELEASES_PER_PACKAGE)])
        self.parallel(lambda n: self.post("/advisories", "tok-feed", self.advisory(n), 201), range(ADVISORIES))
        for row in self.reset_body["deployments"]:
            chosen = self.rng.sample(self.packages, PACKAGES_PER_DEPLOYMENT)
            self.running[row["deployment_id"]] = {p: version(self.rng.randint(0, 12)) for p in chosen}
        self.parallel(lambda d: self.scan(d, 0), sorted(self.running))

    def build(self) -> dict:
        started = time.monotonic()
        self.build_base()
        upgrades = 0
        advisory_ids = [f"ADV{n:04d}" for n in range(ADVISORIES)]
        for day in range(DAYS):
            plan = self.post("/plans", "tok-ops", {"day": day, "slots": SLOTS}, 201)["plan"]
            carried = {}
            for up in plan["upgrades"]:
                if self.rng.random() < 0.6:              # teams carry out part of the plan
                    carried.setdefault(up["deployment_id"], {})[up["package"]] = up["version"]
            for deployment_id, moved in carried.items():
                self.running[deployment_id].update(moved)
                upgrades += len(moved)
            self.parallel(lambda d: self.scan(d, day), sorted(carried))
            if day % 30 == 29:
                for advisory_id in self.rng.sample(advisory_ids, 10):
                    self.post(f"/advisories/{advisory_id}/exploited", "tok-feed", {"day": day}, 200)
                    advisory_ids.remove(advisory_id)
        return {"build_s": round(time.monotonic() - started, 1), "calls": self.calls,
                "slowest_call_s": round(self.slowest_calls[0][0], 3),
                "slowest_calls": [[round(t, 3), what] for t, what in self.slowest_calls],
                "upgrades_carried": upgrades}

    def advisory(self, n: int) -> dict:
        rng = random.Random(f"adv-{n}")
        if self.wide:
            return self.wide_advisory(n, rng)
        cuts = sorted(rng.sample(range(RELEASES_PER_PACKAGE), min(RELEASES_PER_PACKAGE, 2 * rng.randint(1, 10))))
        ranges = [{"introduced": version(cuts[i]), "fixed": version(cuts[i + 1])} for i in range(0, len(cuts) - 1, 2)]
        if rng.random() < 0.2:
            ranges[-1]["fixed"] = None
        return {"advisory_id": f"ADV{n:04d}", "package": self.packages[rng.randrange(PACKAGES)], "ranges": ranges,
                "severity": rng.randint(0, 100), "likelihood": rng.randint(0, 1000), "day": 0}


    def wide_advisory(self, n: int, rng: random.Random) -> dict:
        """1-10 overlapping ranges, each starting at or below 1.3.0 and fixed between 1.13.0 and
        1.29.0 (a few open-ended), so most running versions (1.0.0-1.12.0) are inside."""
        ranges = []
        for _ in range(rng.randint(1, 10)):
            introduced = None if rng.random() < 0.3 else version(rng.randint(0, 3))
            fixed = None if rng.random() < 0.05 else version(rng.randint(13, RELEASES_PER_PACKAGE - 1))
            ranges.append({"introduced": introduced, "fixed": fixed})
        return {"advisory_id": f"ADV{n:04d}", "package": self.packages[rng.randrange(PACKAGES)], "ranges": ranges,
                "severity": rng.randint(0, 100), "likelihood": rng.randint(0, 1000), "day": 0}


# --- timing -------------------------------------------------------------------


def reads(base: str) -> list:
    """50 ops reads of the kinds a dashboard makes."""
    out = []
    for i in range(BURST):
        kind = i % 3
        if kind == 0:
            out.append(("/exposures", {"limit": 500}))
        elif kind == 1:
            out.append(("/summary", {}))
        else:
            out.append((f"/deployments/dep{(i * 7) % DEPLOYMENTS:03d}", {}))
    return out


def timed(fn) -> tuple:
    started = time.monotonic()
    result = fn()
    return time.monotonic() - started, result


def with_burst(base: str, fn) -> tuple:
    """Run ``fn`` while 50 reads are in flight; returns (fn seconds, fn result, read statuses, slowest read)."""
    barrier = threading.Barrier(BURST + 1)
    results = []
    lock = threading.Lock()

    def read(path_params) -> None:
        path, params = path_params
        with httpx.Client(base_url=base, timeout=30.0) as client:
            barrier.wait()
            started = time.monotonic()
            try:
                status = client.get(path, params=params, headers={"Authorization": "Bearer tok-ops"}).status_code
            except httpx.HTTPError as error:
                status = type(error).__name__
            with lock:
                results.append((status, time.monotonic() - started))

    threads = [threading.Thread(target=read, args=(r,)) for r in reads(base)]
    for thread in threads:
        thread.start()
    barrier.wait()
    seconds, result = timed(fn)
    for thread in threads:
        thread.join()
    return seconds, result, sorted({str(s) for s, _ in results}), max(t for _, t in results)


def snapshot(client: httpx.Client) -> dict:
    headers = {"Authorization": "Bearer tok-ops"}
    rows, after = [], None
    while True:
        params = {"limit": 500, **({"after": after} if after else {})}
        page = client.get("/exposures", params=params, headers=headers).json()
        rows += page["exposures"]
        if not page["has_more"]:
            break
        after = f"{rows[-1]['deployment_id']}/{rows[-1]['advisory_id']}"
    return {"summary": client.get("/summary", headers=headers).json(), "exposures": rows,
            "dep000": client.get("/deployments/dep000", headers=headers).json()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--mode", choices=("transfer", "plans"), default="transfer")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", default="/work/volume.json")
    args = parser.parse_args()
    return plans_mode(args) if args.mode == "plans" else transfer_mode(args)


def transfer_mode(args) -> int:
    builder = Builder(args.base, args.seed)
    out = {"state": {"teams": TEAMS, "deployments": DEPLOYMENTS, "releases": PACKAGES * RELEASES_PER_PACKAGE,
                     "advisories": ADVISORIES, "packages_per_deployment": PACKAGES_PER_DEPLOYMENT,
                     "plans": DAYS, "slots": SLOTS}}
    out["build"] = builder.build()
    client = httpx.Client(base_url=args.base, timeout=60.0)
    before = snapshot(client)
    out["state"]["open_exposures"] = before["summary"]["open_exposures"]

    def export():
        resp = client.get("/_test/export")
        if resp.status_code != 200:
            raise RuntimeError(f"export -> {resp.status_code}")
        return resp.content

    def importer(document: bytes):
        def run():
            resp = client.post("/_test/import", content=document, headers={"Content-Type": "application/json"})
            if resp.status_code != 204:
                raise RuntimeError(f"import -> {resp.status_code} {resp.text[:200]}")
        return run

    def reset():
        resp = client.post("/_test/reset", json=builder.reset_body)
        if resp.status_code != 204:
            raise RuntimeError(f"reset -> {resp.status_code} {resp.text[:200]}")

    samples = {name: [] for name in ("export", "import", "reset", "export+50", "import+50", "reset+50")}
    burst_reads = {name: [] for name in ("export+50", "import+50", "reset+50")}
    document = b""
    for _ in range(args.repeats):
        seconds, document = timed(export)
        samples["export"].append(seconds)
        seconds, document, statuses, slowest = with_burst(args.base, export)
        samples["export+50"].append(seconds)
        burst_reads["export+50"].append({"statuses": statuses, "slowest_read_s": round(slowest, 3)})
        samples["reset"].append(timed(reset)[0])
        samples["import"].append(timed(importer(document))[0])
        seconds, _, statuses, slowest = with_burst(args.base, reset)
        samples["reset+50"].append(seconds)
        burst_reads["reset+50"].append({"statuses": statuses, "slowest_read_s": round(slowest, 3)})
        seconds, _, statuses, slowest = with_burst(args.base, importer(document))
        samples["import+50"].append(seconds)
        burst_reads["import+50"].append({"statuses": statuses, "slowest_read_s": round(slowest, 3)})

    after = snapshot(client)
    out["export_bytes"] = len(document)
    out["import_restores_state"] = after == before
    out["timings"] = {}
    problems = []
    for name, values in samples.items():
        limit = LIMITS[name.split("+")[0]]
        worst = max(values)
        out["timings"][name] = {"max_s": round(worst, 3), "median_s": round(statistics.median(values), 3),
                                "all_s": [round(v, 3) for v in values], "limit_s": limit, "ok": worst < limit}
        if worst >= limit:
            problems.append(f"R1.16 {name}: max {worst:.3f} s >= {limit} s")
    out["burst_reads"] = burst_reads
    if out["build"]["slowest_call_s"] >= LIMITS["read"]:
        problems.append(f"R1.16 building the state: slowest call {out['build']['slowest_calls'][0]}")
    for name, runs in burst_reads.items():
        worst = max(r["slowest_read_s"] for r in runs)
        if worst >= LIMITS["read"]:
            problems.append(f"R1.16 reads during {name}: slowest {worst:.3f} s >= 1 s")
    if not out["import_restores_state"]:
        problems.append("R1.53 import did not restore the exported state")
    out["problems"] = problems
    out["ok"] = not problems
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({"ok": out["ok"], "build": out["build"], "open_exposures": out["state"]["open_exposures"],
                      "export_bytes": out["export_bytes"],
                      "timings": {k: v["max_s"] for k, v in out["timings"].items()}, "problems": problems}))
    return 0 if out["ok"] else 1


def wait_healthy(base: str, budget_s: float) -> float:
    started = time.monotonic()
    while time.monotonic() - started < budget_s:
        try:
            if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                return time.monotonic() - started
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"/health not 200 within {budget_s} s")


def sigkill_restart(work: str, base: str) -> float:
    """Ask the host to SIGKILL and start the service; seconds until it is healthy again."""
    with open(os.path.join(work, "kill-now"), "w", encoding="utf-8") as fh:
        fh.write("1")
    deadline = time.monotonic() + 120
    while not os.path.exists(os.path.join(work, "restarted")):
        if time.monotonic() > deadline:
            raise RuntimeError("host did not restart the service")
        time.sleep(0.05)
    return wait_healthy(base, 90)


def plans_mode(args) -> int:
    """F3-1: plan latency at about 40k open exposures, right after a SIGKILL restart."""
    builder = Builder(args.base, args.seed, wide=True)
    ops = {"Authorization": "Bearer tok-ops"}
    out = {"mode": "plans", "state": {"teams": TEAMS, "deployments": DEPLOYMENTS,
                                      "releases": PACKAGES * RELEASES_PER_PACKAGE, "advisories": ADVISORIES,
                                      "packages_per_deployment": PACKAGES_PER_DEPLOYMENT, "plans": DAYS,
                                      "slots_cycle": [12, 36, 1000], "scanned_back_per_day": 40}}
    started = time.monotonic()
    builder.build_base()
    out["build_s"] = round(time.monotonic() - started, 1)
    out["state"]["open_exposures_before_kill"] = httpx.get(f"{args.base}/summary", headers=ops).json()["open_exposures"]
    out["restart_to_healthy_s"] = round(sigkill_restart(os.path.dirname(args.out), args.base), 3)
    builder.local = threading.local()                  # fresh connections to the restarted process

    plans, reads_slowest, read_statuses = [], 0.0, set()
    for day in range(DAYS):
        body = {"day": day, "slots": (12, 36, 1000)[day % 3]}
        plan = lambda: builder.post("/plans", "tok-ops", body, 201)["plan"]  # noqa: E731
        burst = day % 4 == 0                           # rotates over all three slot sizes
        if burst:
            seconds, result, statuses, slowest = with_burst(args.base, plan)
            reads_slowest = max(reads_slowest, slowest)
            read_statuses.update(statuses)
        else:
            seconds, result = timed(plan)
        ups = result["upgrades"]
        carried = builder.rng.sample(ups, min(40, len(ups)))
        moved = {}
        for up in carried:
            moved.setdefault(up["deployment_id"], {})[up["package"]] = up["version"]
        for deployment_id, packages in moved.items():
            builder.running[deployment_id].update(packages)
        builder.parallel(lambda d: builder.scan(d, day), sorted(moved))
        plans.append({"day": day, "slots": body["slots"], "s": round(seconds, 3), "upgrades": len(ups),
                      "burst": burst})

    times = [p["s"] for p in plans]
    worst = max(plans, key=lambda p: p["s"])
    out["state"]["open_exposures_at_end"] = httpx.get(f"{args.base}/summary", headers=ops).json()["open_exposures"]
    out["plans"] = {
        "max_s": worst["s"], "max_at": {k: worst[k] for k in ("day", "slots", "upgrades", "burst")},
        "mean_s": round(statistics.mean(times), 3), "p95_s": round(sorted(times)[int(0.95 * len(times))], 3),
        "first_after_restart_s": plans[0]["s"],
        "max_by_slots": {str(n): max(p["s"] for p in plans if p["slots"] == n) for n in (12, 36, 1000)},
        "max_with_burst_s": max(p["s"] for p in plans if p["burst"]),
        "max_without_burst_s": max(p["s"] for p in plans if not p["burst"]),
    }
    out["reads"] = {"slowest_s": round(reads_slowest, 3), "statuses": sorted(read_statuses),
                    "bursts": sum(p["burst"] for p in plans)}
    out["all_plans"] = plans
    problems = []
    if worst["s"] >= LIMITS["read"]:
        problems.append(f"R1.16 POST /plans day {worst['day']} slots {worst['slots']}: {worst['s']} s >= 1 s")
    if reads_slowest >= LIMITS["read"]:
        problems.append(f"R1.16 read during a plan: {reads_slowest:.3f} s >= 1 s")
    if read_statuses - {"200"}:
        problems.append(f"reads during plans answered {sorted(read_statuses)}")
    out["problems"] = problems
    out["ok"] = not problems
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps({"ok": out["ok"], "state": out["state"], "restart_to_healthy_s": out["restart_to_healthy_s"],
                      "plans": out["plans"], "reads": out["reads"], "problems": problems}))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
