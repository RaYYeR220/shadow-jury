"""The plan's decisions (spec §10, §11, §14; stage 2 "Plans", "Yanked releases", "Freezes";
stage 3 "Requirements", "Plans", "A starting policy"): which upgrades go on a day's plan.

`make_plan` is called by the core (`app/planning.py`) with the live state, read-only; the
core's guard then holds the result to rules 3 and 4 of §1. A package is the pair
(ecosystem, name) everywhere here. Rule 3 now includes requirements (R3-4): once a
deployment's upgrades are carried out together, every requirement of an upgraded package
holds, and every requirement on one. Rule 4 asks for sets of upgrades of one deployment
(R3-5). Two policies, chosen at start-up by `PLANNER`:

reference  The starting policy, exactly as written for stage 3 (R3-9, R3-11): rank each open,
           closable exposure on a deployment in its window and not frozen by weight on the
           plan's day (ties: deployment_id, then advisory_id) and walk the list. A deployment
           and package not yet planned gets the oldest released, unyanked version newer than
           the running one that lies outside every range of that advisory and that rule 3
           allows; when a walk adds an upgrade, walk again. When a walk adds nothing, the
           first exposure some set closes gets a set with the fewest upgrades (first found
           in `world_3.World.closing`'s order), and the walks go on; stop when there is none.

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
             next TARGET_DAYS days, newest on a tie. Where a requirement can bind the
             package on the deployment, only versions rule 3 allows alone are candidates.
           * a slot's value is what it adds over the slots already chosen: for a shared
             version, the sum over every deployment that would move to it and that rule 3
             lets move with its other upgrades; slots are chosen greedily by that value until
             `slots` are taken or none adds anything.
           * rule 4: while slots remain, every deployment and package some upgrade would still
             close an exposure for is planned, at no slot cost when a chosen version closes it;
             then the reference's walks add the sets of upgrades rule 4 still asks for.
           * a chosen shared version also moves, at no slot cost, windowed deployments that
             run the package behind it with no upgrade of it planned, when no advisory of
             weight contains that version and rule 3 allows it: they leave older versions
             that later advisories reach first.
           * spare slots: as in stage 1, packages behind move to the newest release outside
             every published range when rule 3 allows it, best first by criticality x
             (advisories + 1) x days to the next window, summed over the deployments a shared
             version moves; then rule 4's walks once more.
           Speed: pairs are only evaluated once their package (or, for plain, the pair) may
           still enter the plan by an exact upper bound; this changes no decision.
"""
from __future__ import annotations

import bisect
import heapq
from collections import deque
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
SETS = True              # the greedy also weighs sets of upgrades rule 3 needs together
SET_TRIES = 2            # blocked versions per deployment and package tried as a set
MOVE_CAP = 0             # most deployments a free ride or spare slot moves per version (0: all)
RECENT_DAYS = 3          # skip a pair planned this many days ago and not yet seen moved
SEARCH_LIMIT = 400       # sets visited per such search (the reference's search is exact)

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
              exposures=None, open_exposures=None, frozen=(), requires=None, planned=None,
              **_):
    """The day's upgrades: [{deployment_id, ecosystem, package, version}].

    `deployments[d]["packages"]` maps (ecosystem, package) to the running version text;
    `releases` maps (ecosystem, package) to its unyanked release texts, oldest first;
    advisories and exposures name `ecosystem` and `package`. The open exposures come either
    as `exposures`, a list of rows with deployment_id and advisory_id, or as `open_exposures`,
    {deployment_id: {advisory_id: row}}. `frozen` holds the deployments frozen on `day`.
    `requires` maps (ecosystem, package) to {version key: (((ecosystem, package), range), ...)}
    for every release, yanked ones included (stage 3); a release missing from it requires
    nothing. Nothing passed in is modified."""
    if slots <= 0:
        return []
    weekday = day % 7
    win = {d: row for d, row in deployments.items()
           if weekday in row["windows"] and d not in frozen}
    by_deployment = _open_by_deployment(win, exposures, open_exposures)
    index = _Index(releases, advisories)
    state = _Plan(slots, win, index, _Reqs(requires))
    state.planned = planned or {}
    if policy == "reference":
        reference(day, state, advisories, by_deployment)
    else:
        candidate(day, state, advisories, by_deployment)
    return state.upgrades()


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
            if adv.get("withdrawn_day") is None:     # a withdrawn advisory covers nothing
                self.by_package.setdefault(_pk(adv), []).append(adv_id)
        self.packages: dict = {}
        self.starts: dict = {}
        self.next_clean: dict = {}
        self.fronts: dict = {}
        self.closers: dict = {}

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


def _accepted(e, day):
    """Whether an open exposure is accepted on `day` (stage 4, "Accepted risk")."""
    acc = e.get("accepted_until")
    return acc is not None and acc >= day


def _span(base, fix_by, first, last):
    """The weight `base` sums to over days first..last, x OVERDUE_FACTOR after `fix_by`."""
    if last < first:
        return 0
    late = last - max(first, fix_by + 1) + 1
    return base * (last - first + 1 + (OVERDUE_FACTOR - 1) * (late if late > 0 else 0))


def _upgrade(dep_id, pk, text):
    return {"deployment_id": dep_id, "ecosystem": pk[0], "package": pk[1], "version": text}


class _Reqs:  # pylint: disable=too-few-public-methods
    """What each release requires (stage 3, "Requirements"), ranges parsed once per plan."""

    def __init__(self, requires):
        self.requires = requires or {}
        self.cache: dict = {}

    def needs(self, pk, key):
        """((required package, low key or None, high key or None), ...) of the release of
        `pk` whose version key is `key` (None: not running, requires nothing)."""
        ck = (pk, key)
        got = self.cache.get(ck)
        if got is None:
            per = self.requires.get(pk)
            raw = per.get(key, ()) if per and key is not None else ()
            got = tuple((dep, None if r["introduced"] is None else _v(dep[0], r["introduced"]),
                         None if r["fixed"] is None else _v(dep[0], r["fixed"]))
                        for dep, r in raw)
            self.cache[ck] = got
        return got

    def any(self, pk):
        return bool(self.requires.get(pk))


class _Dep:
    """One deployment within a plan: what it runs, what the plan upgrades on it (`ups`:
    package -> release index) and rule 3's requirement check (stage 3, "Plans")."""

    def __init__(self, dep_id, row, index, reqs):
        self.dep_id, self.row, self.index, self.reqs = dep_id, row, index, reqs
        self.running = row["packages"]
        self.ups: dict = {}
        self.stamp = 0               # bumped whenever `ups` changes
        self._rkeys: dict = {}
        self._holders = None
        self._pos: dict = {}
        self._rev_map: dict = {}
        self._rev_stamp = -1

    def rkey(self, pk):
        """Version key of what the deployment runs of `pk` (None: it does not run it)."""
        k = self._rkeys.get(pk, ())
        if k == ():
            t = self.running.get(pk)
            k = self._rkeys[pk] = None if t is None else _v(pk[0], t)
        return k

    def after(self, pk, extra, ups=None):
        i = extra.get(pk)
        if i is None:
            i = (self.ups if ups is None else ups).get(pk)
        if i is not None:
            return self.index.package(pk)[1][i]
        return self.rkey(pk)

    def holders(self):
        """{package: [(package whose running release requires it, low, high, position)]}; a
        position orders requirements as the deployment lists its packages, then as each
        release lists its requirements."""
        if self._holders is None:
            got: dict = {}
            self._pos = {pk: n for n, pk in enumerate(self.running)}
            for pk in self.running:
                for n, (dep, lo, hi) in enumerate(self.reqs.needs(pk, self.rkey(pk))):
                    got.setdefault(dep, []).append((pk, lo, hi, (self._pos[pk], n)))
            self._holders = got
        return self._holders

    def touched(self, pk):
        """Whether a requirement may bind an upgrade of `pk` here: some release of it requires
        something, or what the deployment runs, or will run under the plan, requires it."""
        if self.reqs.any(pk) or pk in self.holders():
            return True
        for m, i in self.ups.items():
            if m != pk and self.reqs.any(m):
                for dep, _, _ in self.reqs.needs(m, self.index.package(m)[1][i]):
                    if dep == pk:
                        return True
        return False

    def alone(self, pk, i):
        """Whether rule 3's requirements allow moving `pk` to release i with no other upgrade
        of this deployment (the same answer as `broken({pk: i}, {}) is None`)."""
        k = self.index.package(pk)[1][i]
        for h, lo, hi, _ in self.holders().get(pk, ()):
            if h != pk and ((lo is not None and k < lo) or (hi is not None and k >= hi)):
                return False
        rkey = self.rkey
        for dep, lo, hi in self.reqs.needs(pk, k):
            kd = k if dep == pk else rkey(dep)
            if kd is None or (lo is not None and kd < lo) or (hi is not None and kd >= hi):
                return False
        return True

    def _rev(self):
        """{package: [(planned package requiring it, low, high, position)]}, for the plan's
        upgrades of this deployment as they stand (rebuilt when they change)."""
        if self._rev_stamp != self.stamp:
            self.holders()
            pos = self._pos
            package = self.index.package
            got: dict = {}
            for u, i in self.ups.items():
                for n, (dep, lo, hi) in enumerate(self.reqs.needs(u, package(u)[1][i])):
                    got.setdefault(dep, []).append((u, lo, hi, (pos[u], n)))
            self._rev_map, self._rev_stamp = got, self.stamp
        return self._rev_map

    def broken(self, extra, ups=None):
        if ups is not None:
            return self.broken_full(extra, ups)
        # The plan's upgrades of the deployment already hold together (every change to them
        # is checked), so only requirements of or on a package in `extra` can fail: the same
        # failures as `broken_full`, found without reading every planned upgrade.
        hold = self.holders()
        pos = self._pos
        package = self.index.package
        ups = self.ups
        rkey = self.rkey
        needs = self.reqs.needs
        rev = self._rev()
        best = None
        for e, i in extra.items():
            ke = package(e)[1][i]
            for n, (dep, lo, hi) in enumerate(needs(e, ke)):
                j = extra.get(dep)
                if j is None:
                    j = ups.get(dep)
                kd = rkey(dep) if j is None else package(dep)[1][j]
                if kd is None or (lo is not None and kd < lo) or (hi is not None and kd >= hi):
                    at = (pos[e], n)
                    if best is None or at < best[0]:
                        best = (at, (e, dep, lo, hi))
                    break
            for u, lo, hi, at in rev.get(e, ()):
                if u in extra:
                    continue
                if (lo is not None and ke < lo) or (hi is not None and ke >= hi):
                    if best is None or at < best[0]:
                        best = (at, (u, e, lo, hi))
            for h, lo, hi, at in hold.get(e, ()):
                if h in ups or h in extra:
                    continue
                if (lo is not None and ke < lo) or (hi is not None and ke >= hi):
                    if best is None or at < best[0]:
                        best = (at, (h, e, lo, hi))
        return None if best is None else best[1]

    def broken_full(self, extra, ups=None):
        """The first requirement of or on a moved package that fails once the plan's upgrades
        of this deployment (or `ups`) and `extra` are carried out together, as (holder,
        required, low, high); None when every one holds (rule 3, R3-4). First: as the
        deployment lists the holders, then as the holder's release lists its requirements
        (the order `world_3.World.broken` reads them in)."""
        if ups is None:
            ups = self.ups
        hold = self.holders()
        pos = self._pos
        package = self.index.package
        moved = {m: package(m)[1][i] for m, i in ups.items()}
        for m, i in extra.items():
            moved[m] = package(m)[1][i]
        rkey = self.rkey
        needs = self.reqs.needs
        best = None
        for m, k in moved.items():
            for n, (dep, lo, hi) in enumerate(needs(m, k)):
                kd = moved[dep] if dep in moved else rkey(dep)
                if kd is None or (lo is not None and kd < lo) or (hi is not None and kd >= hi):
                    at = (pos[m], n)
                    if best is None or at < best[0]:
                        best = (at, (m, dep, lo, hi))
                    break
            found = hold.get(m)
            if not found:
                continue
            for h, lo, hi, at in found:
                if h in moved:
                    continue
                if (lo is not None and k < lo) or (hi is not None and k >= hi):
                    if best is None or at < best[0]:
                        best = (at, (h, m, lo, hi))
        return None if best is None else best[1]


class _Plan:
    """A plan being built: its upgrades per deployment, the slots they take (stage 2,
    "Plans": one per plain upgrade, one per non-plain package and version) and rule 3."""

    def __init__(self, slots, win, index, reqs):
        self.slots, self.win, self.index, self.reqs = slots, win, index, reqs
        self.used = 0
        self.shared: dict = {}       # non-plain package -> set of release indices on the plan
        self.deps: dict = {}
        self.order: list = []        # (deployment, package, release index), in order added
        self.holder_memo: dict = {}
        self.failed: dict = {}       # (deployment, package) -> (stamp, targets no set reaches)

    def dep(self, dep_id):
        got = self.deps.get(dep_id)
        if got is None:
            got = self.deps[dep_id] = _Dep(dep_id, self.win[dep_id], self.index, self.reqs)
        return got

    def cost(self, changes):
        c = 0
        shared = self.shared
        for pk, i in changes.items():
            if pk[0] == PLAIN:
                c += 1
            else:
                got = shared.get(pk)
                if got is None or i not in got:
                    c += 1
        return c

    def allows(self, dep_id, changes):
        """Rule 3: `changes` may join the plan together (slots and requirements)."""
        if self.used + len(changes) > self.slots and \
                self.used + self.cost(changes) > self.slots:
            return False
        d = self.dep(dep_id)
        if len(changes) == 1:
            for pk in changes:
                if not d.touched(pk):
                    return True
        return d.broken(changes) is None

    def add(self, dep_id, changes):
        self.used += self.cost(changes)
        d = self.dep(dep_id)
        d.stamp += 1
        for pk, i in sorted(changes.items()):
            d.ups[pk] = i
            if pk[0] != PLAIN:
                self.shared.setdefault(pk, set()).add(i)
            self.order.append((dep_id, pk, i))

    def newer(self, dep_id, pk):
        d = self.dep(dep_id)
        running = d.running.get(pk)
        if running is None:
            return range(0)
        return range(self.index.start(pk, running), len(self.index.package(pk)[1]))

    def single(self, dep_id, pk, candidates):
        """The first release index of `candidates` rule 3 lets join the plan alone."""
        d = self.dep(dep_id)
        if pk in d.ups:
            return None
        for i in candidates:
            if self.allows(dep_id, {pk: i}):
                return i
        return None

    def search(self, dep_id, pk, targets, limit=None):
        """A set of upgrades of `dep_id` with the fewest upgrades that moves `pk` to one of
        `targets` and that rule 3 lets join the plan together, or None. Breadth first: a
        requirement left broken is mended by moving the required package into its range or
        the requiring package to a newer release (oldest first, each package at most once);
        every set rule 3 allows is reached that way, and a set's slots only grow with it.
        Among sets of one size the first found wins: targets in the order given, then
        mends in that order."""
        d = self.dep(dep_id)
        if pk in d.ups or not targets:
            return None
        # A target no set reaches stays so while the deployment's upgrades are unchanged
        # (see `_walks`); every node of a search holds exactly one target, so leaving such
        # targets out changes neither the answer nor the order sets are found in.
        known = self.failed.get((dep_id, pk))
        if known is not None and known[0] == d.stamp:
            targets = [t for t in targets if t not in known[1]]
            if not targets:
                return None
        keys = self.index.package
        # Pruning pays for exhaustive searches; a bounded one (the candidate's) keeps the
        # nodes it visits as they were.
        viable = self.viable if limit is None else _always
        queue = deque({pk: i} for i in targets if viable(d, {}, pk, i))
        seen = set()
        while queue:
            ch = queue.popleft()
            mark = frozenset(ch.items())
            if mark in seen:
                continue
            seen.add(mark)
            if limit is not None and len(seen) > limit:
                return None
            if self.used + self.cost(ch) > self.slots:
                continue
            problem = d.broken(ch)
            if problem is None:
                return ch
            holder, dep, lo, hi = problem
            if dep not in ch and dep not in d.ups and dep in d.running:
                dkeys = keys(dep)[1]
                for j in self.newer(dep_id, dep):
                    k = dkeys[j]
                    if (lo is None or k >= lo) and (hi is None or k < hi) and \
                            viable(d, ch, dep, j):
                        queue.append({**ch, dep: j})
            if holder not in ch and holder not in d.ups:
                for j in self.newer(dep_id, holder):
                    if viable(d, ch, holder, j):
                        queue.append({**ch, holder: j})
        if known is None or known[0] != d.stamp:
            known = self.failed[(dep_id, pk)] = (d.stamp, set())
        known[1].update(targets)
        return None

    def viable(self, d, ch, m, j):
        """Whether some set rule 3 allows can hold `ch` and `m` at release j (with the
        deployment's planned upgrades): False only when a requirement that touches m@j can
        hold in no such set, so pruning it loses no set and changes no search's order.
        Checked: m@j's own requirements (the required package fixed in range, or running
        with its version or a newer release in range); the requirements of fixed upgrades on
        m; and each running holder of m left where it is must hold, or have a newer release
        whose requirement allows m@j."""
        package, reqs, ups = self.index.package, self.reqs, d.ups
        k = package(m)[1][j]
        for dep, lo, hi in reqs.needs(m, k):
            i = ch.get(dep)
            if i is None:
                i = ups.get(dep)
            if i is not None:
                kd = package(dep)[1][i]
                if (lo is not None and kd < lo) or (hi is not None and kd >= hi):
                    return False
                continue
            kd = d.rkey(dep)
            if kd is None:
                return False
            if (lo is None or kd >= lo) and (hi is None or kd < hi):
                continue
            if not self._newer_in(d, dep, lo, hi):
                return False
        for c, i in ch.items():
            if reqs.any(c):
                for dep, lo, hi in reqs.needs(c, package(c)[1][i]):
                    if dep == m and ((lo is not None and k < lo) or (hi is not None and k >= hi)):
                        return False
        for _, lo, hi, _ in d._rev().get(m, ()):  # pylint: disable=protected-access
            if (lo is not None and k < lo) or (hi is not None and k >= hi):
                return False
        for h, lo, hi, _ in d.holders().get(m, ()):
            if h in ch or h in ups:
                continue
            if (lo is None or k >= lo) and (hi is None or k < hi):
                continue
            if not self._holder_can(d, h, m, k):
                return False
        return True

    def _newer_in(self, d, dep, lo, hi):
        """Whether `dep` has a release newer than the running one inside [lo, hi)."""
        keys = self.index.package(dep)[1]
        at = self.index.start(dep, d.running[dep])
        if lo is not None:
            at = max(at, bisect.bisect_left(keys, lo))
        return at < len(keys) and (hi is None or keys[at] < hi)

    def _holder_can(self, d, h, m, k):
        """Whether `h` has a release newer than the running one that requires nothing of `m`
        or requires it in a range holding key k."""
        ck = (h, d.running[h], m, k)
        got = self.holder_memo.get(ck)
        if got is None:
            keys = self.index.package(h)[1]
            got = False
            for i in range(self.index.start(h, d.running[h]), len(keys)):
                for dep, lo, hi in self.reqs.needs(h, keys[i]):
                    if dep == m and ((lo is not None and k < lo) or (hi is not None and k >= hi)):
                        break
                else:
                    got = True
                    break
            self.holder_memo[ck] = got
        return got

    def upgrades(self):
        return [_upgrade(dep_id, pk, self.index.package(pk)[0][i]) for dep_id, pk, i in self.order]


def _always(*_):
    return True


def _closers(index, adv_id, pk, start):
    """Release indices from `start` on outside every range of `adv_id`, oldest first."""
    ck = (adv_id, start)
    got = index.closers.get(ck)
    if got is None:
        _, _, bits, masks, _ = index.package(pk)
        bit = bits[adv_id]
        got = index.closers[ck] = [i for i in range(start, len(masks)) if not masks[i] & bit]
    return got


def _ranked(day, state, advisories, by_deployment):
    """The open exposures on deployments in their window (and not frozen) that some released
    version newer than the running one would close, by weight on `day`, then deployment_id,
    then advisory_id (§14): [(deployment, advisory, package, first newer release index)]."""
    index, factor, rows = state.index, {}, []
    for dep_id, dep in state.win.items():
        held_map = by_deployment.get(dep_id)
        if not held_map:
            continue
        crit, running_of = dep["criticality"], dep["packages"]
        for adv_id, e in held_map.items():
            if _accepted(e, day):
                continue                             # stage 4: off the list, and rule 4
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
    return [row[1:] for row in rows]


def reference(day, state, advisories, by_deployment):
    """The starting policy, exactly as written (stage 3)."""
    rows = _ranked(day, state, advisories, by_deployment)
    _walks(state, rows)


def _walks(state, rows):
    """Walk `rows` adding single upgrades rule 3 allows, each to the oldest such version that
    closes the exposure, again while a walk adds one; then add the fewest-upgrade set for the
    first exposure some set closes, and walk again; stop when there is none.

    Speed, with the same decisions: an exposure no upgrade (or set) closes stays so until its
    deployment's upgrades change. Adding upgrades elsewhere never lowers the slots a given set
    would leave the plan taking (the slots a change makes free are the ones it takes), and
    rule 3's requirements only read the deployment's own upgrades."""
    index = state.index
    dep_of = [state.dep(row[0]) for row in rows]
    by_dep: dict = {}
    for n, row in enumerate(rows):
        by_dep.setdefault(row[0], []).append(n)
    stale_single = set(range(len(rows)))    # rows a walk must look at again
    stale_set = set(range(len(rows)))       # rows the set step must look at again

    def changed(dep_id, at, now):
        """`dep_id`'s upgrades changed at row `at`: its rows after `at` are looked at again in
        this walk (`now`), the others in the next."""
        for m in by_dep[dep_id]:
            stale_set.add(m)
            if now is not None and m > at:
                if m not in now[1]:
                    now[1].add(m)
                    heapq.heappush(now[0], m)
            else:
                stale_single.add(m)

    while True:
        while stale_single:
            added = False
            heap = sorted(stale_single)
            now = (heap, set(heap))
            stale_single.clear()
            while heap:
                n = heapq.heappop(heap)
                now[1].discard(n)
                dep_id, adv_id, pk, start = rows[n]
                if pk in dep_of[n].ups:
                    continue
                i = state.single(dep_id, pk, _closers(index, adv_id, pk, start))
                if i is not None:
                    state.add(dep_id, {pk: i})
                    added = True
                    changed(dep_id, n, now)
            if not added:
                break
        stale_single.clear()
        for n in sorted(stale_set):
            stale_set.discard(n)
            dep_id, adv_id, pk, start = rows[n]
            if pk in dep_of[n].ups:
                continue
            found = state.search(dep_id, pk, _closers(index, adv_id, pk, start))
            if found:
                state.add(dep_id, found)
                changed(dep_id, n, None)
                break
        else:
            return


def candidate(day, state, advisories, by_deployment):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """Slots chosen greedily by the weight they remove; see the module text."""
    win, index = state.win, state.index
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
            # Weight from `first` on: an accepted exposure weighs 0 through its `until`.
            first = day
            acc = e.get("accepted_until")
            if acc is not None and acc >= day:
                first = acc + 1
            base = crit * factor[adv_id]
            rc = _span(base, e["fix_by"], first, rank_last)
            tv = _span(base, e["fix_by"], first, target_last)
            key = (dep_id, e.get("ecosystem") or PLAIN, e["package"])
            group = pairs.get(key)
            if group is None:
                pairs[key] = [(adv_id, tv, rc)]
            else:
                group.append((adv_id, tv, rc))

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

    def opened(pk, crit, i):
        """(target, rank) values of every advisory of `pk` whose ranges contain release i,
        were each to open today."""
        sk = (pk, crit)
        got = sums_cache.get(sk)
        if got is None:
            got = sums_cache[sk] = {}
        val = got.get(i)
        if val is None:
            m, t, r = index.package(pk)[3][i], 0, 0
            advs = index.by_package.get(pk, ())
            while m:
                low = m & -m
                ot, orr = opening(crit, advs[low.bit_length() - 1])
                t += ot
                r += orr
                m ^= low
            val = got[i] = (t, r)
        return val

    # Each pair's options: versions newer than the running one that close at least one of its
    # exposures and that rule 3 allows alone, each with (preference, value). Where no
    # requirement can bind the package on the deployment, the frontier holds the best
    # options; elsewhere every newer version is a candidate. A pair is evaluated only when
    # its package (or, for plain, the pair itself) may still enter the plan: no option of a
    # pair removes more than the sum of its exposures' rank values, so that sum bounds what
    # the pair adds to any slot, and a package's sum bounds each of its shared slots.
    options: dict = {}       # pair -> {release index: (pref, value)}
    pending: list = []       # pairs evaluated with closing versions rule 3 blocks alone

    def evaluate(dep_id, pk, held):
        dep = win[dep_id]
        running = dep["packages"].get(pk)
        if running is None:
            return None
        _, _, bits, masks, _ = index.package(pk)
        if RECENT_DAYS:
            got = state.planned.get(dep_id, {}).get(pk)
            if got is not None and day - got[0] <= RECENT_DAYS and \
                    _v(pk[0], got[1]) > _v(pk[0], running):
                return None      # planned lately: failed, or done and its scan is late
        d = state.dep(dep_id)
        bound = d.touched(pk)
        start = index.start(pk, running)
        if bound:
            every = 0
            for adv_id, _, _ in held:
                every |= bits[adv_id]
            cands, blocked = [], []
            for i in range(start, len(masks)):
                if masks[i] & every != every:
                    (cands if d.alone(pk, i) else blocked).append(i)
            if blocked and SETS:
                pending.append((dep_id, pk, blocked))
        else:
            front = index.frontier(pk)
            cands = front[bisect.bisect_left(front, start):]
        if not cands:
            return None
        crit = dep["criticality"]
        g = gaps[dep_id]
        union = 0
        for i in cands:
            union |= masks[i]
        plain_r = 0
        varied = []
        for adv_id, tv, rc in held:
            bit = bits[adv_id]
            if not bit & union:
                plain_r += rc
                continue
            ot, orr = open_cache.get((crit, adv_id)) or opening(crit, adv_id)
            varied.append((bit, tv, rc, ot, orr))
        open_any = len(varied) < len(held)
        opts = {}
        for i in cands:
            m = masks[i]
            tval, rval = opened(pk, crit, i)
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

    def worth(dep_id, pk, i):
        """The value (as for an option) of moving `pk` on `dep_id` to release i."""
        crit = win[dep_id]["criticality"]
        _, _, bits, masks, _ = index.package(pk)
        m = masks[i]
        rval = -opened(pk, crit, i)[1]
        for adv_id, _, rc in pairs.get((dep_id, pk[0], pk[1]), ()):
            if m & bits[adv_id]:
                rval += opening(crit, adv_id)[1]
            else:
                rval += rc
        return rval * gaps[dep_id]

    def set_gain(dep_id, changes):
        """What a set adds per slot it takes now, or None when it may not join the plan."""
        d = state.dep(dep_id)
        for m in changes:
            if m in d.ups:
                return None
        c = state.cost(changes)
        if state.used + c > state.slots or d.broken(changes) is not None:
            return None
        value = 0
        for m, j in changes.items():
            value += worth(dep_id, m, j)
        if value <= 0:
            return None
        return value / c if c else value * 1e9

    def sets_for(dep_id, pk, blocked):
        """Heap entries for the best sets that move `pk` to a closing version rule 3 blocks
        alone, when such a version is worth more than every version allowed alone."""
        opts = options.get((dep_id, pk), {})
        best = max((o[1] for o in opts.values()), default=0)
        tries = sorted(((worth(dep_id, pk, i), i) for i in blocked), reverse=True)[:SET_TRIES]
        out = []
        for value, i in tries:
            if value <= best:
                break
            found = state.search(dep_id, pk, [i], limit=SEARCH_LIMIT)
            if found:
                g = set_gain(dep_id, found)
                if g:
                    out.append((-g, (dep_id, pk, -3 - i), 3, (dep_id, pk, found)))
        return out

    members: dict = {}       # slot -> [(pair, release index, pref, value)]; a slot is
                             # (deployment or None, package, release index or None)
    cur: dict = {}           # pair -> (pref, value, release index) assigned so far
    chosen = state.shared    # non-plain package -> set of chosen release indices

    def fits(pair, i):
        """Rule 3's requirements for moving `pair` to release i with the deployment's other
        upgrades so far."""
        d = state.dep(pair[0])
        return not d.touched(pair[1]) or d.broken({pair[1]: i}) is None

    def gain(slot):
        total = 0
        for pair, i, pref, val in members[slot]:
            have = cur.get(pair)
            if have is None:
                add = val
            elif pref > have[0]:
                add = val - have[1]
            else:
                continue
            if not fits(pair, i):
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
                pair = (dep_id, pk)
                for i, (pref, val) in opts.items():
                    slot = (None, pk, i)
                    got = members.get(slot)
                    if got is None:
                        members[slot] = got = []
                        made.append(slot)
                    got.append((pair, i, pref, val))
        return made

    def open_pair(dep_id, pk, held):
        opts = evaluate(dep_id, pk, held)
        if opts:
            i = max(opts, key=lambda j: opts[j][0])
            slot = (dep_id, pk, None)
            members[slot] = [((dep_id, pk), i, opts[i][0], opts[i][1])]
            return [slot]
        return []

    locked = (float("inf"),)
    while state.used < state.slots and heap:
        _, tied, kind, payload = heapq.heappop(heap)
        if kind in (1, 2):
            made = open_package(payload) if kind == 1 else open_pair(*payload)
            for slot in made:
                heapq.heappush(heap, (-gain(slot), tie(slot), 0, slot))
            for dep_id, pk, blocked in pending:
                for entry in sets_for(dep_id, pk, blocked):
                    heapq.heappush(heap, entry)
            pending.clear()
            continue
        if kind == 3:            # a set of upgrades of one deployment, taken together
            dep_id, pk, changes = payload
            g = set_gain(dep_id, changes)
            if g is None:
                continue
            if heap and g < -heap[0][0]:
                heapq.heappush(heap, (-g, tied, 3, payload))
                continue
            state.used += state.cost(changes)
            d = state.dep(dep_id)
            d.stamp += 1
            for m, j in changes.items():
                d.ups[m] = j
                cur[(dep_id, m)] = (locked, worth(dep_id, m, j), j)
                if m[0] != PLAIN and j not in chosen.get(m, ()):
                    chosen.setdefault(m, set()).add(j)
                    if (None, m, j) in members:      # now a free slot for the others
                        heapq.heappush(heap, (-gain((None, m, j)), tie((None, m, j)), 0,
                                              (None, m, j)))
            continue
        slot = payload
        g = gain(slot)
        if heap and g < -heap[0][0]:
            heapq.heappush(heap, (-g, tie(slot), 0, slot))
            continue
        if g <= 0:
            break
        if slot[2] is None or slot[2] not in chosen.get(slot[1], ()):
            state.used += 1
        if slot[2] is not None:
            chosen.setdefault(slot[1], set()).add(slot[2])
        for pair, i, pref, val in members[slot]:
            have = cur.get(pair)
            if (have is None or pref > have[0]) and fits(pair, i):
                cur[pair] = (pref, val, i)
                d = state.dep(pair[0])
                d.ups[pair[1]] = i
                d.stamp += 1

    state.order = [(dep_id, pk, c[2]) for (dep_id, pk), c in
                   sorted(cur.items(), key=lambda kv: (-kv[1][1], kv[0]))]

    if state.used < state.slots:     # every pair is needed below: evaluate the rest
        for _, _, kind, payload in heap:
            if kind == 1:
                open_package(payload)
            elif kind == 2:
                open_pair(*payload)
        # Rule 4: with slots left, every pair some upgrade would close an exposure for is
        # planned: at no slot cost where a chosen version closes it, then best value first.
        rest = [pair for pair in options if pair not in cur]
        late = []
        for pair in rest:
            opts = options[pair]
            free = sorted((i for i in opts if i in chosen.get(pair[1], ())),
                          key=lambda j: opts[j][0], reverse=True)
            i = state.single(pair[0], pair[1], free)
            if i is not None:
                state.add(pair[0], {pair[1]: i})
                cur[pair] = (opts[i][0], opts[i][1], i)
            else:
                best = max(opts.values(), key=lambda o: o[0])
                late.append((-best[1], pair[0], pair[1]))
        late.sort()
        for _, dep_id, pk in late:
            if state.used >= state.slots:
                break
            opts = options[(dep_id, pk)]
            order = sorted(opts, key=lambda j: opts[j][0], reverse=True)
            order.sort(key=lambda j: j not in chosen.get(pk, ()))
            i = state.single(dep_id, pk, order)
            if i is not None:
                state.add(dep_id, {pk: i})
                cur[(dep_id, pk)] = (opts[i][0], opts[i][1], i)

    rows = None
    if state.used < state.slots:
        rows = _ranked(day, state, advisories, by_deployment)
        _walks(state, rows)          # sets of upgrades rule 4 still asks for
    if FREE_RIDE and chosen:
        _free_ride(state)
    if state.used < state.slots:
        _spare(day, state)
        if state.used < state.slots:
            _walks(state, rows if rows is not None else
                   _ranked(day, state, advisories, by_deployment))


def _free_ride(state):
    """Deployments a chosen shared version moves at no slot cost: those running the package
    behind it with no upgrade on the plan, when no advisory of weight contains the version
    and rule 3 allows it."""
    index = state.index
    clean = {}               # package -> its chosen versions no advisory of weight contains
    for pk, got in state.shared.items():
        _, _, _, masks, live = index.package(pk)
        clean[pk] = sorted((i for i in got if not masks[i] & live), reverse=True)
    moved: dict = {}
    for dep_id, dep in state.win.items():
        for pk, running in dep["packages"].items():
            got = clean.get(pk)
            if not got:
                continue
            d = state.dep(dep_id)
            if pk in d.ups or index.start(pk, running) > got[0]:
                continue
            if MOVE_CAP and moved.get(pk, 0) >= MOVE_CAP:
                continue
            if not d.touched(pk) or d.broken({pk: got[0]}) is None:
                state.add(dep_id, {pk: got[0]})
                moved[pk] = moved.get(pk, 0) + 1


def _spare(day, state):  # pylint: disable=too-many-locals
    """Upgrades for spare slots: see the module text."""
    index = state.index
    clean: dict = {}
    groups: dict = {}         # slot -> [value, [(dep_id, pk)]]
    for dep_id, dep in state.win.items():
        reach = dep["criticality"] * _gap(dep["windows"], day)
        d = state.dep(dep_id)
        for pk, running in dep["packages"].items():
            if pk in d.ups:
                continue
            found = clean.get(pk)
            if found is None:
                _, keys, _, masks, _ = index.package(pk)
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
    for slot, (_, who) in sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[0][0] or "", kv[0][1])):
        pk = slot[1]
        newest = clean[pk][0]
        n = 0
        for dep_id, _ in who:
            if MOVE_CAP and n >= MOVE_CAP:
                break
            if pk not in state.dep(dep_id).ups and state.allows(dep_id, {pk: newest}):
                state.add(dep_id, {pk: newest})
                n += 1
