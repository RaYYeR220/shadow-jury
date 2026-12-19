"""Kill the container with SIGKILL mid-quarter, restart it, check nothing answered was lost,
then finish the quarter and audit.  usage: crash.py <base_url> <container> <seed> <kill_day>"""
import subprocess
import sys
import time

import httpx

sys.path.insert(0, "C:/ws/instruments")
import world_1  # noqa: E402

base, container, seed, kill_day = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
quarter = world_1.make_quarter(seed, **world_1.largest())
service = world_1.Http(base)
world = world_1.World(quarter, service)
while world.day < kill_day:
    world.step()
before = httpx.get(f"{base}/_test/export", timeout=10).json()
subprocess.run(["docker", "kill", "-s", "KILL", container], check=True, capture_output=True)
subprocess.run(["docker", "start", container], check=True, capture_output=True)
started = time.monotonic()
while True:
    try:
        if httpx.get(f"{base}/health", timeout=1).status_code == 200:
            break
    except httpx.HTTPError:
        pass
    time.sleep(0.05)
healthy = time.monotonic() - started
after = httpx.get(f"{base}/_test/export", timeout=10).json()
print(f"killed after day {kill_day - 1}; healthy again in {healthy:.2f}s; "
      f"state identical: {before == after}")
service.reconnect()
world.replay_last()
world.play()
world_1.audit(world)
print(f"finished: loss={world.result.loss} calls={service.calls} slowest={service.slowest:.3f}s")
