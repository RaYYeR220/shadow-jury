"""make_plan at the gate's full-volume shape (F3-1): 300 deployments x 30 packages (all
scanned), 100 packages x 30 releases, 600 advisories with 1-10 wide ranges, ~42k open
exposures. Times both policies at slots 12/36/1000 on each weekday and writes the plans so
two versions of the planner can be compared for identical decisions.

    python vol42k.py --out plans.json [--repeat 3] [--seed 1]
"""
import argparse, hashlib, json, random, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "stage-1"))
from app import planner  # noqa: E402
from app.rules import fix_by  # noqa: E402
from app.versions import inside  # noqa: E402


WIDE = 0.6
BROAD = 0.5  # share of advisories whose ranges are open at either end


def version(i):
    return f"1.{i}.0"


def build(seed):
    rng = random.Random(seed)
    packages = [f"pkg{p:03d}" for p in range(100)]
    releases = {p: [version(i) for i in range(30)] for p in packages}
    deployments = {}
    for d in range(300):
        deployments[f"dep{d:03d}"] = {
            "criticality": rng.randint(1, 5),
            "windows": sorted(rng.sample(range(7), rng.randint(1, 4))),
            "packages": {p: version(rng.randrange(30)) for p in rng.sample(packages, 30)}}
    advisories = {}
    for n in range(600):
        cuts = sorted(rng.sample(range(30), min(30, 2 * rng.randint(1, 10))))
        ranges = [{"introduced": version(cuts[i]), "fixed": version(cuts[i + 1])}
                  for i in range(0, len(cuts) - 1, 2)]
        if rng.random() < BROAD:    # one range under a fix near the newest release
            ranges = [{"introduced": None, "fixed": version(rng.randrange(24, 30))}]
        if rng.random() < WIDE:
            ranges[-1]["fixed"] = None
        if rng.random() < WIDE:
            ranges[0]["introduced"] = None
        advisories[f"ADV{n:04d}"] = {
            "package": packages[rng.randrange(100)], "ranges": ranges,
            "severity": rng.randint(0, 100), "likelihood": rng.randint(0, 1000),
            "published_day": 0, "exploited_day": rng.choice([None, None, None, 3])}
    by_pkg = {}
    for a, row in advisories.items():
        by_pkg.setdefault(row["package"], []).append(a)
    exposures = []
    for d in sorted(deployments):
        row = deployments[d]
        for a in sorted(a for p in row["packages"] for a in by_pkg.get(p, ())):
            adv = advisories[a]
            v = row["packages"][adv["package"]]
            if inside(v, adv["ranges"]):
                opened = rng.randrange(0, 20)
                exposures.append({"deployment_id": d, "advisory_id": a, "package": adv["package"],
                                  "version": v, "opened_day": opened,
                                  "fix_by": fix_by(opened, adv["severity"])})
    return deployments, releases, advisories, exposures


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--all-windows", action="store_true",
                    help="every deployment in its window every day (worst case)")
    ap.add_argument("--view", action="store_true",
                    help="pass open_exposures {deployment: {advisory: exposure}} (the core's "
                         "own shape) instead of the exposures list")
    a = ap.parse_args()
    deps, rel, advs, exps = build(a.seed)
    if a.all_windows:
        for row in deps.values():
            row["windows"] = list(range(7))
    print(f"open exposures {len(exps)}")
    if a.view:
        view = {}
        for e in exps:
            view.setdefault(e["deployment_id"], {})[e["advisory_id"]] = e
        given = {"open_exposures": view}
    else:
        given = {"exposures": exps}
    plans, worst = {}, {}
    for policy in ("candidate", "reference"):
        for day in range(20, 27):
            for slots in (12, 36, 1000):
                cpu = time.process_time()       # CPU time: the host is shared, wall time
                for _ in range(a.repeat):       # also counts other seats' work
                    out = planner.make_plan(day, slots, policy=policy, deployments=deps,
                                            releases=rel, advisories=advs, **given)
                spent = (time.process_time() - cpu) / a.repeat
                plans[f"{policy}/{day}/{slots}"] = out
                k = (policy, slots)
                worst[k] = max(worst.get(k, 0), spent)
    for (policy, slots), s in sorted(worst.items()):
        print(f"{policy:9} slots {slots:4}: worst weekday, CPU per plan (mean of {a.repeat}) "
              f"{1000*s:.1f} ms")
    text = json.dumps(plans, sort_keys=True)
    Path(a.out).write_text(text, encoding="utf-8")
    print("plans sha256", hashlib.sha256(text.encode()).hexdigest()[:16])


if __name__ == "__main__":
    main()
