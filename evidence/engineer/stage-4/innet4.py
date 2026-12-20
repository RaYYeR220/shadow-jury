"""In-network stage-4 checks, run inside df-harness-runner on the service's Docker network.

  innet4.py play <base> <seed> <profile> <out_dir>  play a largest world_4 quarter of
                                                   <profile>, audit it (reads of the past
                                                   included), save the export to before.json
  innet4.py same <base> <out_dir>                  whether the export equals before.json
  innet4.py reads <base>                           time GET /exposures, /summary and
                                                   /deployments with as_of, 50 in flight
  innet4.py plans <base> <slots> <out_dir>         time POST /plans with 50 reads in flight
  innet4.py burst <base> <slots> <out_dir>         time POST /plans with a burst of reads
  innet4.py transfer <base> <out_dir>              time export (3 times) and an import

The instruments are mounted at /instruments.
"""
from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

sys.path.insert(0, "/instruments")


def play(base: str, seed: int, profile: str, out: Path) -> None:
    import world_4  # pylint: disable=import-outside-toplevel
    size = world_4.largest(profile)
    if os.environ.get("INNET4_SMALL"):                 # a smoke test of this harness
        size = {}
    quarter = world_4.make_quarter(seed, **size, profile=profile)
    service = world_4.Http(base)
    plans: list[float] = []
    timed = service._timed  # pylint: disable=protected-access

    def watch(method, path, **kwargs):
        started = time.monotonic()
        try:
            return timed(method, path, **kwargs)
        finally:
            if path == "/plans":
                plans.append(time.monotonic() - started)
    service._timed = watch  # pylint: disable=protected-access
    started = time.monotonic()
    world = world_4.World(quarter, service, 4)
    world.play()
    played = time.monotonic() - started
    world_4.audit(world)
    print(f"audit (rules, reads of the past) passed in {time.monotonic() - started - played:.0f}s")
    print(f"played world_4 seed={seed} {profile} largest: loss={world.result.loss} "
          f"days={world.result.days} calls={service.calls} slowest={service.slowest:.3f}s "
          f"plans={len(plans)} slowest plan={max(plans):.3f}s play {played:.0f}s")
    checked_plans(world, base, plans)
    doc = httpx.get(f"{base}/_test/export", timeout=10).content
    (out / "before.json").write_bytes(doc)
    state = json.loads(doc)["state"]
    still = sum(e["closed_day"] is None for e in state["exposures"])
    print(f"export {len(doc) / 1e6:.1f} MB, intervals {len(state['exposures'])}, open {still}, "
          f"releases {len(state['releases'])} with requires "
          f"{sum(bool(r[4]) for r in state['releases'])}, day {state['highest_day']}")


def checked_plans(world, base: str, timed: list) -> None:
    """After the quarter: five plans each at 40, 400 and 1000 slots, each with a burst of 49
    as_of reads in flight, made by the world itself (`World.plan`), which holds every plan
    to rules 3 and 4 (`closing` over every unaccepted open exposure with the slots left).
    Nothing is carried out (the days are past the quarter's). `timed` collects the time of
    each POST /plans."""
    import world_4  # pylint: disable=import-outside-toplevel
    world.carried = lambda upgrade: False
    ops, state = _ops(base)
    low, high = state["history_from"], state["highest_day"]
    clients = [httpx.Client(base_url=base, timeout=30) for _ in range(49)]
    for c in clients:
        c.get("/health")
    rng = random.Random(9)
    with ThreadPoolExecutor(50) as pool:
        for slots in (40, 400, 1000):
            times, worst, verdicts = [], 0.0, []
            for _ in range(5):
                world.day = max(world.day, high) + 1

                def plan(slots=slots):
                    try:
                        world.plan(slots)
                        verdict = "ok"
                    except world_4.WorldError as error:
                        verdict = f"BROKEN: {error}"
                    return timed[-1], verdict

                def read(c):
                    started = time.monotonic()
                    r = c.get("/exposures", params={"limit": "500",
                                                    "as_of": str(rng.randint(low, high))},
                              headers={"Authorization": f"Bearer {ops}"})
                    assert r.status_code == 200, r.text
                    return time.monotonic() - started
                planned = pool.submit(plan)
                time.sleep(0.02)
                worst = max([worst, *pool.map(read, clients)])
                seconds, verdict = planned.result()
                times.append(seconds)
                verdicts.append(f"day {world.day}: {verdict}")
            print(f"world.plan slots={slots}, burst of 49 reads: plans max {max(times):.3f}s, "
                  f"reads max {worst:.3f}s; rules 3+4: "
                  + ("all 5 ok" if all(v.endswith(": ok") for v in verdicts)
                     else "; ".join(verdicts)))
    for c in clients:
        c.close()


def same(base: str, out: Path) -> None:
    now = httpx.get(f"{base}/_test/export", timeout=10).content
    print("export identical to before:", now == (out / "before.json").read_bytes())


def _ops(base: str) -> tuple[str, dict]:
    state = json.loads(httpx.get(f"{base}/_test/export", timeout=10).content)["state"]
    return state["caller_token"]["ops"], state


def _burst(base: str, ops: str, requests: list) -> float:
    def one(request):
        path, params = request
        with httpx.Client(base_url=base, timeout=10) as c:
            started = time.monotonic()
            r = c.get(path, params=params, headers={"Authorization": f"Bearer {ops}"})
            assert r.status_code == 200, (path, params, r.text)
            return time.monotonic() - started
    with ThreadPoolExecutor(50) as pool:
        return max(pool.map(one, requests))


def reads(base: str) -> None:
    ops, state = _ops(base)
    high, low, known_from = state["highest_day"], state["history_from"], state["known_from"]
    rng = random.Random(7)
    deployments = [row["deployment_id"] for row in state["deployments"]]
    for name, make in (
            ("/exposures?limit=500&as_of=D", lambda d: ("/exposures", {"limit": "500", "as_of": str(d)})),
            ("/summary?as_of=D", lambda d: ("/summary", {"as_of": str(d)})),
            ("/deployments/X?as_of=D", lambda d: (f"/deployments/{rng.choice(deployments)}",
                                                  {"as_of": str(d)})),
            ("/exposures?limit=500&as_of=D&known=K", lambda d: ("/exposures", {
                "limit": "500", "as_of": str(d), "known": str(rng.randint(max(d, known_from),
                                                                          high))})),
            ("/summary?as_of=D&known=K", lambda d: ("/summary", {
                "as_of": str(d), "known": str(rng.randint(max(d, known_from), high))}))):
        days = [rng.randint(low, high) for _ in range(50)]
        first = _burst(base, ops, [make(d) for d in days])
        again = _burst(base, ops, [make(d) for d in days])
        print(f"GET {name}, 50 in flight, random days: max {first:.3f}s, again {again:.3f}s")


def plans(base: str, slots: int, out: Path) -> None:
    """Plans for the next five days while 50 readers loop over as_of reads (the server is
    saturated: a worst case); saves the export after."""
    ops, state = _ops(base)
    day = state["highest_day"]
    stop = threading.Event()
    worst = [0.0]

    ready = threading.Barrier(51)

    def reader():
        rng = random.Random(threading.get_ident())
        with httpx.Client(base_url=base, timeout=10) as c:
            c.get("/health")                 # connect before the clock starts
            ready.wait()
            while not stop.is_set():
                started = time.monotonic()
                c.get("/exposures", params={"limit": "500", "as_of": str(rng.randint(
                    state["history_from"], day))}, headers={"Authorization": f"Bearer {ops}"})
                worst[0] = max(worst[0], time.monotonic() - started)
    threads = [threading.Thread(target=reader, daemon=True) for _ in range(50)]
    for t in threads:
        t.start()
    ready.wait()
    times, count = [], 0
    try:
        with httpx.Client(base_url=base, timeout=10) as c:
            for i in range(1, 6):
                started = time.monotonic()
                r = c.post("/plans", json={"day": day + i, "slots": slots},
                           headers={"Authorization": f"Bearer {ops}",
                                    "Idempotency-Key": f"plan-{day + i}"})
                times.append(time.monotonic() - started)
                assert r.status_code == 201, r.text
                count = max(count, len(r.json()["plan"]["upgrades"]))
    finally:
        stop.set()
        for t in threads:
            t.join()
    print(f"POST /plans slots={slots} days {day + 1}-{day + 5} with 50 as_of reads in flight: "
          f"max {max(times):.3f}s (up to {count} upgrades); slowest read {worst[0]:.3f}s")
    (out / "before.json").write_bytes(httpx.get(f"{base}/_test/export", timeout=10).content)


def burst(base: str, slots: int, out: Path) -> None:
    """Five plans, each with a burst of 50 as_of reads sent while it is in flight (clients
    connected beforehand); saves the export after."""
    ops, state = _ops(base)
    day, low = state["highest_day"], state["history_from"]
    headers = {"Authorization": f"Bearer {ops}"}
    clients = [httpx.Client(base_url=base, timeout=30) for _ in range(50)]
    for c in clients:
        c.get("/health")
    rng = random.Random(5)
    plan_times, read_times = [], []
    with ThreadPoolExecutor(51) as pool:
        for i in range(1, 6):
            def post(i=i):
                started = time.monotonic()
                r = clients[0].post("/plans", json={"day": day + i, "slots": slots},
                                    headers={**headers, "Idempotency-Key": f"burst-{day + i}"})
                assert r.status_code == 201, r.text
                return time.monotonic() - started

            def read(c):
                started = time.monotonic()
                r = c.get("/exposures", params={"limit": "500", "as_of": str(rng.randint(low, day))},
                          headers=headers)
                assert r.status_code == 200, r.text
                return time.monotonic() - started
            planned = pool.submit(post)
            time.sleep(0.02)
            reads = list(pool.map(read, clients[1:]))
            plan_times.append(planned.result())
            read_times.append(max(reads))
    for c in clients:
        c.close()
    print(f"POST /plans slots={slots} days {day + 1}-{day + 5}, each with a burst of 49 as_of "
          f"reads in flight: plans max {max(plan_times):.3f}s; reads max {max(read_times):.3f}s")
    (out / "before.json").write_bytes(httpx.get(f"{base}/_test/export", timeout=30).content)


def transfer(base: str, out: Path) -> None:
    doc = (out / "before.json").read_bytes()
    with httpx.Client(base_url=base, timeout=30) as c:
        for i in range(3):
            started = time.monotonic()
            got = c.get("/_test/export").content
            print(f"export {i + 1}: {time.monotonic() - started:.3f}s {len(got) / 1e6:.1f} MB")
        started = time.monotonic()
        r = c.post("/_test/import", content=doc)
        print(f"import: {r.status_code} {time.monotonic() - started:.3f}s; re-export identical:",
              c.get("/_test/export").content == doc)


if __name__ == "__main__":
    command, args = sys.argv[1], sys.argv[2:]
    if command == "play":
        play(args[0], int(args[1]), args[2], Path(args[3]))
    elif command == "same":
        same(args[0], Path(args[1]))
    elif command == "reads":
        reads(args[0])
    elif command == "plans":
        plans(args[0], int(args[1]), Path(args[2]))
    elif command == "burst":
        burst(args[0], int(args[1]), Path(args[2]))
    else:
        transfer(args[0], Path(args[1]))
