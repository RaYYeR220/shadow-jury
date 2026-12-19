"""In-network checks, run inside df-harness-runner on the service's Docker network.

  innet.py play  <base> <seed> <out_dir>   play a largest quarter (no restarts), audit it,
                                           save its export to <out_dir>/before.json
  innet.py burst <base> <n>                <n> mixed requests released together, at full volume
  innet.py watch <base> <out_dir>          poll /health every 10 ms until it goes down and comes
                                           back; print how long it was down
  innet.py save  <base> <out_dir>          save the export to <out_dir>/before.json
  innet.py same  <base> <out_dir>          whether the export equals <out_dir>/before.json

The instruments are mounted at /instruments.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import httpx

sys.path.insert(0, "/instruments")


def play(base: str, seed: int, out: Path) -> None:
    import world_1  # pylint: disable=import-outside-toplevel
    quarter = world_1.make_quarter(seed, **world_1.largest())
    service = world_1.Http(base)
    started = time.monotonic()
    world = world_1.World(quarter, service)
    world.play()
    world_1.audit(world)
    print(f"played seed={seed} largest: loss={world.result.loss} days={world.result.days} "
          f"calls={service.calls} slowest={service.slowest:.3f}s wall={time.monotonic() - started:.0f}s")
    doc = httpx.get(f"{base}/_test/export", timeout=10).content
    (out / "before.json").write_bytes(doc)
    state = json.loads(doc)["state"]
    print(f"export {len(doc) / 1e6:.1f} MB, open exposures {len(state['open'])}, "
          f"day {state['highest_day']}")


def burst(base: str, n: int) -> None:
    state = httpx.get(f"{base}/_test/export", timeout=10).json()["state"]
    ops, feed, day = state["caller_token"]["ops"], state["caller_token"]["feed"], state["highest_day"]
    reads = [("/exposures", {"limit": "500"}), ("/summary", {}), ("/deployments/d150", {}),
             ("/exposures", {"limit": "500", "after": "d150/A0001"})]
    barrier = threading.Barrier(n)
    results: list = [None] * n

    def one(i: int) -> None:
        with httpx.Client(base_url=base, timeout=5) as client:
            client.get("/health")                        # connect before the barrier
            barrier.wait()
            started = time.monotonic()
            if i % 5 == 3:
                resp = client.post("/releases", json={"package": f"burst{i}", "version": "1.0.0",
                                                      "day": day},
                                   headers={"Authorization": f"Bearer {feed}",
                                            "Idempotency-Key": f"burst-{i}-{time.time()}"})
            else:
                path, params = reads[i % 5 if i % 5 < 3 else 3]
                resp = client.get(path, params=params, headers={"Authorization": f"Bearer {ops}"})
            results[i] = (resp.status_code, time.monotonic() - started)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    statuses: dict = {}
    for status, _ in results:
        statuses[status] = statuses.get(status, 0) + 1
    times = sorted(t for _, t in results)
    print(f"burst n={n} statuses={statuses} p50={times[n // 2] * 1000:.0f}ms "
          f"p95={times[int(n * 0.95) - 1] * 1000:.0f}ms max={times[-1] * 1000:.0f}ms")


def watch(base: str, out: Path) -> None:
    def up() -> bool:
        try:
            return httpx.get(f"{base}/health", timeout=0.5).status_code == 200
        except httpx.HTTPError:
            return False

    (out / "watching").write_text("1")
    while up():
        time.sleep(0.01)
    down = time.monotonic()
    while not up():
        time.sleep(0.01)
    print(f"health down for {time.monotonic() - down:.2f}s (kill + docker start + recovery)")


def save(base: str, out: Path) -> None:
    (out / "before.json").write_bytes(httpx.get(f"{base}/_test/export", timeout=10).content)


def same(base: str, out: Path) -> None:
    after = httpx.get(f"{base}/_test/export", timeout=10).content
    print("state after restart identical to before kill:", after == (out / "before.json").read_bytes())


if __name__ == "__main__":
    command, url = sys.argv[1], sys.argv[2]
    if command == "play":
        play(url, int(sys.argv[3]), Path(sys.argv[4]))
    elif command == "burst":
        burst(url, int(sys.argv[3]))
    elif command == "save":
        save(url, Path(sys.argv[3]))
    elif command == "watch":
        watch(url, Path(sys.argv[3]))
    else:
        same(url, Path(sys.argv[3]))
