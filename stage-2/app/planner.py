"""The plan's decisions (spec §10, §11, §14; stage 2 "Plans", "Yanked releases", "Freezes",
"A starting policy"): which upgrades go on a day's plan.

`make_plan` is called by the core (`app/planning.py`) with the live state, read-only; the
core's guard then holds the result to rules 3 and 4 of §1. A package is the pair
(ecosystem, name) everywhere here. Two policies, chosen at start-up by `PLANNER`:

reference  The starting policy, exactly as written for stage 2: rank each open, closable
           exposure on a deployment in its window and not frozen by weight on the plan's day
           (ties: deployment_id, then advisory_id) and walk the whole list. A deployment and
           package not yet planned gets the oldest released, unyanked version newer than the
           running one that lies outside every range of that advisory and keeps the plan
           within `slots` slots; an exposure no such version closes is passed over.

candidate  The quarter's loss (§11) is the sum over days of the weights of the exposures that
           hold after each day's plan, and slots are scarce. A slot is one upgrade of a
           `plain` package, or every upgrade of one `wren`, `heron` or `crane` package to one
           version, on however many deployments (stage 2, "Plans"). So the candidate chooses
           slots, not upgrades:
           * per deployment and package, each version newer than the running one is valued
             as in stage 1: the weight it removes over the next RANK_DAYS days (exposures it
             closes, minus the ones it would open, §9), scaled by GAP_POWER of the days until
             the deployment's next window (a deployment not upgraded today waits that long);
             the version a deployment prefers is the one removing the most weight over the
             next TARGET_DAYS days, newest on a tie.
           * a slot's value is what it adds over the slots already chosen: for a shared
             version, the sum over every deployment that would move to it; slots are chosen
             greedily by that value until `slots` are taken or none adds anything.
           * rule 4: while slots remain, every deployment and package some upgrade would still
             close an exposure for is planned, at no slot cost when a chosen version closes it.
           * a chosen shared version also moves, at no slot cost, windowed deployments that
             run the package behind it with no open exposure of it, when no advisory of
             weight contains that version: they leave older versions that later advisories
             reach first.
           * spare slots: as in stage 1, packages behind move to the newest release outside
             every published range, best first by criticality x (advisories + 1) x days to
             the next window, summed over the deployments a shared version moves.
           Speed: pairs are only evaluated once their package (or, for plain, the pair) may
           still enter the plan by an exact upper bound; this changes no decision.
"""
from __future__ import annotations

import bisect
import heapq
from functools import lru_cache

from . import versions
from .rules import EXPLOITED_FACTOR, FIX_BANDS, OVERDUE_FACTOR

PLAIN = "plain"
TARGET_DAYS = 30
RANK_DAYS = 7
GAP_POWER = 0.2
GROUP_VALUE = True       # a shared slot is worth the sum over the deployments it moves
PREF = "target"          # which version a deployment prefers: "target" or "rank"
FREE_RIDE = True         # also move unexposed deployments to a chosen clean version

_ORDER = None


def set_order(order) -> None:
    """Use `order(ecosystem, text)` as the version order (tests and the lab)."""
    global _ORDER  # pylint: disable=global-statement
    _ORDER = order
    _v.cache_clear()


@lru_cache(maxsize=131072)
def _v(ecosystem: str, text: str):
    if _ORDER is not None:
        return _ORDER(ecosystem, text)
    return versions.key(ecosystem, text)


def _band(severity: int) -> int:
    for floor, days in FIX_BANDS:
        if severity >= floor:
            return days
    return FIX_BANDS[-1][1]


def _gap(windows, day) -> int:
    for k in range(1, 8):
        if (day + k) % 7 in windows:
            return k
    return 7


def _pk(row):
    return (row.get("ecosystem") or PLAIN, row["package"])


def make_plan(day, slots, *, policy="candidate", deployments, releases, advisories,  # pylint: disable=too-many-arguments
              exposures=None, open_exposures=None, frozen=(), **_):
    """The day's upgrades: [{deployment_id, ecosystem, package, version}].

    `deployments[d]["packages"]` maps (ecosystem, package) to the running version text;
    `releases` maps (ecosystem, package) to its unyanked release texts, oldest first;
    advisories and exposures name `ecosystem` and `package`. The open exposures come either
    as `exposures`, a list of rows with deployment_id and advisory_id, or as `open_exposures`,
    {deployment_id: {advisory_id: row}}. `frozen` holds the deployments frozen on `day`.
    Nothing passed in is modified."""
    if slots <= 0:
        return []
    weekday = day % 7
    win = {d: row for d, row in deployments.items()
           if weekday in row["windows"] and d not in frozen}
    by_deployment = _open_by_deployment(win, exposures, open_exposures)
    index = _Index(releases, advisories)
    if policy == "reference":
        return reference(day, slots, win, index, advisories, by_deployment)
    return candidate(day, slots, win, index, advisories, by_deployment)


def _open_by_deployment(win, exposures, open_exposures):
    """{deployment_id: {advisory_id: exposure}}."""
    if open_exposures is not None:
        return open_exposures
    out: dict = {}
    for e in exposures or ():
        dep_id = e["deployment_id"]
        if dep_id in win:
            out.setdefault(dep_id, {})[e["advisory_id"]] = e
    return out


class _Index:
    """What one plan needs about packages and advisories, built once per plan and only for
    the packages it touches. Releases are indexed oldest first, one per version (§3, stage 2:
    two texts of the same version are one version); `masks[i]` has a bit for each advisory
    of the package whose ranges contain release i, computed by bisection."""

    def __init__(self, releases, advisories):
        self.releases, self.advisories = releases, advisories
        self.by_package: dict = {}
        for adv_id, adv in advisories.items():
            self.by_package.setdefault(_pk(adv), []).append(adv_id)
        self.packages: dict = {}
        self.starts: dict = {}
        self.next_clean: dict = {}
        self.fronts: dict = {}

    def package(self, pk):
        """(texts, keys, bits {advisory: bit}, masks, bits of advisories with severity > 0)."""
        info = self.packages.get(pk)
        if info is None:
            eco = pk[0]
            texts, keys = [], []
            for t in self.releases.get(pk, ()):
                k = _v(eco, t)
                if keys and k <= keys[-1]:
                    continue                   # the same version written again
                texts.append(t)
                keys.append(k)
            bits, masks, live = {}, [0] * len(keys), 0
            for n, adv_id in enumerate(self.by_package.get(pk, ())):
                bit = 1 << n
                bits[adv_id] = bit
                adv = self.advisories[adv_id]
                if adv["severity"] > 0:
                    live |= bit
                for r in adv["ranges"]:
                    lo = 0 if r["introduced"] is None else bisect.bisect_left(keys, _v(eco, r["introduced"]))
                    hi = len(keys) if r["fixed"] is None else bisect.bisect_left(keys, _v(eco, r["fixed"]))
                    for i in range(lo, hi):
                        masks[i] |= bit
            info = self.packages[pk] = (texts, keys, bits, masks, live)
        return info

    def frontier(self, pk):
        """Release indices (oldest first) not dominated by a newer release whose covering
        advisories are a subset of theirs: such a newer release closes every exposure the
        older one closes, opens at most as much, and moves every deployment the older one
        can; so the best version for a deployment, or for a shared slot, is always here."""
        front = self.fronts.get(pk)
        if front is None:
            masks = self.package(pk)[3]
            kept: list = []
            front = []
            for i in range(len(masks) - 1, -1, -1):
                m = masks[i]
                if not any(k & m == k for k in kept):
                    kept.append(m)
                    front.append(i)
            front.reverse()
            self.fronts[pk] = front
        return front

    def start(self, pk, running):
        """Index of the oldest release newer than `running`."""
        per = self.starts.get(pk)
        if per is None:
            per = self.starts[pk] = {}
        st = per.get(running)
        if st is None:
            st = per[running] = bisect.bisect_right(self.package(pk)[1], _v(pk[0], running))
        return st

    def closer(self, adv_id, pk, start):
        """Index of the oldest release from `start` on outside every range of `adv_id`."""
        nxt = self.next_clean.get(adv_id)
        if nxt is None:
            _, keys, bits, masks, _ = self.package(pk)
            bit, nxt, found = bits[adv_id], [None] * (len(keys) + 1), None
            for i in range(len(keys) - 1, -1, -1):
                if not masks[i] & bit:
                    found = i
                nxt[i] = found
            self.next_clean[adv_id] = nxt
        return nxt[start]


def _upgrade(dep_id, pk, text):
    return {"deployment_id": dep_id, "ecosystem": pk[0], "package": pk[1], "version": text}


def reference(day, slots, win, index, advisories, by_deployment):  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,too-many-branches
    """The starting policy, exactly as written (stage 2)."""
    factor = {}
    rows = []
    for dep_id, dep in win.items():
        held_map = by_deployment.get(dep_id)
        if not held_map:
            continue
        crit, running_of = dep["criticality"], dep["packages"]
        for adv_id, e in held_map.items():
            pk = _pk(e)
            running = running_of.get(pk)
            if running is None:
                continue
            start = index.start(pk, running)
            if index.closer(adv_id, pk, start) is None:
                continue
            f = factor.get(adv_id)
            if f is None:
                adv = advisories[adv_id]
                ex = adv["exploited_day"]
                f = factor[adv_id] = adv["severity"] * (
                    EXPLOITED_FACTOR if ex is not None and ex <= day else 1)
            w = crit * f
            if day > e["fix_by"]:
                w *= OVERDUE_FACTOR
            rows.append((-w, dep_id, adv_id, pk, start))
    rows.sort()
    used = 0
    shared: dict = {}          # non-plain package -> sorted release indices on the plan
    done = set()
    plan = []
    for _, dep_id, adv_id, pk, start in rows:
        pair = (dep_id, pk)
        if pair in done:
            continue
        if used < slots:
            i = index.closer(adv_id, pk, start)
            if pk[0] == PLAIN:
                used += 1
            else:
                held = shared.setdefault(pk, [])
                at = bisect.bisect_left(held, i)
                if at == len(held) or held[at] != i:
                    held.insert(at, i)
                    used += 1
        else:
            held = shared.get(pk)
            if not held:
                continue
            masks, bit = index.package(pk)[3], index.package(pk)[2][adv_id]
            i = None
            for j in held[bisect.bisect_left(held, start):]:
                if not masks[j] & bit:
                    i = j
                    break
            if i is None:
                continue
        done.add(pair)
        plan.append(_upgrade(dep_id, pk, index.package(pk)[0][i]))
    return plan


def candidate(day, slots, win, index, advisories, by_deployment):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements,too-many-arguments,too-many-positional-arguments
    """Slots chosen greedily by the weight they remove; see the module text."""
    factor = {}
    for a, adv in advisories.items():
        ex = adv["exploited_day"]
        factor[a] = adv["severity"] * (EXPLOITED_FACTOR if ex is not None and ex <= day else 1)
    rank_last = day + RANK_DAYS - 1
    target_last = day + TARGET_DAYS - 1
    gaps = {dep_id: _gap(dep["windows"], day) ** GAP_POWER for dep_id, dep in win.items()}

    # The open exposures of windowed deployments, by (deployment, package).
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
            key = (dep_id, e.get("ecosystem") or PLAIN, e["package"])
            group = pairs.get(key)
            if group is None:
                pairs[key] = [(adv_id, lo, rc)]
            else:
                group.append((adv_id, lo, rc))

    open_cache: dict = {}
    sums_cache: dict = {}

    def span(base, fix_by, last, days):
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

    def open_sums(pk, crit):
        sk = (pk, crit)
        got = sums_cache.get(sk)
        if got is None:
            masks = index.package(pk)[3]
            advs = index.by_package.get(pk, ())
            got = {}
            for i in index.frontier(pk):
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

    # Each pair's options: the frontier versions newer than the running one that close at
    # least one of its exposures, each with (preference, value). A pair is evaluated only when
    # its package (or, for plain, the pair itself) may still enter the plan: no option of a
    # pair removes more than the sum of its exposures' rank values (closing one removes its
    # rank value; keeping or opening one removes nothing), so that sum bounds what the pair
    # adds to any slot, and a package's sum bounds each of its shared slots.
    options: dict = {}       # pair -> {release index: (pref, value)}
    packs: dict = {}         # package -> (bits, masks, frontier, {running: first}, sums by crit)

    def evaluate(dep_id, pk, held):
        dep = win[dep_id]
        running = dep["packages"].get(pk)
        if running is None:
            return None
        pack = packs.get(pk)
        if pack is None:
            info = index.package(pk)
            pack = packs[pk] = (info[2], info[3], index.frontier(pk), {}, {})
        bits, masks, front, firsts, by_crit = pack
        first = firsts.get(running)
        if first is None:
            first = firsts[running] = bisect.bisect_left(front, index.start(pk, running))
        if first >= len(front):
            return None
        crit = dep["criticality"]
        sums = by_crit.get(crit)
        if sums is None:
            sums = by_crit[crit] = open_sums(pk, crit)
        g = gaps[dep_id]
        union = 0
        for n in range(first, len(front)):
            union |= masks[front[n]]
        plain_r = 0
        varied = []
        for adv_id, lo, rc in held:
            bit = bits[adv_id]
            if not bit & union:
                plain_r += rc
                continue
            late = target_last - lo + 1
            if late < 0:
                late = 0
            ot, orr = open_cache.get((crit, adv_id)) or opening(crit, adv_id)
            varied.append((bit, crit * factor[adv_id]
                           * (TARGET_DAYS + (OVERDUE_FACTOR - 1) * late), rc, ot, orr))
        open_any = len(varied) < len(held)
        opts = {}
        for n in range(first, len(front)):
            i = front[n]
            m = masks[i]
            tval, rval = sums[i]
            tval, rval = -tval, plain_r - rval
            closed = open_any
            for bit, tv, rv, ot, orr in varied:
                if m & bit:
                    tval += ot
                    rval += orr
                else:
                    closed = True
                    tval += tv
                    rval += rv
            if closed:
                opts[i] = ((tval, i) if PREF == "target" else (rval * g, i), rval * g)
        if not opts:
            return None
        options[(dep_id, pk)] = opts
        return opts

    members: dict = {}       # slot -> [pair]; a slot is (deployment or None, package, index or None)
    cur: dict = {}           # pair -> (pref, value, release index) assigned so far
    chosen: dict = {}        # non-plain package -> set of chosen release indices
    used = 0

    def pick_of(slot, pair):
        opts = options[pair]
        if slot[2] is None:
            best = max(opts.items(), key=lambda kv: kv[1][0])
            return best[0], best[1]
        return slot[2], opts[slot[2]]

    def gain(slot):
        total = 0
        for pair in members[slot]:
            i, (pref, val) = pick_of(slot, pair)
            have = cur.get(pair)
            if have is None:
                add = val
            elif pref > have[0]:
                add = val - have[1]
            else:
                continue
            if GROUP_VALUE:
                total += add
            elif add > total:
                total = add
        return total

    def tie(slot):
        return (slot[0] or "", slot[1], -1 if slot[2] is None else slot[2])

    # Unevaluated entries: a shared package (kind 1) or a plain pair (kind 2), keyed by bound.
    by_package: dict = {}
    heap = []
    for (dep_id, eco, name), held in pairs.items():
        bound = 0
        for _, _, rc in held:
            bound += rc
        bound *= gaps[dep_id]
        if eco == PLAIN:
            heap.append((-bound, (dep_id, (eco, name), -2), 2, (dep_id, (eco, name), held)))
        else:
            got = by_package.get((eco, name))
            if got is None:
                by_package[(eco, name)] = got = [0, []]
            got[0] += bound
            got[1].append((dep_id, held))
    for pk, (bound, _) in by_package.items():
        heap.append((-bound, ("", pk, -2), 1, pk))
    heapq.heapify(heap)

    def open_package(pk):
        """Evaluate every pair of `pk`; returns its shared slots."""
        made = []
        for dep_id, held in by_package[pk][1]:
            opts = evaluate(dep_id, pk, held)
            if opts:
                for i in opts:
                    slot = (None, pk, i)
                    got = members.get(slot)
                    if got is None:
                        members[slot] = got = []
                        made.append(slot)
                    got.append((dep_id, pk))
        return made

    def open_pair(dep_id, pk, held):
        if evaluate(dep_id, pk, held):
            slot = (dep_id, pk, None)
            members[slot] = [(dep_id, pk)]
            return [slot]
        return []

    while used < slots and heap:
        _, _, kind, payload = heapq.heappop(heap)
        if kind:
            made = open_package(payload) if kind == 1 else open_pair(*payload)
            for slot in made:
                heapq.heappush(heap, (-gain(slot), tie(slot), 0, slot))
            continue
        slot = payload
        g = gain(slot)
        if heap and g < -heap[0][0]:
            heapq.heappush(heap, (-g, tie(slot), 0, slot))
            continue
        if g <= 0:
            break
        used += 1
        if slot[2] is not None:
            chosen.setdefault(slot[1], set()).add(slot[2])
        for pair in members[slot]:
            i, (pref, val) = pick_of(slot, pair)
            have = cur.get(pair)
            if have is None or pref > have[0]:
                cur[pair] = (pref, val, i)

    if used < slots:         # every pair is needed below: evaluate the rest
        for _, _, kind, payload in heap:
            if kind == 1:
                open_package(payload)
            elif kind == 2:
                open_pair(*payload)

    # Rule 4: with slots left, every pair some upgrade would close an exposure for is planned.
    if used < slots:
        rest = [pair for pair in options if pair not in cur]
        late = []
        for pair in rest:
            opts = options[pair]
            free = [i for i in opts if i in chosen.get(pair[1], ())]
            if free:
                i = max(free, key=lambda j: opts[j][0])
                cur[pair] = (opts[i][0], opts[i][1], i)
            else:
                i = max(opts, key=lambda j: opts[j][0])
                late.append((-opts[i][1], pair[0], pair[1], i, pair))
        late.sort()
        for _, _, pk, i, pair in late:
            if used >= slots:
                break
            if pk[0] == PLAIN:
                used += 1
            elif i not in chosen.get(pk, ()):
                opts = options[pair]
                free = [j for j in opts if j in chosen.get(pk, ())]
                if free:
                    i = max(free, key=lambda j: opts[j][0])
                else:
                    chosen.setdefault(pk, set()).add(i)
                    used += 1
            cur[pair] = (options[pair][i][0], options[pair][i][1], i)

    if FREE_RIDE and chosen:
        _free_ride(win, index, cur, chosen)
    plan = [_upgrade(dep_id, pk, index.package(pk)[0][c[2]])
            for (dep_id, pk), c in sorted(cur.items(), key=lambda kv: (-kv[1][1], kv[0]))]
    if used < slots:
        plan += _spare(day, slots - used, win, index, cur, chosen)
    return plan


def _free_ride(win, index, cur, chosen):
    """Deployments a chosen shared version moves at no slot cost: those running the package
    behind it with no open exposure of it, when no advisory of weight contains the version."""
    for dep_id, dep in win.items():
        for pk, running in dep["packages"].items():
            got = chosen.get(pk)
            if not got or (dep_id, pk) in cur:
                continue
            masks, live = index.package(pk)[3], index.package(pk)[4]
            start = index.start(pk, running)
            best = None
            for i in got:
                if i >= start and not masks[i] & live and (best is None or i > best):
                    best = i
            if best is not None:
                cur[(dep_id, pk)] = (None, 0, best)


def _spare(day, room, win, index, done, chosen):  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
    """Upgrades for spare slots: see the module text."""
    clean: dict = {}
    groups: dict = {}         # slot -> [value, [(dep_id, pk)]]
    for dep_id, dep in win.items():
        reach = dep["criticality"] * _gap(dep["windows"], day)
        for pk, running in dep["packages"].items():
            if (dep_id, pk) in done:
                continue
            found = clean.get(pk)
            if found is None:
                texts, keys, _, masks, _ = index.package(pk)
                newest = -1
                for i in range(len(keys) - 1, -1, -1):
                    if not masks[i]:
                        newest = i
                        break
                found = clean[pk] = (newest, len(index.by_package.get(pk, ())) + 1)
            newest, weight = found
            if newest < 0 or index.start(pk, running) > newest:
                continue
            slot = (dep_id, pk) if pk[0] == PLAIN else (None, pk)
            group = groups.get(slot)
            if group is None:
                group = groups[slot] = [0, []]
            group[0] += reach * weight
            group[1].append((dep_id, pk))
    plan = []
    for slot, (_, who) in sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[0][0] or "", kv[0][1])):
        pk = slot[1]
        newest = clean[pk][0]
        free = pk[0] != PLAIN and newest in chosen.get(pk, ())
        if not free:
            if room <= 0:
                continue
            room -= 1
        plan += [_upgrade(dep_id, pk, index.package(pk)[0][newest]) for dep_id, pk in who]
    return plan
