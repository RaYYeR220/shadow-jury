"""Decision time on world_4 states: plays a quarter with the candidate and, on every plan
request, also times the reference (and the candidate again) on the same state. Prints the
slowest days. Usage: python time4.py --family large --seed 1 [--slots-scale 1]"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab4 as lab3  # noqa: E402

world_3 = lab3.world_4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", default="large")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--no-gc", action="store_true", help="collect garbage outside the timed plans")
    ap.add_argument("--dump", default="", help="days whose plan inputs to pickle to .bg/")
    a = ap.parse_args()
    planner = __import__("app.planner", fromlist=["make_plan"])
    planner.set_order(lab3.order)
    times = []

    def decide(day, slots, fake):
        kw = dict(deployments=fake.deployments, releases=fake.releases(),
                  advisories=fake.advisories, open_exposures=fake.open_rows(day),
                  frozen=fake.frozen(day), requires=fake.requires, planned=fake.planned)
        if str(day) in a.dump.split(","):
            import pickle  # pylint: disable=import-outside-toplevel
            Path(f".bg/state-{a.family}-{a.seed}-{day}.pkl").write_bytes(
                pickle.dumps((day, slots, kw)))
        row = {"day": day, "slots": slots,
               "open": sum(len(v) for v in fake.open.values())}
        for pol in ("reference", "candidate"):
            if a.no_gc:
                gc.disable()
            t = time.perf_counter()
            out = planner.make_plan(day, slots, policy=pol, **kw)
            row[pol] = time.perf_counter() - t
            gc.enable()
        times.append(row)
        return out

    q = world_3.make_quarter(a.seed, **lab3.FAMILIES[a.family])
    fake = lab3.Fake(decide)
    w = lab3.Quiet(json.loads(json.dumps(q)), fake)
    w.play()
    for pol in ("reference", "candidate"):
        ts = sorted(r[pol] for r in times)
        print(f"{pol}: plans {len(ts)} median {ts[len(ts)//2]*1000:.0f}ms "
              f"p95 {ts[int(len(ts)*0.95)]*1000:.0f}ms max {ts[-1]*1000:.0f}ms")
        for r in sorted(times, key=lambda r: -r[pol])[:a.top]:
            print(f"  day {r['day']:3} slots {r['slots']:3} open {r['open']:6} "
                  f"reference {r['reference']*1000:.0f}ms candidate {r['candidate']*1000:.0f}ms")
    print(f"loss {w.result.loss}")


if __name__ == "__main__":
    main()
