"""Which requests are slowest: play quarters against the candidate image and log every
request slower than a threshold (method, path, status, seconds, day), plus a per-route profile.

    python slowest.py --group default --seeds 1005 [--repeat 2] --out runs/slowest.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, "C:/ws/instruments")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import world_1  # noqa: E402
import bench  # noqa: E402

LOG: list = []


def patch():
    original = world_1.Http._timed

    def timed(self, method, path, **kwargs):
        started = time.monotonic()
        resp = original(self, method, path, **kwargs)
        LOG.append((time.monotonic() - started, method, path, resp.status_code,
                    (kwargs.get("json") or {}).get("day"), time.time()))
        return resp
    world_1.Http._timed = timed


def route(path):
    return re.sub(r"/deployments/[^/]+", "/deployments/{id}",
                  re.sub(r"/advisories/[^/?]+", "/advisories/{id}", path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="default")
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--threshold", type=float, default=0.1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-build", action="store_true")
    a = ap.parse_args()
    patch()
    if not a.no_build:
        bench.sh("docker", "build", "-q", "-t", bench.IMAGE, str(bench.ROOT / "stage-1"))
    url = bench.start("candidate")
    try:
        for seed in bench.seeds(a.seeds):
            for rep in range(a.repeat):
                LOG.clear()
                loss, broken, slowest, calls = bench.play(url, bench.quarter(seed, a.group))
                prof = defaultdict(list)
                for s, m, p, st, d, _ in LOG:
                    prof[f"{m} {route(p)}"].append(s)
                slow = sorted(LOG, reverse=True)[:8]
                row = {"seed": seed, "group": a.group, "rep": rep, "loss": loss, "broken": broken,
                       "slowest": round(slowest, 4), "calls": calls,
                       "top": [{"s": round(s, 4), "req": f"{m} {p}", "status": st, "day": d}
                               for s, m, p, st, d, _ in slow],
                       "routes": {k: {"n": len(v), "max": round(max(v), 4),
                                      "p99": round(sorted(v)[int(len(v) * 0.99)], 4),
                                      "mean": round(sum(v) / len(v), 4)}
                                  for k, v in sorted(prof.items())}}
                with open(a.out, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(row) + "\n")
                print(json.dumps({k: row[k] for k in ("seed", "rep", "loss", "slowest", "top")}),
                      flush=True)
                print(json.dumps(row["routes"]), flush=True)
    finally:
        bench.stop("candidate")


if __name__ == "__main__":
    main()
