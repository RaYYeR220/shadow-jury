"""Closed-loop load probe: 50 readers looping for <seconds>, optionally with plans posted.

  loadprobe.py <base> <seconds> <reads: now|past|summary> <plans: 0|1>
"""
from __future__ import annotations

import json
import random
import sys
import threading
import time

import httpx

base, seconds, kind, with_plans = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[4] == "1"
state = json.loads(httpx.get(f"{base}/_test/export", timeout=30).content)["state"]
ops, high, low = state["caller_token"]["ops"], state["highest_day"], state["history_from"]
stop = threading.Event()
lat: list[float] = []
when: list[tuple] = []
begun = time.monotonic()


ready = threading.Barrier(51)


def reader():
    rng = random.Random(threading.get_ident())
    with httpx.Client(base_url=base, timeout=30) as c:
        c.get("/health")                 # connect before the clock starts
        ready.wait()
        while not stop.is_set():
            params = {"limit": "500"} if kind != "summary" else {}
            if kind != "now":
                params["as_of"] = str(rng.randint(low, high))
            path = "/summary" if kind == "summary" else "/exposures"
            started = time.monotonic()
            c.get(path, params=params, headers={"Authorization": f"Bearer {ops}"})
            lat.append(time.monotonic() - started)
            when.append((lat[-1], started - begun, params.get("as_of")))


threads = [threading.Thread(target=reader, daemon=True) for _ in range(50)]
for t in threads:
    t.start()
ready.wait()
begun = time.monotonic()
plans = []
started = time.monotonic()
with httpx.Client(base_url=base, timeout=30) as c:
    day = high
    while time.monotonic() - started < seconds:
        if with_plans:
            day += 1
            t0 = time.monotonic()
            r = c.post("/plans", json={"day": day, "slots": 40},
                       headers={"Authorization": f"Bearer {ops}", "Idempotency-Key": f"lp{day}"})
            assert r.status_code == 201, r.text
            plans.append(time.monotonic() - t0)
        else:
            time.sleep(0.2)
stop.set()
for t in threads:
    t.join()
lat.sort()
when.sort(reverse=True)
print("slowest (latency, started at, as_of):", [(round(a, 3), round(b, 2), c) for a, b, c in when[:6]])
print(f"{kind} reads x50 closed loop{' + plans' if with_plans else ''}: n={len(lat)} "
      f"rate={len(lat) / seconds:.0f}/s p50={lat[len(lat) // 2]:.3f}s p99={lat[int(len(lat) * .99)]:.3f}s "
      f"max={lat[-1]:.3f}s" + (f"; plans n={len(plans)} max={max(plans):.3f}s" if plans else ""))
