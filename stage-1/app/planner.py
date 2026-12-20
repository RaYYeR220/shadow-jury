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
import heapq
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


def make_plan(day, slots, *, policy="candidate", deployments, releases, advisories,  # pylint: disable=too-many-arguments
              exposures=None, open_exposures=None, **_):
    """The day's upgrades, best first: [{deployment_id, package, version}].

    The open exposures come either as `exposures`, a list of {deployment_id, advisory_id,
    package, fix_by, ...}, or as `open_exposures`, a read-only mapping {deployment_id:
    {advisory_id: {package, fix_by, ...}}}; with the mapping, only the deployments in their
    window are read. Nothing passed in is modified."""
    if slots <= 0:
        return []
    win = _windowed_deployments(deployments, day)
    by_deployment = _open_by_deployment(win, exposures, open_exposures)
    if policy == "reference":
        return reference(day, slots, win, releases, advisories, by_deployment)
    return candidate(day, slots, win, releases, advisories, by_deployment)


def _open_by_deployment(win, exposures, open_exposures):
    """{deployment_id: {advisory_id: exposure}} for the windowed deployments."""
    if open_exposures is not None:
        return open_exposures
    out: dict = {}
    for e in exposures or ():
        dep_id = e["deployment_id"]
        if dep_id in win:
            held = out.get(dep_id)
            if held is None:
                held = out[dep_id] = {}
            held[e["advisory_id"]] = e
    return out


class _Index:  # pylint: disable=too-few-public-methods
    """What one plan needs about packages and advisories, built once per plan and only for
    the packages it touches. Releases are indexed oldest first; `masks[i]` has a bit for each
    advisory of the package whose ranges contain release i (§3), computed by bisection."""

    def __init__(self, releases, advisories):
        self.releases, self.advisories = releases, advisories
        self.by_package: dict = {}
        for adv_id, adv in advisories.items():
            self.by_package.setdefault(adv["package"], []).append(adv_id)
        self.packages: dict = {}
        self.starts: dict = {}
        self.next_clean: dict = {}
        self.fronts: dict = {}

    def package(self, package):
        """(texts, keys, bits {advisory: bit}, masks, bits of advisories with severity > 0)."""
        info = self.packages.get(package)
        if info is None:
            texts = self.releases.get(package, ())
            keys = [_v(t) for t in texts]
            bits, masks, live = {}, [0] * len(keys), 0
            for n, adv_id in enumerate(self.by_package.get(package, ())):
                bit = 1 << n
                bits[adv_id] = bit
                adv = self.advisories[adv_id]
                if adv["severity"] > 0:
                    live |= bit
                for r in adv["ranges"]:
                    lo = 0 if r["introduced"] is None else bisect.bisect_left(keys, _v(r["introduced"]))
                    hi = len(keys) if r["fixed"] is None else bisect.bisect_left(keys, _v(r["fixed"]))
                    for i in range(lo, hi):
                        masks[i] |= bit
            info = self.packages[package] = (texts, keys, bits, masks, live)
        return info

    def frontier(self, package):
        """Release indices (oldest first) not dominated by a newer release whose covering
        advisories are a subset of theirs. A newer release with a subset of the covering
        advisories removes at least as much weight and opens at most as much, closes every
        exposure the older one closes, and wins ties; so the best version is always here."""
        front = self.fronts.get(package)
        if front is None:
            masks = self.package(package)[3]
            kept: list = []          # masks of the newer frontier releases
            front = []
            for i in range(len(masks) - 1, -1, -1):
                m = masks[i]
                if not any(k & m == k for k in kept):
                    kept.append(m)
                    front.append(i)
            front.reverse()
            self.fronts[package] = front
        return front

    def start(self, package, running):
        """Index of the oldest release newer than `running`."""
        per = self.starts.get(package)
        if per is None:
            per = self.starts[package] = {}
        st = per.get(running)
        if st is None:
            st = per[running] = bisect.bisect_right(self.package(package)[1], _v(running))
        return st

    def closer(self, adv_id, package, start):
        """Index of the oldest release from `start` on outside every range of `adv_id`."""
        nxt = self.next_clean.get(adv_id)
        if nxt is None:
            _, keys, bits, masks, _ = self.package(package)
            bit, nxt, found = bits[adv_id], [None] * (len(keys) + 1), None
            for i in range(len(keys) - 1, -1, -1):
                if not masks[i] & bit:
                    found = i
                nxt[i] = found
            self.next_clean[adv_id] = nxt
        return nxt[start]


def _windowed_deployments(deployments, day):
    weekday = day % 7
    return {d: row for d, row in deployments.items() if weekday in row["windows"]}


def reference(day, slots, win, releases, advisories, by_deployment):  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
    """§14, exactly as written. Each deployment and package gets at most one upgrade, from
    the first of its exposures in the ranking, so it is enough to keep that exposure per pair
    and rank the pairs by it."""
    index = _Index(releases, advisories)
    factor = {a: adv["severity"] * (EXPLOITED_FACTOR if adv["exploited_day"] is not None
                                    and adv["exploited_day"] <= day else 1)
              for a, adv in advisories.items()}
    best: dict = {}
    for dep_id, dep in win.items():
        held_map = by_deployment.get(dep_id)
        if not held_map:
            continue
        crit, running_of = dep["criticality"], dep["packages"]
        for adv_id, e in held_map.items():
            package = e["package"]
            running = running_of.get(package)
            if running is None:
                continue
            target = index.closer(adv_id, package, index.start(package, running))
            if target is None:
                continue
            w = crit * factor[adv_id]
            if day > e["fix_by"]:
                w *= OVERDUE_FACTOR
            key = (-w, dep_id, adv_id)
            pair = (dep_id, package)
            held = best.get(pair)
            if held is None or key < held[0]:
                best[pair] = (key, target)
    ranked = sorted((key, pair, target) for pair, (key, target) in best.items())
    return [{"deployment_id": dep_id, "package": package,
             "version": index.package(package)[0][target]}
            for _, (dep_id, package), target in ranked[:slots]]


def candidate(day, slots, win, releases, advisories, by_deployment):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements,too-many-arguments,too-many-positional-arguments
    """Grouped by deployment and package; see the module text."""
    index = _Index(releases, advisories)
    factor = {}
    for a, adv in advisories.items():
        ex = adv["exploited_day"]
        factor[a] = adv["severity"] * (EXPLOITED_FACTOR if ex is not None and ex <= day else 1)
    rank_last = day + RANK_DAYS - 1
    # Group the open exposures of windowed deployments by (deployment, package), with the
    # sum of their rank values: no upgrade of the pair removes more than that (closing an
    # exposure removes its rank value; keeping or opening one removes nothing), so it bounds
    # the pair's score from above.
    pairs: dict = {}
    for dep_id, dep in win.items():
        held_map = by_deployment.get(dep_id)
        if not held_map:
            continue
        crit = dep["criticality"]
        for adv_id, e in held_map.items():
            lo = e["fix_by"] + 1
            if lo < day:
                lo = day
            late = rank_last - lo + 1
            if late < 0:
                late = 0
            rc = crit * factor[adv_id] * (RANK_DAYS + (OVERDUE_FACTOR - 1) * late)
            key = (dep_id, e["package"])
            group = pairs.get(key)
            if group is None:
                pairs[key] = [rc, (adv_id, lo, rc)]
            else:
                group[0] += rc
                group.append((adv_id, lo, rc))
    target_last = day + TARGET_DAYS - 1
    open_cache: dict = {}
    sums_cache: dict = {}

    def span(base, fix_by, last, days):
        """`base` weight summed over day .. last (= day+days-1), x5 after `fix_by` (§11)."""
        lo = fix_by + 1
        if lo < day:
            lo = day
        late = last - lo + 1
        if late < 0:
            late = 0
        return base * (days - late + OVERDUE_FACTOR * late)

    def opening(crit, a):
        """(target value, rank value) of a new exposure to `a` opened today."""
        ck = (crit, a)
        got = open_cache.get(ck)
        if got is None:
            base = crit * factor[a]
            fb = day + _band(advisories[a]["severity"])
            got = open_cache[ck] = (span(base, fb, target_last, TARGET_DAYS),
                                    span(base, fb, rank_last, RANK_DAYS))
        return got

    def open_sums(package, crit):
        """{release index: (target, rank) values of every advisory of `package` whose ranges
        contain it, were each to open today}, for the frontier releases."""
        sk = (package, crit)
        got = sums_cache.get(sk)
        if got is None:
            masks = index.package(package)[3]
            advs = index.by_package.get(package, ())
            got = {}
            for i in index.frontier(package):
                m, t, r = masks[i], 0, 0
                while m:
                    low = m & -m
                    ot, orr = opening(crit, advs[low.bit_length() - 1])
                    t += ot
                    r += orr
                    m ^= low
                got[i] = (t, r)
            sums_cache[sk] = got
        return got

    gaps = {dep_id: _gap(dep["windows"], day) ** GAP_POWER for dep_id, dep in win.items()}
    order = sorted((-(group[0] * gaps[dep_id]), dep_id, package)
                   for (dep_id, package), group in pairs.items())
    ranked = []
    kth: list = []           # min-heap of the best `slots` exact scores so far
    packs: dict = {}

    def pack_of(package):
        """texts, keys, bits, masks, live bits, frontier, {running: first frontier position},
        [per criticality: {release index: (open target, open rank)}] of a package."""
        got = packs[package] = (index.package(package) + (index.frontier(package), {},
                                                         [None] * 6))
        return got

    for bound, dep_id, package in order:
        if len(kth) >= slots and -bound < kth[0]:
            break            # no pair from here on can enter the plan, ties included
        dep = win[dep_id]
        running = dep["packages"].get(package)
        if running is None:
            continue
        pk = packs.get(package)
        if pk is None:
            pk = pack_of(package)
        texts, keys, bits, masks, live, front, firsts, by_crit = pk
        first = firsts.get(running)
        if first is None:
            first = firsts[running] = bisect.bisect_left(
                front, bisect.bisect_right(keys, _v(running)))
        if first >= len(front):
            continue
        crit = dep["criticality"]
        held = pairs[(dep_id, package)]          # [bound, (advisory, first late day, rank)...]
        hmask = 0
        for n in range(1, len(held)):
            hmask |= bits[held[n][0]]
        # A version that only severity-0 advisories contain removes every other exposure's
        # weight and opens none of any weight: no version does better, and the newest such
        # version that closes something is the one the search below would pick.
        pick = None
        for n in range(len(front) - 1, first - 1, -1):
            i = front[n]
            m = masks[i]
            if not m & live and m & hmask != hmask:
                pick = i
                break
        if pick is not None:
            rval = 0
            for n in range(1, len(held)):
                adv_id, _, rc = held[n]
                if not m & bits[adv_id]:
                    rval += rc
        else:
            # The greatest weight removed over TARGET_DAYS among the frontier versions newer
            # than the running one that close something; the newest of equals. An exposure
            # no option contains is closed by all of them alike: only its rank value counts.
            sums = by_crit[crit]
            if sums is None:
                sums = by_crit[crit] = open_sums(package, crit)
            union = 0
            for n in range(first, len(front)):
                union |= masks[front[n]]
            plain = 0            # rank value of the exposures every option closes
            varied = []          # (bit, target value, rank value, opened target, opened rank)
            for n in range(1, len(held)):
                adv_id, lo, rc = held[n]
                bit = bits[adv_id]
                if not bit & union:
                    plain += rc
                    continue
                late = target_last - lo + 1
                if late < 0:
                    late = 0
                ot, orr = open_cache.get((crit, adv_id)) or opening(crit, adv_id)
                varied.append((bit, crit * factor[adv_id]
                               * (TARGET_DAYS + (OVERDUE_FACTOR - 1) * late), rc, ot, orr))
            open_any = len(varied) < len(held) - 1  # some exposure every option closes
            best = None
            for n in range(first, len(front)):
                i = front[n]
                m = masks[i]
                tval, rval = sums[i]
                tval, rval = -tval, plain - rval
                closed = open_any
                for bit, tv, rv, ot, orr in varied:
                    if m & bit:          # still inside: stays open, opens nothing new
                        tval += ot
                        rval += orr
                    else:
                        closed = True
                        tval += tv
                        rval += rv
                if closed and (best is None or tval >= best[0]):   # newer wins ties
                    best = (tval, rval, i)
            if best is None:
                continue
            _, rval, pick = best
        score = rval * gaps[dep_id]
        ranked.append((-score, dep_id, package, texts[pick]))
        if len(kth) < slots:
            heapq.heappush(kth, score)
        elif score > kth[0]:
            heapq.heapreplace(kth, score)
    ranked.sort()
    plan = [{"deployment_id": d, "package": p, "version": v} for _, d, p, v in ranked[:slots]]
    if len(plan) < slots:
        done = {(d, p) for _, d, p, _ in ranked}
        plan += _spare(day, slots - len(plan), win, index, done)
    return plan


def _spare(day, room, win, index, done):  # pylint: disable=too-many-locals
    """Upgrades for spare slots: see the module text."""
    clean: dict = {}
    cands = []
    for dep_id, dep in win.items():
        reach = dep["criticality"] * _gap(dep["windows"], day)
        for package, running in dep["packages"].items():
            if (dep_id, package) in done:
                continue
            found = clean.get(package)
            if found is None:
                texts, keys, _, masks, _ = index.package(package)
                newest = -1
                for i in range(len(keys) - 1, -1, -1):
                    if not masks[i]:
                        newest = i
                        break
                found = clean[package] = (newest, texts[newest] if newest >= 0 else None,
                                          len(index.by_package.get(package, ())) + 1)
            newest, text, weight = found
            if newest < 0 or index.start(package, running) > newest:
                continue
            cands.append((-reach * weight, dep_id, package, text))
    cands.sort()
    return [{"deployment_id": d, "package": p, "version": v} for _, d, p, v in cands[:room]]
