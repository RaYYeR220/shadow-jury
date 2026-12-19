"""The plan's decisions (spec §10, §11, §14): which upgrades go on a day's plan.

`make_plan` is called by the core (`app/planning.py`) with copies of the state; the core's
guard then holds the result to rules 3 and 4 of §1. Two policies, chosen at start-up by
`PLANNER` (ruling R-2):

reference  The starting policy of §14 exactly as written: rank each open, closable exposure
           on a deployment in its window by weight on the plan's day (ties: deployment_id, then
           advisory_id), and give each deployment and package not yet planned the oldest
           released version newer than the running one that lies outside every range of that
           advisory.

candidate  The quarter's loss (§11) is the sum over days of the weights of the exposures that
           hold after each day's plan. Slots are scarce, and one slot upgrades one deployment
           and package, closing every exposure of that package whose ranges miss the new
           version. So the candidate plans per deployment and package, not per exposure:
           * target: among released versions newer than the running one, the version with
             the greatest weight removed over the next TARGET_DAYS days: the exposures it
             closes, minus the exposures it would open (a version inside another advisory's
             range opens a new exposure with a fresh fix-by day, §9). Ties go to the newest
             version, which lies beyond the fixed versions the feed has published.
           * rank: the weight that upgrade removes over the next RANK_DAYS days (so an
             exposure about to pass its fix-by day, and be weighted 5x, counts for it), scaled
             by GAP_POWER of the days until the deployment's next window: a deployment that
             is not upgraded today waits that long for its next chance (§3 windows).
           The first `slots` pairs make the plan. Every pair it ranks has a version that closes
           at least one open exposure, so it fills `slots` whenever rule 4 asks it to.
           * spare slots: when every closing upgrade fits and slots remain, rule 3 still allows
             upgrades. They move windowed packages that are behind to the newest release that
             lies outside every published range. A range whose fixed version is released
             never contains the newest release (§3), so it is the version fewest future
             advisories can reach. Best first: criticality (the weight factor, §11) × (the
             package's published advisories + 1) × days until the deployment's next window
             (an exposure opening there waits that long for a fix, §3).
"""
from __future__ import annotations

import bisect
from functools import lru_cache

from .rules import EXPLOITED_FACTOR, FIX_BANDS, OVERDUE_FACTOR
from .versions import parse

TARGET_DAYS = 30
RANK_DAYS = 7
GAP_POWER = 0.2


@lru_cache(maxsize=65536)
def _v(text: str) -> tuple[int, int, int]:
    return parse(text)


def _ranges(ranges) -> tuple:
    return tuple((None if r["introduced"] is None else _v(r["introduced"]),
                  None if r["fixed"] is None else _v(r["fixed"])) for r in ranges)


def _inside(v, ranges) -> bool:
    for intro, fixed in ranges:
        if (intro is None or v >= intro) and (fixed is None or v < fixed):
            return True
    return False


def _band(severity: int) -> int:
    for floor, days in FIX_BANDS:
        if severity >= floor:
            return days
    return FIX_BANDS[-1][1]


def _weight(criticality, severity, exploited_day, fix_by, day) -> int:
    w = criticality * severity
    if exploited_day is not None and exploited_day <= day:
        w *= EXPLOITED_FACTOR
    if day > fix_by:
        w *= OVERDUE_FACTOR
    return w


def _span_weight(criticality, severity, exploited_day, fix_by, day, days) -> int:
    """The weight summed over days day .. day+days-1, as known on `day`."""
    w = criticality * severity
    if exploited_day is not None and exploited_day <= day:
        w *= EXPLOITED_FACTOR
    last = day + days - 1
    late = max(0, last - max(fix_by + 1, day) + 1)
    return w * ((days - late) + OVERDUE_FACTOR * late)


def _windowed(windows, day) -> bool:
    return day % 7 in windows


def _gap(windows, day) -> int:
    for k in range(1, 8):
        if (day + k) % 7 in windows:
            return k
    return 7


def make_plan(day, slots, *, policy="candidate", deployments, releases, advisories, exposures,
              **_):
    """The day's upgrades, best first: [{deployment_id, package, version}]."""
    if slots <= 0:
        return []
    if policy == "reference":
        return reference(day, slots, deployments, releases, advisories, exposures)
    return candidate(day, slots, deployments, releases, advisories, exposures)


def _newer(rel_keys, running):
    return bisect.bisect_right(rel_keys, running)


def _release_keys(releases, package, cache):
    if package not in cache:
        texts = releases.get(package, ())
        cache[package] = (texts, [_v(t) for t in texts])
    return cache[package]


def reference(day, slots, deployments, releases, advisories, exposures):
    """§14, exactly as written."""
    rows = []
    rel_cache, rng_cache = {}, {}
    for e in exposures:
        dep = deployments[e["deployment_id"]]
        if not _windowed(dep["windows"], day):
            continue
        package = e["package"]
        running = dep["packages"].get(package)
        if running is None:
            continue
        adv_id = e["advisory_id"]
        adv = advisories[adv_id]
        if adv_id not in rng_cache:
            rng_cache[adv_id] = _ranges(adv["ranges"])
        texts, keys = _release_keys(releases, package, rel_cache)
        target = None
        for i in range(_newer(keys, _v(running)), len(keys)):
            if not _inside(keys[i], rng_cache[adv_id]):
                target = texts[i]
                break
        if target is None:
            continue
        w = _weight(dep["criticality"], adv["severity"], adv["exploited_day"], e["fix_by"], day)
        rows.append((-w, e["deployment_id"], adv_id, package, target))
    rows.sort()
    plan, done = [], set()
    for _, dep_id, _, package, target in rows:
        if (dep_id, package) in done:
            continue
        done.add((dep_id, package))
        plan.append({"deployment_id": dep_id, "package": package, "version": target})
        if len(plan) >= slots:
            break
    return plan


def candidate(day, slots, deployments, releases, advisories, exposures):  # pylint: disable=too-many-locals,too-many-branches
    """Grouped by deployment and package; see the module text."""
    pairs: dict = {}
    for e in exposures:
        dep = deployments[e["deployment_id"]]
        if not _windowed(dep["windows"], day):
            continue
        pairs.setdefault((e["deployment_id"], e["package"]), []).append(e)
    by_package: dict = {}
    for adv_id, adv in advisories.items():
        by_package.setdefault(adv["package"], []).append(adv_id)
    rel_cache, rng_cache, open_cache, cover_cache, sums_cache = {}, {}, {}, {}, {}

    def ranges_of(adv_id):
        if adv_id not in rng_cache:
            rng_cache[adv_id] = _ranges(advisories[adv_id]["ranges"])
        return rng_cache[adv_id]

    def covers(package):
        """(advisory -> bit, [bitmask of the advisories whose ranges contain release i])."""
        if package not in cover_cache:
            _, keys = _release_keys(releases, package, rel_cache)
            advs = by_package.get(package, ())
            bits = {a: 1 << n for n, a in enumerate(advs)}
            masks = []
            for v in keys:
                m = 0
                for a in advs:
                    if _inside(v, ranges_of(a)):
                        m |= bits[a]
                masks.append(m)
            cover_cache[package] = (bits, masks)
        return cover_cache[package]

    def opening(crit, a):
        """(target value, rank value) of a new exposure to `a` opened today."""
        ck = (crit, a)
        if ck not in open_cache:
            adv = advisories[a]
            fb = day + _band(adv["severity"])
            open_cache[ck] = (
                _span_weight(crit, adv["severity"], adv["exploited_day"], fb, day, TARGET_DAYS),
                _span_weight(crit, adv["severity"], adv["exploited_day"], fb, day, RANK_DAYS))
        return open_cache[ck]

    def open_sums(package, crit):
        """Per release: the values of every advisory of `package` whose ranges contain it,
        were each to open today on a deployment of criticality `crit`."""
        sk = (package, crit)
        if sk not in sums_cache:
            _, masks = covers(package)
            advs = by_package.get(package, ())
            vals = [opening(crit, a) for a in advs]
            out = []
            for m in masks:
                t = r = 0
                n = 0
                while m:
                    if m & 1:
                        t += vals[n][0]
                        r += vals[n][1]
                    m >>= 1
                    n += 1
                out.append((t, r))
            sums_cache[sk] = out
        return sums_cache[sk]

    ranked = []
    chosen: dict = {}       # identical choices (same package, version, criticality, exposures)
    for (dep_id, package), held in pairs.items():
        dep = deployments[dep_id]
        running = dep["packages"].get(package)
        if running is None:
            continue
        texts, keys = _release_keys(releases, package, rel_cache)
        start = _newer(keys, _v(running))
        if start >= len(keys):
            continue
        crit = dep["criticality"]
        same = (package, start, crit,
                tuple(sorted((e["advisory_id"], e["fix_by"]) for e in held)))
        if same in chosen:
            best = chosen[same]
            if best is not None:
                score = best[1] * (_gap(dep["windows"], day) ** GAP_POWER)
                ranked.append((-score, dep_id, package, best[2]))
            continue
        bits, masks = covers(package)
        sums = open_sums(package, crit)
        # each open exposure: (bit, value closed over TARGET_DAYS / RANK_DAYS, value it would
        # count as newly opened, which it is not while it stays open)
        closes = []
        for e in held:
            adv = advisories[e["advisory_id"]]
            sev, ex = adv["severity"], adv["exploited_day"]
            ot, orr = opening(crit, e["advisory_id"])
            closes.append((bits[e["advisory_id"]],
                           _span_weight(crit, sev, ex, e["fix_by"], day, TARGET_DAYS),
                           _span_weight(crit, sev, ex, e["fix_by"], day, RANK_DAYS), ot, orr))
        best = None
        for i in range(start, len(keys)):
            m = masks[i]
            tval, rval = sums[i]
            tval, rval = -tval, -rval
            closed = False
            for bit, tv, rv, ot, orr in closes:
                if m & bit:              # still inside: stays open, opens nothing new
                    tval += ot
                    rval += orr
                else:
                    closed = True
                    tval += tv
                    rval += rv
            if not closed:
                continue
            if best is None or tval >= best[0]:     # later (newer) wins ties
                best = (tval, rval, texts[i])
        chosen[same] = best
        if best is None:
            continue
        score = best[1] * (_gap(dep["windows"], day) ** GAP_POWER)
        ranked.append((-score, dep_id, package, best[2]))
    ranked.sort()
    plan = [{"deployment_id": d, "package": p, "version": v} for _, d, p, v in ranked[:slots]]
    if len(plan) < slots:
        done = {(d, p) for _, d, p, _ in ranked}
        plan += _spare(day, slots - len(plan), deployments, releases, by_package, ranges_of,
                       done, rel_cache)
    return plan


def _spare(day, room, deployments, releases, by_package, ranges_of, done, rel_cache):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    """Upgrades for spare slots: see the module text."""
    clean_cache: dict = {}
    cands = []
    for dep_id, dep in deployments.items():
        if not _windowed(dep["windows"], day):
            continue
        reach = dep["criticality"] * _gap(dep["windows"], day)
        for package, running in dep["packages"].items():
            if (dep_id, package) in done:
                continue
            if package not in clean_cache:
                texts, keys = _release_keys(releases, package, rel_cache)
                advs = by_package.get(package, ())
                newest = None
                for i in range(len(keys) - 1, -1, -1):
                    if not any(_inside(keys[i], ranges_of(a)) for a in advs):
                        newest = (keys[i], texts[i])
                        break
                clean_cache[package] = (newest, len(advs) + 1)
            newest, weight = clean_cache[package]
            if newest is None or not _v(running) < newest[0]:
                continue
            cands.append((-reach * weight, dep_id, package, newest[1]))
    cands.sort()
    return [{"deployment_id": d, "package": p, "version": v} for _, d, p, v in cands[:room]]
