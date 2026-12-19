"""Offline policy lab: an in-process stand-in for the Exposure service, just enough of it for
`world_1.World` to play a quarter, with the plan decided by a policy from `policy.py`.

    python lab.py --seeds 1-20 --policies control gap --out rows/  [--large]

Writes rows/<policy>.jsonl (scenario, group, loss) and prints a table. This is a research
tool, not the bench: the bench plays the real service over HTTP.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "C:/ws/instruments")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_1  # noqa: E402
import policy as P  # noqa: E402


def vt(text):
    return tuple(int(x) for x in text.split("."))


def vs(v):
    return f"{v[0]}.{v[1]}.{v[2]}"


class Fake:
    """Holds the state a plan needs and answers the World's calls."""

    def __init__(self, decide):
        self.decide = decide
        self.calls, self.slowest, self.plan_time = 0, 0.0, 0.0

    # World API
    def reset(self, body):
        self.deployments = {d["deployment_id"]: {"criticality": d["criticality"],
                                                 "windows": list(d["windows"]),
                                                 "packages": {}}
                            for d in body["deployments"]}
        self.releases, self.advisories, self.by_package, self.open = {}, {}, {}, {}
        self.day = 0

    def close(self):
        pass

    def get(self, path, token, **params):
        rows = []
        for (d, a), e in sorted(self.open.items()):
            adv = self.advisories[a]
            rows.append({"deployment_id": d, "advisory_id": a, "package": e["package"],
                         "version": vs(self.deployments[d]["packages"][e["package"]]),
                         "opened_day": e["opened_day"], "fix_by": e["fix_by"],
                         "exploited": adv["exploited_day"] is not None,
                         "overdue": self.day > e["fix_by"]})
        return {"exposures": rows, "has_more": False}

    def post(self, path, token, body, key):
        self.calls += 1
        self.day = max(self.day, body["day"])
        parts = path.strip("/").split("/")
        if parts[0] == "releases":
            rel = self.releases.setdefault(body["package"], [])
            rel.append(vt(body["version"]))
            rel.sort()
            return 201, {}
        if parts[0] == "advisories" and len(parts) == 1:
            a = body["advisory_id"]
            self.advisories[a] = {"package": body["package"],
                                  "ranges": [(None if r["introduced"] is None else vt(r["introduced"]),
                                              None if r["fixed"] is None else vt(r["fixed"]))
                                             for r in body["ranges"]],
                                  "severity": body["severity"], "likelihood": body["likelihood"],
                                  "exploited_day": None}
            self.by_package.setdefault(body["package"], []).append(a)
            for d, dep in self.deployments.items():
                if body["package"] in dep["packages"]:
                    self.recompute(d)
            return 201, {}
        if parts[0] == "advisories":
            self.advisories[parts[1]]["exploited_day"] = body["day"]
            return 200, {}
        if parts[0] == "deployments" and parts[2] == "scans":
            self.deployments[parts[1]]["packages"] = {p["package"]: vt(p["version"])
                                                      for p in body["packages"]}
            self.recompute(parts[1])
            return 200, {}
        if parts[0] == "deployments" and parts[2] == "changes":
            dep = self.deployments[parts[1]]
            for k in ("criticality", "windows"):
                if k in body:
                    dep[k] = body[k]
            return 200, {}
        if parts[0] == "tokens":
            return 200, {}
        if parts[0] == "plans":
            self.view_day, self.view_slots = body["day"], body["slots"]
            started = time.perf_counter()
            plan = self.decide(View(self, body["day"], body["slots"]))
            self.plan_time = max(self.plan_time, time.perf_counter() - started)
            return 201, {"plan": {"day": body["day"], "slots": body["slots"],
                                  "upgrades": [{"deployment_id": d, "package": p, "version": vs(v)}
                                               for d, p, v in plan]}}
        raise AssertionError(path)

    def recompute(self, d):
        packages = self.deployments[d]["packages"]
        holding = set()
        for p, v in packages.items():
            for a in self.by_package.get(p, ()):
                if P.inside(v, self.advisories[a]["ranges"]):
                    holding.add(a)
        for key in [k for k in self.open if k[0] == d and k[1] not in holding]:
            del self.open[key]
        for a in holding:
            if (d, a) not in self.open:
                adv = self.advisories[a]
                self.open[(d, a)] = {"package": adv["package"], "opened_day": self.day,
                                     "fix_by": self.day + P.band(adv["severity"])}


class View:
    def __init__(self, fake, day, slots):
        self.day, self.slots = day, slots
        self.deployments, self.releases = fake.deployments, fake.releases
        self.advisories, self.by_package, self.open = fake.advisories, fake.by_package, fake.open


FAMILIES = {   # practice families drawn by the Optimizer (sizes only)
    "small": {"deployments": 60, "teams": 4, "packages": 30, "advisories": 120, "days": 45},
    "wide": {"deployments": 300, "teams": 20, "packages": 100, "advisories": 200, "days": 90},
    "tiny": {"deployments": 25, "teams": 2, "packages": 15, "advisories": 50, "days": 30},
}


def seeds(text):
    out = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += range(int(a), int(b) + 1)
        else:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1-10")
    ap.add_argument("--policies", nargs="+", default=["control", "gap"])
    ap.add_argument("--large", action="store_true")
    ap.add_argument("--family", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    results = {p: {} for p in a.policies}
    for seed in seeds(a.seeds):
        size = world_1.largest() if a.large else {}
        if a.family:
            size = FAMILIES[a.family]
        if size:
            q = world_1.make_quarter(seed, deployments=size["deployments"], teams=size["teams"],
                                     packages=size["packages"], advisories=size["advisories"],
                                     days=size["days"])
        else:
            q = world_1.make_quarter(seed)
        line = [f"seed {seed:4}"]
        for name in a.policies:
            fake = Fake(P.POLICIES[name])
            started = time.perf_counter()
            w = world_1.World(json.loads(json.dumps(q)), fake)
            w.play()
            results[name][seed] = (w.result.loss, fake.plan_time)
            line.append(f"{name}={w.result.loss} ({fake.plan_time*1000:.0f}ms, "
                        f"{time.perf_counter()-started:.0f}s)")
        base = results[a.policies[0]][seed][0]
        line.append(" | gains " + " ".join(f"{n}:{100*(base-results[n][seed][0])/base:.1f}"
                                         for n in a.policies[1:]))
        print("  ".join(line), flush=True)
    base = a.policies[0]
    for name in a.policies[1:]:
        scores = [max(0, min(1, (results[base][s][0] - results[name][s][0]) / results[base][s][0]))
                  for s in results[base]]
        print(f"{name}: mean clamped gain {100*sum(scores)/len(scores):.2f}")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        group = a.family or ("large" if a.large else "default")
        for name in a.policies[1:]:
            with open(out / f"{name}.jsonl", "w", encoding="utf-8", newline="\n") as fh:
                for s in results[base]:
                    fh.write(json.dumps({"scenario": f"seed-{s}", "group": group,
                                         "control": results[base][s][0],
                                         "candidate": results[name][s][0], "broken": None,
                                         "slowest_s": results[name][s][1]}) + "\n")


if __name__ == "__main__":
    main()
