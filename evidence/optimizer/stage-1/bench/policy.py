"""Plan policies for Exposure stage 1, as pure functions over a read-only view of the state.

A version is a tuple of three ints. A range is (introduced | None, fixed | None).

View (duck-typed):
    day, slots
    deployments: {deployment_id: {"criticality": int, "windows": [int],
                                  "packages": {package: version}}}
    releases:    {package: sorted list of versions}
    advisories:  {advisory_id: {"package", "ranges", "severity", "likelihood", "exploited_day"}}
    by_package:  {package: [advisory_id]}
    open:        {(deployment_id, advisory_id): {"package", "opened_day", "fix_by"}}

A policy returns [(deployment_id, package, version)].
"""
from __future__ import annotations

import bisect

BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))


def band(severity: int) -> int:
    for floor, days in BANDS:
        if severity >= floor:
            return days
    return 180


def inside(v, ranges) -> bool:
    for intro, fixed in ranges:
        if (intro is None or v >= intro) and (fixed is None or v < fixed):
            return True
    return False


def weight(criticality: int, severity: int, exploited_day, fix_by: int, day: int) -> int:
    w = criticality * severity
    if exploited_day is not None and exploited_day <= day:
        w *= 10
    if day > fix_by:
        w *= 5
    return w


def newer(view, package, running):
    """Released versions of `package` newer than `running`, oldest first."""
    rel = view.releases.get(package, ())
    return rel[bisect.bisect_right(rel, running):]


def windowed(dep, day) -> bool:
    return day % 7 in dep["windows"]


# --- control arm: spec §14 ---------------------------------------------------------------

def control(view):
    day, slots = view.day, view.slots
    rows = []
    for (dep_id, adv_id), e in view.open.items():
        dep = view.deployments[dep_id]
        if not windowed(dep, day):
            continue
        adv = view.advisories[adv_id]
        running = dep["packages"].get(e["package"])
        if running is None:
            continue
        target = None
        for v in newer(view, e["package"], running):
            if not inside(v, adv["ranges"]):
                target = v
                break
        if target is None:
            continue
        w = weight(dep["criticality"], adv["severity"], adv["exploited_day"], e["fix_by"], day)
        rows.append((-w, dep_id, adv_id, e["package"], target))
    rows.sort()
    plan, done = [], set()
    for _, dep_id, _, package, target in rows:
        if len(plan) >= slots:
            break
        if (dep_id, package) in done:
            continue
        done.add((dep_id, package))
        plan.append((dep_id, package, target))
    return plan


# --- candidates --------------------------------------------------------------------------

def next_gap(dep, day) -> int:
    """Days from `day` to the deployment's next window day after `day` (1..7)."""
    for k in range(1, 8):
        if (day + k) % 7 in dep["windows"]:
            return k
    return 7


def exp_weight(crit, adv, fix_by, t, day, hazard):
    """Expected weight on day `t` as seen on `day`. An advisory not yet flagged is flagged
    later with total chance likelihood/1000; `hazard` spreads that chance over days."""
    w = crit * adv["severity"]
    ex = adv["exploited_day"]
    if ex is not None and ex <= day:
        w *= 10
    elif hazard:
        p = adv["likelihood"] / 1000.0 * min(1.0, hazard * (t - day))
        w *= 1 + 9 * p
    if t > fix_by:
        w *= 5
    return w


def horizon_value(crit, adv, fix_by, day, days, hazard):
    """Expected weight summed over days day .. day+days-1."""
    total = 0.0
    for t in range(day, day + days):
        total += exp_weight(crit, adv, fix_by, t, day, hazard)
    return total


def make_grouped(horizon=1, target_horizon=30, hazard=0.0, prefer="old", fill=False, gamma=0.0,
                 fill_key="crit"):
    """Group open exposures by (deployment, package); for each pair pick the target version
    with the best value over `target_horizon` days (closing every exposure it can, opening
    none it can avoid), then rank the pairs by the value of that upgrade over `horizon` days
    (`"gap"`: until the deployment's next window)."""

    def policy(view):
        day, slots = view.day, view.slots
        pairs = {}
        for (dep_id, adv_id), e in view.open.items():
            pairs.setdefault((dep_id, e["package"]), []).append(adv_id)
        cands = []
        cache = {}
        for (dep_id, package), adv_ids in pairs.items():
            dep = view.deployments[dep_id]
            if not windowed(dep, day):
                continue
            running = dep["packages"].get(package)
            if running is None:
                continue
            options = newer(view, package, running)
            if not options:
                continue
            crit = dep["criticality"]
            rh = next_gap(dep, day) if horizon == "gap" else horizon
            open_set = set(adv_ids)
            closes_val = {}
            for a in adv_ids:
                adv = view.advisories[a]
                fb = view.open[(dep_id, a)]["fix_by"]
                closes_val[a] = (horizon_value(crit, adv, fb, day, target_horizon, hazard),
                                 horizon_value(crit, adv, fb, day, rh, hazard))
            others = [a for a in view.by_package.get(package, ()) if a not in open_set]
            best = None
            for idx, v in enumerate(options):
                tval = rval = 0.0
                closed_any = False
                for a in adv_ids:
                    if not inside(v, view.advisories[a]["ranges"]):
                        closed_any = True
                        tval += closes_val[a][0]
                        rval += closes_val[a][1]
                if not closed_any:
                    continue
                for a in others:
                    adv = view.advisories[a]
                    if inside(v, adv["ranges"]):
                        k = (crit, a, rh)
                        if k not in cache:
                            fb = day + band(adv["severity"])
                            cache[k] = (horizon_value(crit, adv, fb, day, target_horizon, hazard),
                                        horizon_value(crit, adv, fb, day, rh, hazard))
                        tval -= cache[k][0]
                        rval -= cache[k][1]
                order = idx if prefer == "old" else -idx
                key = (tval, -order)
                if best is None or key > best[0]:
                    best = (key, v, rval)
            if best is None:
                continue
            scale = next_gap(dep, day) ** gamma if gamma else 1.0
            cands.append((-best[2] * scale, dep_id, package, best[1]))
        cands.sort()
        plan = [(d, p, v) for _, d, p, v in cands[:slots]]
        if fill and len(plan) < slots:
            plan += fill_newest(view, plan, slots - len(plan), fill_key)
        return plan

    return policy


def fill_newest(view, plan, room, fill_key="crit"):
    """Spare slots: move windowed packages that are behind to the newest release that no
    known advisory covers, best first by `fill_key`."""
    done = {(d, p) for d, p, _ in plan}
    cands = []
    for dep_id, dep in view.deployments.items():
        if not windowed(dep, view.day):
            continue
        gap = next_gap(dep, view.day)
        for package, running in dep["packages"].items():
            if (dep_id, package) in done:
                continue
            options = newer(view, package, running)
            advs = view.by_package.get(package, ())
            for i in range(len(options) - 1, -1, -1):
                v = options[i]
                if not any(inside(v, view.advisories[a]["ranges"]) for a in advs):
                    n = len(advs)
                    if fill_key == "crit":
                        k = (dep["criticality"],)
                    elif fill_key == "advs":
                        k = (dep["criticality"] * (n + 1),)
                    elif fill_key == "advs_gap":
                        k = (dep["criticality"] * (n + 1) * gap,)
                    elif fill_key == "behind":
                        k = (dep["criticality"] * (n + 1) * (len(options)),)
                    cands.append((tuple(-x for x in k), dep_id, package, v))
                    break
    cands.sort()
    return [(d, p, v) for _, d, p, v in cands[:room]]


POLICIES = {
    "control": control,
    "h7new_g2": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2),
    "fill": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2, fill=True),
    "fill_advs": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2, fill=True, fill_key="advs"),
    "fill_gap": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2, fill=True, fill_key="advs_gap"),
    "fill_behind": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2, fill=True, fill_key="behind"),
    "hz": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.2, hazard=0.05),
    "g0": make_grouped(horizon=7, target_horizon=30, prefer="new"),
    "g5": make_grouped(horizon=7, target_horizon=30, prefer="new", gamma=0.5),
    "h4g2": make_grouped(horizon=4, target_horizon=30, prefer="new", gamma=0.2),
    "h10g2": make_grouped(horizon=10, target_horizon=30, prefer="new", gamma=0.2),
}
