"""Check that the product planner (stage-1/app/planner.py) plays a quarter like the lab policy."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "stage-1"))
import lab, world_1  # noqa: E402
from app import planner  # noqa: E402

def adapter(policy):
    def decide(view):
        deps = {d: {"criticality": r["criticality"], "windows": r["windows"],
                    "packages": {p: lab.vs(v) for p, v in r["packages"].items()}}
                for d, r in view.deployments.items()}
        rel = {p: [lab.vs(v) for v in vs] for p, vs in view.releases.items()}
        advs = {a: {"package": r["package"], "severity": r["severity"], "likelihood": r["likelihood"],
                    "exploited_day": r["exploited_day"], "published_day": 0,
                    "ranges": [{"introduced": None if i is None else lab.vs(i),
                                "fixed": None if f is None else lab.vs(f)} for i, f in r["ranges"]]}
                for a, r in view.advisories.items()}
        exps = [{"deployment_id": d, "advisory_id": a, "package": e["package"],
                 "version": lab.vs(view.deployments[d]["packages"][e["package"]]),
                 "opened_day": e["opened_day"], "fix_by": e["fix_by"]}
                for (d, a), e in sorted(view.open.items())]
        out = planner.make_plan(view.day, view.slots, policy=policy, deployments=deps,
                                releases=rel, advisories=advs, exposures=exps)
        return [(u["deployment_id"], u["package"], lab.vt(u["version"])) for u in out]
    return decide

if __name__ == "__main__":
  for seed in map(int, sys.argv[1:]):
    q = world_1.make_quarter(seed)
    res = []
    for pol in ("reference", "candidate"):
        f = lab.Fake(adapter(pol)); w = world_1.World(q, f); w.play(); res.append(w.result.loss)
    print(seed, res)
