"""WI-11 A/B in one process: the WI-8 planner (copied to app/planner_old_tmp.py for the run) vs
the rewritten one, at the 42k-exposure state of vol42k.py, interleaved so host load hits both
alike. Wall times; min and median of the rounds."""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(0, str(ROOT / "stage-1"))
import vol42k
from app import planner, planner_old_tmp as old
d,r,a,e=vol42k.build(1)
view = {}
for x in e: view.setdefault(x["deployment_id"], {})[x["advisory_id"]] = x
cases = [("old list", lambda day, sl, pol: old.make_plan(day, sl, policy=pol, deployments=d, releases=r, advisories=a, exposures=e)),
         ("new list", lambda day, sl, pol: planner.make_plan(day, sl, policy=pol, deployments=d, releases=r, advisories=a, exposures=e)),
         ("new view", lambda day, sl, pol: planner.make_plan(day, sl, policy=pol, deployments=d, releases=r, advisories=a, open_exposures=view))]
tot = {}
for rnd in range(int(sys.argv[1]) if len(sys.argv) > 1 else 4):
    for day in (21, 25):
        for sl in (36, 1000):
            for pol in ("candidate", "reference"):
                for name, f in cases:
                    c = time.perf_counter(); f(day, sl, pol); dt = time.perf_counter() - c
                    tot.setdefault((name, pol, sl), []).append(dt)
for k, v in sorted(tot.items()):
    v.sort(); print(k, "min %.1f  median %.1f ms" % (1000*v[0], 1000*v[len(v)//2]))
