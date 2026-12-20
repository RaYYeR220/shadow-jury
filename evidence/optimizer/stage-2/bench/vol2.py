"""make_plan (stage 2) at the largest stated data volume: 300 deployments x 30 packages, 100
packages (25 per ecosystem) x 30 releases, 600 advisories with 1-10 wide ranges, ~40k open
exposures, a few deployments frozen. Times both policies at slots 12/36/1000 on each weekday
(CPU per plan; the host is shared) and writes the plans so two planner versions can be
compared for identical decisions.

    python vol2.py --out plans.json [--repeat 3] [--seed 1] [--all-windows]
"""
import argparse
import hashlib
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, "C:/ws/instruments")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "stage-2"))
import world_2  # noqa: E402
from app import planner  # noqa: E402

ECOS = ("plain", "wren", "heron", "crane")
WIDE, BROAD = 0.6, 0.5
FIX = ((90, 7), (70, 30), (40, 90), (0, 180))


def version(eco, i):
    return {"plain": f"1.{i}.0", "wren": f"1.{i}.0", "heron": f"1.{i}", "crane": f"1.{i}-1"}[eco]


def band(sev):
    return next(d for f, d in FIX if sev >= f)


def build(seed):
    rng = random.Random(seed)
    packages = [(ECOS[p % 4], f"pkg{p:03d}") for p in range(100)]
    releases = {pk: [version(pk[0], i) for i in range(30)] for pk in packages}
    deployments = {}
    for d in range(300):
        deployments[f"dep{d:03d}"] = {
            "criticality": rng.randint(1, 5),
            "windows": sorted(rng.sample(range(7), rng.randint(1, 4))),
            "packages": {pk: version(pk[0], rng.randrange(30)) for pk in rng.sample(packages, 30)}}
    advisories = {}
    for n in range(600):
        pk = packages[rng.randrange(100)]
        cuts = sorted(rng.sample(range(30), min(30, 2 * rng.randint(1, 10))))
        ranges = [{"introduced": version(pk[0], cuts[i]), "fixed": version(pk[0], cuts[i + 1])}
                  for i in range(0, len(cuts) - 1, 2)]
        if rng.random() < BROAD:
            ranges = [{"introduced": None, "fixed": version(pk[0], rng.randrange(24, 30))}]
        if rng.random() < WIDE:
            ranges[-1]["fixed"] = None
        if rng.random() < WIDE:
            ranges[0]["introduced"] = None
        advisories[f"ADV{n:04d}"] = {
            "ecosystem": pk[0], "package": pk[1], "ranges": ranges,
            "severity": rng.randint(0, 100), "likelihood": rng.randint(0, 1000),
            "published_day": 0, "exploited_day": rng.choice([None, None, None, 3])}
    by_pkg = {}
    for a, row in advisories.items():
        by_pkg.setdefault((row["ecosystem"], row["package"]), []).append(a)
    view, count = {}, 0
    for d in sorted(deployments):
        row = deployments[d]
        for pk, v in row["packages"].items():
            for a in by_pkg.get(pk, ()):
                adv = advisories[a]
                if world_2.inside(pk[0], v, adv["ranges"]):
                    opened = rng.randrange(0, 20)
                    view.setdefault(d, {})[a] = {
                        "deployment_id": d, "advisory_id": a, "ecosystem": pk[0],
                        "package": pk[1], "version": v, "opened_day": opened,
                        "fix_by": opened + band(adv["severity"])}
                    count += 1
    frozen = set(rng.sample(sorted(deployments), 10))
    return deployments, releases, advisories, view, frozen, count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--all-windows", action="store_true")
    a = ap.parse_args()
    planner.set_order(world_2.order)
    deps, rel, advs, view, frozen, count = build(a.seed)
    if a.all_windows:
        for row in deps.values():
            row["windows"] = list(range(7))
    print(f"open exposures {count}")
    plans, worst = {}, {}
    for policy in ("candidate", "reference"):
        for day in range(20, 27):
            for slots in (6, 18, 1000):
                cpu = time.process_time()
                for _ in range(a.repeat):
                    out = planner.make_plan(day, slots, policy=policy, deployments=deps,
                                            releases=rel, advisories=advs, open_exposures=view,
                                            frozen=frozen)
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
