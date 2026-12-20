"""Stage 2 (WI-15): build a full-volume state with every ecosystem in-network, time plans,
export and import. As stage-1 bigstate.py, with the 100 packages spread over the four
ecosystems (versions written each ecosystem's way) and daily yanks and freezes.

  bigstate2.py build <base> <out_dir>  reset + 20 teams, 300 deployments, 100 packages x 30
                                       releases, 600 advisories (1-10 ranges), every deployment
                                       scanned with 30 packages, 180 daily plans whose upgrades
                                       are scanned back; saves the reset body to <out_dir>
  bigstate.py time <base> <out_dir>    time export (x3), reset, import; check byte-identical
                                       re-export, replay of a recorded key, tamper -> 422
  bigstate.py plans <base> <days>      time POST /plans (slots 12, 36, 1000 in turn) on the
                                       next <days> days, alone and with 50 reads in flight
"""
from __future__ import annotations

import itertools
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

rng = random.Random(20261219)
keys = itertools.count()
PROBE = ("/releases", {"package": "probe", "version": "1.0.0", "day": 180})
ECOSYSTEMS = ("plain", "wren", "heron", "crane")


def version(ecosystem: str, n: int) -> str:
    """The n-th release of a package, written its ecosystem's way."""
    return {"plain": f"1.{n}.0", "wren": f"1.{n}.0", "heron": f"1.{n}",
            "crane": f"1.{n}-1"}[ecosystem]


def post(client, path, token, body, key=None):
    key = key or f"b{next(keys)}"
    resp = client.post(path, json=body, headers={"Authorization": f"Bearer {token}",
                                                  "Idempotency-Key": key})
    if resp.status_code not in (200, 201):
        raise SystemExit(f"{path} {body} -> {resp.status_code} {resp.text[:200]}")
    return resp.json()


def build(base: str, out: Path) -> None:
    teams = [{"team_id": f"t{i:02}", "token": f"team-token-{i}"} for i in range(20)]
    reset = {"teams": teams,
             "deployments": [{"deployment_id": f"d{i:03}", "team_id": f"t{i % 20:02}",
                              "criticality": rng.randint(1, 5),
                              "windows": sorted(rng.sample(range(7), rng.randint(1, 3)))}
                             for i in range(300)],
             "feed_token": "feed-token", "scanner_token": "scanner-token", "ops_token": "ops-token"}
    (out / "reset.json").write_text(json.dumps(reset))
    http = httpx.Client(base_url=base, timeout=30)
    assert http.post("/_test/reset", json=reset).status_code == 204
    packages = [(ECOSYSTEMS[i % 4], f"pkg-{i:03}") for i in range(100)]
    pool = ThreadPoolExecutor(16)

    def each(fn, items):
        def run(chunk):
            with httpx.Client(base_url=base, timeout=30) as c:
                for item in chunk:
                    fn(c, item)
        chunks = [items[i::16] for i in range(16)]
        list(pool.map(run, chunks))

    each(lambda c, pv: post(c, "/releases", "feed-token",
                            {"ecosystem": pv[0][0], "package": pv[0][1],
                             "version": version(pv[0][0], pv[1]), "day": 0}),
         [(p, v) for p in packages for v in range(30)])
    advisories = []
    for i in range(600):
        ranges = []
        eco, name = packages[i % 100]
        for _ in range(rng.randint(1, 10)):
            low = rng.randint(0, 20)
            ranges.append({"introduced": version(eco, low),
                           "fixed": version(eco, low + rng.randint(1, 9))})
        ranges[0] = {"introduced": None, "fixed": version(eco, rng.randint(5, 29))}
        advisories.append({"advisory_id": f"A{i:04}", "ecosystem": eco, "package": name,
                           "ranges": ranges, "severity": rng.randint(0, 100),
                           "likelihood": rng.randint(0, 1000), "day": 0})
    each(lambda c, a: post(c, "/advisories", "feed-token", a), advisories)
    running = {f"d{i:03}": {p: version(p[0], rng.randint(0, 3)) for p in rng.sample(packages, 30)}
               for i in range(300)}

    def scan(c, item):
        d, day = item
        post(c, f"/deployments/{d}/scans", "scanner-token",
             {"day": day, "packages": [{"ecosystem": e, "package": p, "version": v}
                                       for (e, p), v in sorted(running[d].items())]})
    each(scan, [(d, 0) for d in running])
    upgrades_total = 0
    for day in range(1, 181):
        if day % 3 == 0:                                # a yank of a recent release
            eco, name = packages[rng.randrange(100)]
            n = rng.randint(25, 29)
            resp = http.post("/yanks", json={"ecosystem": eco, "package": name,
                                             "version": version(eco, n), "day": day},
                             headers={"Authorization": "Bearer feed-token",
                                      "Idempotency-Key": f"y{day}"})
            assert resp.status_code in (200, 409), resp.text
        if day % 2 == 0:                                # a freeze, starting within four days
            start = day + rng.randint(0, 4)
            post(http, "/freezes", "ops-token", {"deployment_id": f"d{rng.randrange(300):03}",
                                                 "from": start, "until": start + rng.randint(0, 6),
                                                 "day": day})
        plan = post(http, "/plans", "ops-token", {"day": day, "slots": 12})["plan"]
        changed = set()
        for u in plan["upgrades"]:
            if rng.random() < 0.7:                      # partial: some upgrades are carried out
                running[u["deployment_id"]][(u["ecosystem"], u["package"])] = u["version"]
                changed.add(u["deployment_id"])
        upgrades_total += len(plan["upgrades"])
        each(scan, [(d, day) for d in sorted(changed)])
    probe = post(http, PROBE[0], "feed-token", PROBE[1], key="probe-key")
    (out / "probe.json").write_text(json.dumps(probe))
    summary = http.get("/summary", headers={"Authorization": "Bearer ops-token"}).json()
    print(f"built: {upgrades_total} planned upgrades, summary {summary}")


def timed(what, call):
    started = time.monotonic()
    resp = call()
    print(f"{what}: {resp.status_code} in {time.monotonic() - started:.3f}s")
    return resp


def time_it(base: str, out: Path) -> None:
    http = httpx.Client(base_url=base, timeout=30)
    for i in range(3):
        doc = timed(f"export #{i + 1}", lambda: http.get("/_test/export")).content
    print(f"export size {len(doc) / 1e6:.1f} MB")
    reset = json.loads((out / "reset.json").read_text())
    timed("reset", lambda: http.post("/_test/reset", json=reset))
    timed("import", lambda: http.post("/_test/import", content=doc))
    again = timed("re-export", lambda: http.get("/_test/export")).content
    print("re-export byte-identical:", again == doc)
    replay = http.post(PROBE[0], json=PROBE[1], headers={"Authorization": "Bearer feed-token",
                                                         "Idempotency-Key": "probe-key"})
    print("replay of a recorded key after import gives the first answer:", replay.status_code,
          replay.json() == json.loads((out / "probe.json").read_text()))
    tampered = doc.replace(b'"highest_day":180', b'"highest_day":181')
    print("tampered differs:", tampered != doc)
    timed("tampered import", lambda: http.post("/_test/import", content=tampered))
    print("state unchanged after tampered import:", http.get("/_test/export").content == again)
    (out / "before.json").write_bytes(doc)


def plans(base: str, days: str) -> None:
    http = httpx.Client(base_url=base, timeout=30)
    ops = {"Authorization": "Bearer ops-token"}
    start = http.get("/summary", headers=ops).json()["day"] + 1
    alone, loaded, first = [], [], None
    for day in range(start, start + int(days)):
        busy = day % 2 == 0
        stop = False

        def reader():
            with httpx.Client(base_url=base, timeout=30) as c:
                while not stop:
                    c.get("/exposures", params={"limit": "500"}, headers=ops)
        pool = ThreadPoolExecutor(50) if busy else None
        if busy:
            for _ in range(50):
                pool.submit(reader)
            time.sleep(0.5)
        started = time.monotonic()
        resp = http.post("/plans", json={"day": day, "slots": (12, 36, 1000)[day % 3]},
                         headers={**ops, "Idempotency-Key": f"plan-{day}"})
        took = time.monotonic() - started
        first = took if first is None else first
        stop = True
        if pool:
            pool.shutdown()
        assert resp.status_code == 201, resp.text
        (loaded if busy else alone).append(took)
    print(f"first plan after start {first:.3f}s; POST /plans alone: max {max(alone):.3f}s mean {sum(alone) / len(alone):.3f}s "
          f"({len(alone)} days); with 50 reads in flight: max {max(loaded):.3f}s "
          f"mean {sum(loaded) / len(loaded):.3f}s ({len(loaded)} days)")


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "plans":
        plans(sys.argv[2], sys.argv[3])
    else:
        {"build": build, "time": time_it}[command](sys.argv[2], Path(sys.argv[3]))
