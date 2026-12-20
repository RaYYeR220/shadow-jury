"""WI-11: the rewritten planner must play whole quarters exactly as the WI-8 planner did.
Replays practice quarters in process with both policies and compares the losses with the
WI-8 rows (rows/wi8/<family>-new.jsonl: candidate, control = reference)."""
import json, sys
import lab, world_1, lab_product
fails = 0
for fam, seeds in (("small", "441-446"), ("default", "601-603"), ("large", "701")):
    size = world_1.largest() if fam == "large" else ({} if fam == "default" else lab.FAMILIES[fam])
    want = {json.loads(l)["scenario"]: json.loads(l) for l in open(f"rows/wi8/{fam}-new.jsonl")}
    for seed in lab.seeds(seeds):
        q = world_1.make_quarter(seed, **size) if size else world_1.make_quarter(seed)
        got = {}
        for pol in ("reference", "candidate"):
            f = lab.Fake(lab_product.adapter(pol)); w = world_1.World(json.loads(json.dumps(q)), f); w.play()
            got[pol] = w.result.loss
        row = want[f"seed-{seed}"]
        ok = got["reference"] == row["control"] and got["candidate"] == row["candidate"]
        fails += not ok
        print(fam, seed, "reference", got["reference"], row["control"], "candidate", got["candidate"], row["candidate"], "SAME" if ok else "DIFF", flush=True)
print("quarters differing:", fails)
