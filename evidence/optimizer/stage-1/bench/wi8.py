"""WI-8 paired runs (in process, world_1.World enforces rules 3/4 and the exposure list):
control = PLANNER=reference, old = candidate 1 policy (lab h7new_g2, identical to planner.py at
3139018), new = stage-1/app/planner.py candidate. Writes rows/wi8/<family>-{old,new}.jsonl.

    python wi8.py <family> <seeds>
"""
import json, sys, time
from pathlib import Path
import lab, world_1, lab_product, policy as P

fam, seeds = sys.argv[1], lab.seeds(sys.argv[2])
size = world_1.largest() if fam == "large" else ({} if fam == "default" else lab.FAMILIES[fam])
out = Path("rows/wi8"); out.mkdir(parents=True, exist_ok=True)
arms = {"control": lab_product.adapter("reference"), "old": P.POLICIES["h7new_g2"],
        "new": lab_product.adapter("candidate")}
for seed in seeds:
    q = world_1.make_quarter(seed, **size) if size else world_1.make_quarter(seed)
    if "days" in size:
        pass
    res = {}
    for name, dec in arms.items():
        times = []
        def timed(view, dec=dec):
            t = time.perf_counter(); r = dec(view); times.append(time.perf_counter() - t); return r
        f = lab.Fake(timed); w = world_1.World(json.loads(json.dumps(q)), f); w.play()
        res[name] = (w.result.loss, max(times))
    for arm in ("old", "new"):
        with open(out / f"{fam}-{arm}.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"scenario": f"seed-{seed}", "group": fam, "control": res["control"][0],
                                 "candidate": res[arm][0], "broken": None,
                                 "slowest_s": round(res[arm][1], 4)}) + "\n")
    c = res["control"][0]
    print(fam, seed, "control", c, "old %.1f" % (100 * (c - res["old"][0]) / c),
          "new %.1f" % (100 * (c - res["new"][0]) / c), "new max plan %.1fms" % (1000 * res["new"][1]), flush=True)
