"""At full volume: play a largest quarter without restarts, then time export, import, reset and
a SIGKILL restart that must replay the whole journal.  usage: volume.py <base_url> <container> <seed>"""
import subprocess
import sys
import time

import httpx

sys.path.insert(0, "C:/ws/instruments")
import world_1  # noqa: E402

base, container, seed = sys.argv[1], sys.argv[2], int(sys.argv[3])
quarter = world_1.make_quarter(seed, **world_1.largest())
world = world_1.World(quarter, world_1.Http(base))
world.play()
http = httpx.Client(base_url=base, timeout=10)


def timed(what, call):
    started = time.monotonic()
    resp = call()
    print(f"{what}: {resp.status_code} in {time.monotonic() - started:.2f}s")
    return resp


doc = timed("export", lambda: http.get("/_test/export")).content
print(f"export size {len(doc) / 1e6:.1f} MB")
timed("import", lambda: http.post("/_test/import", content=doc))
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
print(f"healthy after SIGKILL in {time.monotonic() - started:.2f}s")
print("state kept:", httpx.get(f"{base}/_test/export", timeout=10).content == doc)
# kill again so the journal written since the import is replayed, not a fresh snapshot
timed("reset", lambda: http.post("/_test/reset", json=quarter["reset"]))
