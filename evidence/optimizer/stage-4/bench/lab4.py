"""Stage-4 policy lab: an in-process stand-in for the Exposure service, just enough of it for
`world_4.World` to play a quarter, holding its state in the shapes the product planner takes
(stage-4/app/planner.py) and asking that planner for each plan. Stage 4 adds amendments,
withdrawals, late exploit flags (`since`), late scans, acceptances and failed upgrades; the
World's read checks are skipped (the lab measures plans, not reads).

    python lab4.py --seeds 1-10 --policies reference candidate [--family small|large] [--out rows/]

Releases yanked by the feed are left out of `releases`; `frozen` is the set of deployments
frozen on the plan's day. Versions are ordered by the instrument's own `world_2.order`, so the
lab measures the planner, not a version parser. A research tool; the bench plays HTTP.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, "C:/ws/instruments")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "stage-4"))

import world_1  # noqa: E402
import world_2  # noqa: E402
import world_3  # noqa: E402
import world_4  # noqa: E402

FIX = ((90, 7), (70, 30), (40, 90), (0, 180))


def band(severity):
    for floor, days in FIX:
        if severity >= floor:
            return days
    return 180


@lru_cache(maxsize=None)
def order(eco, text):
    return world_2.order(eco, text)


def inside(eco, v, ranges):
    at = order(eco, v)
    return any((r["introduced"] is None or at >= order(eco, r["introduced"]))
               and (r["fixed"] is None or at < order(eco, r["fixed"])) for r in ranges)


def pk_of(row):
    return (row.get("ecosystem", "plain"), row["package"])


class Fake:
    """Holds the state a plan needs and answers the World's calls."""

    def __init__(self, decide):
        self.decide = decide
        self.slowest = 0.0
        self.times = []

    def reset(self, body):
        self.deployments = {d["deployment_id"]: {"criticality": d["criticality"],
                                                 "windows": list(d["windows"]),
                                                 "packages": {}}
                            for d in body["deployments"]}
        self.all_releases, self.yanked, self.advisories, self.by_package = {}, {}, {}, {}
        self.open = {d: {} for d in self.deployments}
        self.freezes = {}
        self.requires = {}         # (eco, pkg) -> {version key: ((dep pk, range), ...)}
        self.day = 0
        self.scan_day = {d: -1 for d in self.deployments}   # latest scan day per deployment
        self.acceptances = {}      # (deployment, advisory) -> [(from, until)]
        self.planned = {}          # deployment -> {pk: (day, version)} from earlier plans

    def close(self):
        pass

    def releases(self):
        out = {}
        for pk, texts in self.all_releases.items():
            gone = self.yanked.get(pk, set())
            out[pk] = [t for t in texts if order(pk[0], t) not in gone]
        return out

    def frozen(self, day):
        return {d for d, spans in self.freezes.items() if any(a <= day <= b for a, b in spans)}

    def get(self, path, token, **params):
        rows = []
        vias = {}
        for d in sorted(self.open):
            if self.open[d]:
                running = {f"{e}/{n}": v for (e, n), v in self.deployments[d]["packages"].items()}
                vias[d] = world_3.tops(running, self.needs)
            for a in sorted(self.open[d]):
                e = self.open[d][a]
                adv = self.advisories[a]
                rows.append({"deployment_id": d, "advisory_id": a, "ecosystem": e["ecosystem"],
                             "package": e["package"], "version": e["version"],
                             "via": vias[d][f"{e['ecosystem']}/{e['package']}"],
                             "opened_day": e["opened_day"], "fix_by": e["fix_by"],
                             "exploited": adv["exploited_day"] is not None,
                             "overdue": self.day > e["fix_by"]})
        return {"exposures": rows, "has_more": False}

    def post(self, path, token, body, key):  # pylint: disable=too-many-return-statements
        self.day = max(self.day, body["day"])
        parts = path.strip("/").split("/")
        if parts[0] == "releases":
            pk = pk_of(body)
            rel = self.all_releases.setdefault(pk, [])
            rel.append(body["version"])
            rel.sort(key=lambda t: order(pk[0], t))
            reqs = tuple(((pk[0], r["package"]), r["range"]) for r in body.get("requires", ()))
            if reqs:
                self.requires.setdefault(pk, {})[order(pk[0], body["version"])] = reqs
            return 201, {}
        if parts[0] == "yanks":
            pk = pk_of(body)
            self.yanked.setdefault(pk, set()).add(order(pk[0], body["version"]))
            return 200, {}
        if parts[0] == "freezes":
            self.freezes.setdefault(body["deployment_id"], []).append((body["from"], body["until"]))
            return 201, {}
        if parts[0] == "advisories" and len(parts) == 1:
            a = body["advisory_id"]
            pk = pk_of(body)
            self.advisories[a] = {"ecosystem": pk[0], "package": pk[1], "ranges": body["ranges"],
                                  "severity": body["severity"], "likelihood": body["likelihood"],
                                  "exploited_day": None, "published_day": body["day"],
                                  "amended_day": None, "withdrawn_day": None}
            self.by_package.setdefault(pk, []).append(a)
            for d, dep in self.deployments.items():
                if pk in dep["packages"]:
                    self.recompute(d)
            return 201, {}
        if parts[0] == "advisories" and parts[2] == "exploited":
            self.advisories[parts[1]]["exploited_day"] = body.get("since", body["day"])
            return 200, {}
        if parts[0] == "advisories" and parts[2] == "amendments":
            adv = self.advisories[parts[1]]
            for k in ("ranges", "severity"):
                if k in body:
                    adv[k] = body[k]
            adv["amended_day"] = body["day"]
            self.touch(pk_of(adv))
            return 200, {}
        if parts[0] == "advisories" and parts[2] == "withdrawal":
            adv = self.advisories[parts[1]]
            adv["withdrawn_day"] = body["day"]
            self.touch(pk_of(adv))
            return 200, {}
        if parts[0] == "acceptances":
            self.acceptances.setdefault((body["deployment_id"], body["advisory_id"]), []).append(
                (body["day"], body["until"]))
            return 201, {}
        if parts[0] == "deployments" and parts[2] == "scans":
            if body["day"] >= self.scan_day[parts[1]]:   # a late scan older than the last
                self.scan_day[parts[1]] = body["day"]     # one changes nothing current
                self.deployments[parts[1]]["packages"] = {pk_of(p): p["version"]
                                                          for p in body["packages"]}
                self.recompute(parts[1], body["day"])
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
            day, slots = body["day"], body["slots"]
            started = time.perf_counter()
            plan = self.decide(day, slots, self)
            for u in plan:
                self.planned.setdefault(u["deployment_id"], {})[pk_of(u)] = (day, u["version"])
            took = time.perf_counter() - started
            self.times.append(took)
            self.slowest = max(self.slowest, took)
            return 201, {"plan": {"day": day, "slots": slots, "upgrades": plan}}
        raise AssertionError(path)

    def needs(self, key, v):
        eco, name = key.split("/")
        got = self.requires.get((eco, name), {}).get(order(eco, v), ())
        return [(f"{p[0]}/{p[1]}", r) for p, r in got]

    def touch(self, pk):
        for d, dep in self.deployments.items():
            if pk in dep["packages"]:
                self.recompute(d)

    def open_rows(self, day):
        """The open exposures with stage 4's `accepted_until` and fix_by for `day`."""
        out = {}
        for d, held in self.open.items():
            rows = {}
            for a, e in held.items():
                spans = self.acceptances.get((d, a), ())
                acc = max((u for f, u in spans if f <= day <= u), default=None)
                rows[a] = {**e, "accepted_until": acc,
                           "fix_by": e["opened_day"] + band(self.advisories[a]["severity"])}
            out[d] = rows
        return out

    def recompute(self, d, when=None):
        packages = self.deployments[d]["packages"]
        holding = {}
        for pk, v in packages.items():
            for a in self.by_package.get(pk, ()):
                adv = self.advisories[a]
                if adv["withdrawn_day"] is None and inside(pk[0], v, adv["ranges"]):
                    holding[a] = (pk, v)
        held = self.open[d]
        for a in [a for a in held if a not in holding]:
            del held[a]
        for a, (pk, v) in holding.items():
            if a in held:
                held[a]["version"] = v
            else:
                adv = self.advisories[a]
                opened = self.day if when is None else min(when, self.day)
                held[a] = {"deployment_id": d, "advisory_id": a, "ecosystem": pk[0],
                           "package": pk[1], "version": v, "opened_day": opened,
                           "fix_by": opened + band(adv["severity"])}


DEFAULTS: dict = {}       # module -> its tunable constants as first imported
PRODUCT_ORDER = False     # --product-order: the planner uses app.versions.key, not the instrument


def product(policy, module="app.planner", flags=None):
    planner = importlib.import_module(module)
    planner.set_order(None if PRODUCT_ORDER else order)
    base = DEFAULTS.setdefault(module, {k: v for k, v in vars(planner).items()
                                        if k.isupper() and isinstance(v, (bool, int, float, str))})
    flags = flags or {}
    for k in flags:
        assert k in base, f"unknown flag {k}"
    mine = {k: (flags[k] in ("1", "True", "true") if isinstance(v, bool) else type(v)(flags[k]))
            if k in flags else v for k, v in base.items()}

    def decide(day, slots, fake):
        for k, v in mine.items():     # every arm sets every flag: one arm's never leak into the next
            setattr(planner, k, v)
        return planner.make_plan(day, slots, policy=policy, deployments=fake.deployments,
                                 releases=fake.releases(), advisories=fake.advisories,
                                 open_exposures=fake.open_rows(day), frozen=fake.frozen(day),
                                 requires=fake.requires, planned=fake.planned)
    return decide


FAMILIES = {   # practice families drawn by the Optimizer (sizes only)
    "default": {},
    "small": {"deployments": 60, "teams": 4, "packages": 30, "advisories": 120, "days": 45},
    "tiny": {"deployments": 20, "teams": 3, "packages": 15, "advisories": 40, "days": 30},
    "small2": {"deployments": 40, "teams": 4, "packages": 20, "advisories": 80, "days": 60},
    "small3": {"deployments": 100, "teams": 6, "packages": 40, "advisories": 150, "days": 45},
    "wide": {"deployments": 300, "teams": 20, "packages": 100, "advisories": 200, "days": 90},
    "large": world_4.largest() if hasattr(world_4, "largest") else world_3.largest(),
    "interrupted": {"profile": "interrupted"},
    "shared": {"profile": "shared"},
    "staggered": {"profile": "staggered"},
    "large-shared": {**world_3.largest("shared"), "profile": "shared"},
    "large-staggered": {**world_3.largest("staggered"), "profile": "staggered"},
}


class Quiet(world_4.World):
    """world_4.World without its read checks: the lab measures plans, not reads."""

    def compare(self):
        pass


def seeds(text):
    out = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += range(int(a), int(b) + 1)
        else:
            out.append(int(part))
    return out


def arms(names):
    """`name` or `name=module:policy[:FLAG=value,...]` (module defaults to app.planner,
    policy to name; flags are module constants set for that arm's plans)."""
    out = []
    for n in names:
        label, _, spec = n.partition("=")
        module, _, rest = (spec or "app.planner").partition(":")
        pol, _, flagtext = rest.partition(":")
        flags = dict(f.split("=") for f in flagtext.split(",") if f)
        out.append((label, module or "app.planner", pol or label, flags))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="1-5")
    ap.add_argument("--policies", nargs="+", default=["reference", "candidate"])
    ap.add_argument("--family", default="default")
    ap.add_argument("--out", default=None)
    ap.add_argument("--product-order", action="store_true")
    a = ap.parse_args()
    global PRODUCT_ORDER  # pylint: disable=global-statement
    PRODUCT_ORDER = a.product_order
    plan = arms(a.policies)
    results = {label: {} for label, _, _, _ in plan}
    size = FAMILIES[a.family]
    for seed in seeds(a.seeds):
        q = world_4.make_quarter(seed, **size)
        text = json.dumps(q)
        line = [f"seed {seed:5}"]
        for label, module, pol, flags in plan:
            fake = Fake(product(pol, module, flags))
            started = time.perf_counter()
            w = Quiet(json.loads(text), fake)
            broken = None
            try:
                w.play()
            except world_1.WorldError as err:
                broken = str(err)[:300]
            results[label][seed] = (w.result.loss, fake.slowest, broken)
            line.append(f"{label}={w.result.loss}{' BROKEN' if broken else ''} "
                        f"({fake.slowest*1000:.0f}ms, {time.perf_counter()-started:.0f}s)")
            if broken:
                print("   ", label, broken, flush=True)
        base = results[plan[0][0]][seed][0]
        line.append(" | gains " + " ".join(
            f"{n}:{100*(base-results[n][seed][0])/max(base, 1):.1f}" for n, _, _, _ in plan[1:]))
        print("  ".join(line), flush=True)
    base = plan[0][0]
    for name, _, _, _ in plan[1:]:
        scores = [0 if results[name][s][2] else
                  max(0, min(1, (results[base][s][0] - results[name][s][0]) / max(results[base][s][0], 1)))
                  for s in results[base]]
        print(f"{name}: mean clamped gain {100*sum(scores)/len(scores):.2f} over {len(scores)}")
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        for name, _, _, _ in plan[1:]:
            with open(out / f"{name}-{a.family}.jsonl", "a", encoding="utf-8", newline="\n") as fh:
                for s in results[base]:
                    fh.write(json.dumps({"scenario": f"{a.family}-{s}", "group": a.family,
                                         "control": results[base][s][0],
                                         "candidate": results[name][s][0],
                                         "broken": results[name][s][2],
                                         "slowest_s": results[name][s][1]}) + "\n")


if __name__ == "__main__":
    main()
