"""In-network stage-2 checks, run inside df-harness-runner on the service's Docker network.

  innet2.py play <base> <seed> <out_dir>   play a largest world_2 quarter, audit it, save the
                                           export to <out_dir>/before.json
  innet2.py same <base> <out_dir>          whether the export equals <out_dir>/before.json
  innet2.py exposures <base>               time GET /exposures per ecosystem, 50 in flight
  innet2.py transfer <base> <out_dir>      time export (3 times) and an import of before.json

The instruments are mounted at /instruments.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

sys.path.insert(0, "/instruments")


def play(base: str, seed: int, out: Path) -> None:
    import world_2  # pylint: disable=import-outside-toplevel
    quarter = world_2.make_quarter(seed, **world_2.largest())
    service = world_2.Http(base)
    started = time.monotonic()
    world = world_2.World(quarter, service, 2)
    world.play()
    world_2.audit(world)
    print(f"played world_2 seed={seed} largest: loss={world.result.loss} days={world.result.days} "
          f"calls={service.calls} slowest={service.slowest:.3f}s wall={time.monotonic() - started:.0f}s")
    doc = httpx.get(f"{base}/_test/export", timeout=10).content
    (out / "before.json").write_bytes(doc)
    state = json.loads(doc)["state"]
    by = {}
    for e in state["open"]:
        by[e["ecosystem"]] = by.get(e["ecosystem"], 0) + 1
    print(f"export {len(doc) / 1e6:.1f} MB, open {len(state['open'])} {by}, yanks "
          f"{len(state['yanks'])}, freezes {len(state['freezes'])}, day {state['highest_day']}")


def same(base: str, out: Path) -> None:
    now = httpx.get(f"{base}/_test/export", timeout=10).content
    print("export identical to before:", now == (out / "before.json").read_bytes())


def exposures(base: str) -> None:
    ops = json.loads(httpx.get(f"{base}/_test/export", timeout=10).content)["state"][
        "caller_token"]["ops"]
    for eco in ("", "plain", "wren", "heron", "crane"):
        def one(_):
            with httpx.Client(base_url=base, timeout=10) as c:
                started = time.monotonic()
                r = c.get("/exposures", params={"limit": "500", **({"ecosystem": eco} if eco else {})},
                          headers={"Authorization": f"Bearer {ops}"})
                assert r.status_code == 200, r.text
                return time.monotonic() - started, len(r.json()["exposures"])
        with ThreadPoolExecutor(50) as pool:
            got = list(pool.map(one, range(50)))
        print(f"GET /exposures?ecosystem={eco or '<all>'}&limit=500, 50 in flight: "
              f"max {max(t for t, _ in got):.3f}s rows {got[0][1]}")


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
    command = sys.argv[1]
    if command == "play":
        play(sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]))
    elif command == "transfer":
        transfer(sys.argv[2], Path(sys.argv[3]))
    elif command == "same":
        same(sys.argv[2], Path(sys.argv[3]))
    else:
        exposures(sys.argv[2])
