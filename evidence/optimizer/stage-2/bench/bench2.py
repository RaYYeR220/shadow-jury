"""Practice bench, stage 2: play seeded quarters from world_2 against the service image twice,
once started with PLANNER=reference (control arm) and once with PLANNER=candidate, through the
public HTTP interface, under the spec's limits (2 vCPU, 3 GiB, 1 s per request), and write
one row per quarter for factory/tools/paired.py.

    python bench.py --sha <commit> --group default --seeds 1001-1004 --out rows/default-a.jsonl
    python bench.py ... --group large            # the largest quarter inside spec §2
    python bench.py ... --group small

Run it through `bg.py run --lock heavy`. Containers and the image are prefixed `optimizer-`
and are stopped and removed at the end. Ports 18203 (reference) and 18204 (candidate).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, "C:/ws/instruments")
import world_2  # noqa: E402

ROOT = Path(__file__).resolve().parents[4]
IMAGE = "optimizer-exposure2:bench"
ARMS = {"reference": ("optimizer-bench2-ref", 18203), "candidate": ("optimizer-bench2-cand", 18204)}
SIZES = {
    "default": {},
    "large": world_2.largest(),
    "small": {"deployments": 60, "teams": 4, "packages": 30, "advisories": 120, "days": 45},
    "wide": {"deployments": 300, "teams": 20, "packages": 100, "advisories": 200, "days": 90},
}


def sh(*cmd, check=True):
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def start(arm: str) -> str:
    name, port = ARMS[arm]
    sh("docker", "rm", "-f", name, check=False)
    sh("docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
       "-e", f"PORT={port}", "-e", f"PLANNER={arm}", "-p", f"127.0.0.1:{port}:{port}", IMAGE)
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                return url
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{name} not healthy within 60 s")


def stop(arm: str) -> None:
    sh("docker", "rm", "-f", ARMS[arm][0], check=False)


def quarter(seed: int, group: str) -> dict:
    size = SIZES[group]
    if not size:
        return world_2.make_quarter(seed)
    return world_2.make_quarter(seed, deployments=size["deployments"], teams=size["teams"],
                                packages=size["packages"], advisories=size["advisories"],
                                days=size["days"])


def play(url: str, q: dict) -> tuple[int | None, str | None, float, int]:
    service = world_2.Http(url)
    try:
        world = world_2.World(json.loads(json.dumps(q)), service, 2)
        world.play()
        world_2.audit(world)
        return world.result.loss, None, service.slowest, service.calls
    except Exception as error:  # pylint: disable=broad-exception-caught
        return None, f"{type(error).__name__}: {error}"[:300], service.slowest, service.calls
    finally:
        service.close()


def seeds(text: str) -> list[int]:
    out = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--group", choices=sorted(SIZES), default="default")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--no-build", action="store_true")
    a = ap.parse_args()
    if not a.no_build:
        sh("docker", "build", "-q", "-t", IMAGE, str(ROOT / "stage-2"))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    urls = {}
    try:
        for arm in ARMS:
            urls[arm] = start(arm)
        for seed in seeds(a.seeds):
            q = quarter(seed, a.group)
            res = {arm: play(urls[arm], q) for arm in ARMS}
            ref, cand = res["reference"], res["candidate"]
            if ref[0] is None or ref[0] <= 0:
                print(f"seed {seed}: control broke or had no loss: {ref[1]}", flush=True)
                continue
            row = {"scenario": f"seed-{seed}", "group": a.group, "control": ref[0],
                   "candidate": cand[0], "broken": cand[1], "slowest_s": round(cand[2], 4),
                   "control_slowest_s": round(ref[2], 4), "calls": cand[3], "sha": a.sha,
                   "seed": seed}
            with open(out, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(row) + "\n")
            gain = None if cand[0] is None else round(100 * (ref[0] - cand[0]) / ref[0], 2)
            print(f"seed {seed} {a.group}: control={ref[0]} candidate={cand[0]} gain={gain} "
                  f"broken={cand[1]} slowest={cand[2]:.3f}s/{ref[2]:.3f}s", flush=True)
    finally:
        for arm in ARMS:
            stop(arm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
