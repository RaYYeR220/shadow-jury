"""Decision time of the product planner at the largest volume of spec §2 (in process)."""
import sys, time
import lab, world_1, lab_product
from app import planner
seed = int(sys.argv[1])
s = world_1.largest()
q = world_1.make_quarter(seed, deployments=s["deployments"], teams=s["teams"], packages=s["packages"],
                         advisories=s["advisories"], days=s["days"])
for pol in ("reference", "candidate"):
    inner = lab_product.adapter(pol)
    times = []
    def timed(view):
        t = time.perf_counter(); out = inner(view); times.append(time.perf_counter() - t); return out
    f = lab.Fake(timed); w = world_1.World(q, f); w.play()
    times.sort()
    print(pol, "loss", w.result.loss, "plans", len(times), "median %.1fms p95 %.1fms max %.1fms open_max %d" % (
        1000*times[len(times)//2], 1000*times[int(len(times)*0.95)], 1000*times[-1], 0))
