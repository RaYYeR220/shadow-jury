"""Run inproc_profile with gc callbacks: log every collection longer than 20 ms."""
import gc, sys, time
import inproc_profile as ip
PAUSES = []
_start = {}
def cb(phase, info):
    if phase == "start":
        _start["t"] = time.perf_counter()
    else:
        d = time.perf_counter() - _start["t"]
        if d > 0.02:
            PAUSES.append((round(d * 1000, 1), info["generation"], info["collected"]))
gc.callbacks.append(cb)
ip.main()
print("gc pauses > 20 ms:", len(PAUSES), sorted(PAUSES, reverse=True)[:10])
print("gc thresholds", gc.get_threshold(), "counts", gc.get_count(), "objects", len(gc.get_objects()))
