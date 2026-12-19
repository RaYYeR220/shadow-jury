"""Time only app.planner.make_plan (no input conversion) at the largest volume of spec §2."""
import sys, time
import lab, world_1, lab_product
from app import planner
seed = int(sys.argv[1])
q = world_1.make_quarter(seed, **world_1.largest())
import gc, os
NOGC = os.environ.get("NOGC") == "1"
REPEAT = int(os.environ.get("REPEAT", "1"))
real = planner.make_plan
for pol in ("reference", "candidate"):
    times = []
    def timed(*a, **k):
        if NOGC: gc.disable()
        runs = []
        for _ in range(REPEAT):      # make_plan is pure: the fastest of REPEAT runs is its
            t = time.perf_counter()  # compute time with host noise removed
            out = real(*a, **k)
            runs.append(time.perf_counter() - t)
        times.append(min(runs))
        if NOGC: gc.enable()
        return out
    planner.make_plan = timed
    f = lab.Fake(lab_product.adapter(pol)); w = world_1.World(q, f); w.play()
    planner.make_plan = real
    times.sort()
    print(f"seed {seed} {pol} loss {w.result.loss} plans {len(times)} median {1000*times[len(times)//2]:.1f}ms "
          f"p95 {1000*times[int(len(times)*0.95)]:.1f}ms max {1000*times[-1]:.1f}ms")
