"""A day's plan: the Optimizer's `app.planner.make_plan`, held to rules 3 and 4 of §1 as stage 3
states them (slots, yanks, freezes, requirements; R2-4, R2-5, R2-9 and stage 3 "Plans").

The guard keeps the planner's upgrades that rule 3 allows, each deployment's together, in the
planner's order while they fit in `slots` slots, then tops up (rule 4) with the starting
policy: single upgrades first, and a set of one deployment's upgrades when no single one
closes anything more. Upgrades of one non-plain package to one version share a slot; every
plain upgrade takes its own. A planner can make a plan better or worse, never invalid.
"""
from __future__ import annotations

import bisect
import heapq
import importlib
import logging
import math
import os
import time
from typing import Any, Callable

from .jsonio import paused_gc
from .model import PLAIN, State, inside
from .requires import Package, needs_of, within
from .versions import key

log = logging.getLogger("exposure.planning")

POLICIES = ("candidate", "reference")
ECOSYSTEMS = ("plain", "wren", "heron", "crane")
SLOW_PLAN = 0.1            # seconds: a plan slower than this is logged with its planner share
TOP_UP_UNTIL = 0.35        # seconds after a plan starts: no rule-4 search starts later (R3-10)

MakePlan = Callable[..., list]
Upgrade = tuple[str, str, str, str]          # deployment, ecosystem, package, version text


def policy_from_env() -> str:
    """The planning policy chosen at start-up by PLANNER (R-2)."""
    policy = os.environ.get("PLANNER", "candidate")
    if policy not in POLICIES:
        raise ValueError(f"PLANNER must be one of {POLICIES}, not {policy!r}")
    return policy


def load_planner() -> MakePlan | None:
    """`app.planner.make_plan`; None while that module is not part of the build, in which case
    the guard alone plans (it is the starting policy)."""
    name = f"{__package__}.planner"
    try:
        return importlib.import_module(name).make_plan
    except ModuleNotFoundError as error:
        if error.name != name:
            raise
        log.warning("%s is missing: plans follow the starting policy", name)
        return None


def planner_input(state: State, day: int) -> dict:
    """The state in the shapes `make_plan` takes (R2-9, R3-10, R4-12). The mappings are the
    live state, not copies, except the open-exposure rows: the planner only reads them; rows
    carry a few more fields than it uses. Stage 4: advisories carry their current ranges,
    severity, `exploited_day` and `withdrawn_day` (a withdrawn one has no open rows); each
    open row carries `fix_by` from the severity on the plan's day and `accepted_until` on it;
    `planned` holds the latest upgrade the plans of the last 14 days placed per deployment and
    package (it never changes what a deployment runs)."""
    return {
        "deployments": state.deployments,     # packages: {(ecosystem, name): text}
        "releases": state.release_texts,      # {(ecosystem, name): [text] ascending, not yanked}
        "advisories": state.advisories,
        "open_exposures": {                   # {deployment_id: {advisory_id: row}}
            d: {a: {**row, "accepted_until": state.accepted_until(d, a, day)}
                for a, row in held.items()} for d, held in state.open.items()},
        "frozen": state.frozen_on(day),
        "requires": state.requires,           # {(ecosystem, name): {key: [(package, range)]}} R3-10
        "planned": planned(state, day),
    }


PLANNED_DAYS = 14          # R4-12: the plans `planned` looks back over


def planned(state: State, day: int) -> dict[str, dict[tuple[str, str], tuple[int, str]]]:
    """{deployment: {(ecosystem, package): (day, version)}}: the latest upgrade placed by the
    plans of days `day` - 14 to `day` - 1 (R4-12)."""
    found: dict[str, dict[tuple[str, str], tuple[int, str]]] = {}
    for then in range(max(0, day - PLANNED_DAYS), day):
        plan = state.plans.get(then)
        if plan is not None:
            for deployment_id, ecosystem, package, version in plan["upgrades"]:
                found.setdefault(deployment_id, {})[(ecosystem, package)] = (then, version)
    return found


def make_plan(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
              policy: str) -> list[Upgrade]:
    started = time.perf_counter()
    with paused_gc():
        upgrades, planner_seconds = _guarded(state, day, slots, planner, policy)
    total = time.perf_counter() - started
    if total > SLOW_PLAN:
        log.warning("slow plan for day %s: %.3fs, of which the planner %.3fs", day, total,
                    planner_seconds)
    return upgrades


class Slots:
    """The slots a plan's upgrades take (R2-4)."""

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self.shared: set[tuple] = set()         # (ecosystem, package, version key)

    def cost(self, ecosystem: str, package: str, version_key: Any) -> int:
        if ecosystem != PLAIN and (ecosystem, package, version_key) in self.shared:
            return 0
        return 1

    def fits(self, ecosystem: str, package: str, version_key: Any) -> bool:
        return self.used + self.cost(ecosystem, package, version_key) <= self.limit

    def take(self, ecosystem: str, package: str, version_key: Any) -> None:
        self.used += self.cost(ecosystem, package, version_key)
        if ecosystem != PLAIN:
            self.shared.add((ecosystem, package, version_key))


class Plan:
    """A plan being built: its upgrades, what each deployment runs once they are carried out,
    and the slots taken."""

    def __init__(self, state: State, day: int, slots: int, deadline: float = math.inf):
        self.state, self.day, self.deadline = state, day, deadline
        self.frozen = state.frozen_on(day)
        self.slots = Slots(slots)
        self.upgrades: list[Upgrade] = []
        self.moves: dict[str, dict[Package, str]] = {}      # deployment -> {package: text}
        self.users: dict[str, dict[Package, list[Package]]] = {}    # see `users_on`

    def open_to(self, deployment_id: str) -> bool:
        """Whether rule 3 lets the plan touch the deployment at all on its day."""
        return deployment_id not in self.frozen and \
            self.day % 7 in self.state.deployments[deployment_id]["windows"]

    def moved(self, deployment_id: str, package: Package) -> bool:
        return package in self.moves.get(deployment_id, ())

    def running(self, deployment_id: str) -> dict[Package, str]:
        """What the deployment runs once the plan's upgrades of it are carried out."""
        packages = self.state.deployments[deployment_id]["packages"]
        moves = self.moves.get(deployment_id)
        return {**packages, **moves} if moves else packages

    def cost(self, chosen: list[tuple[Package, Any]]) -> int:
        """The slots `chosen` ([(package, version key)]) would add to the plan."""
        new = {(p[0], p[1], k) for p, k in chosen if p[0] != PLAIN} - self.slots.shared
        return len(new) + sum(p[0] == PLAIN for p, _ in chosen)

    def fits(self, chosen: list[tuple[Package, Any]]) -> bool:
        return self.slots.used + self.cost(chosen) <= self.slots.limit

    def add(self, deployment_id: str, chosen: list[tuple[Package, Any]]) -> None:
        """Add one deployment's upgrades together."""
        moves = self.moves.setdefault(deployment_id, {})
        for package, version_key in chosen:
            text = self.state.released[package][version_key]
            moves[package] = text
            self.slots.take(package[0], package[1], version_key)
            self.upgrades.append((deployment_id, package[0], package[1], text))

    def users_on(self, deployment_id: str) -> dict[Package, list[Package]]:
        """For each package the deployment runs, the packages whose running version requires
        it. Built once per deployment and plan: the state does not change while it plans."""
        found = self.users.get(deployment_id)
        if found is None:
            found = self.users[deployment_id] = {}
            needs = self.state.needs
            for holder, version in self.state.deployments[deployment_id]["packages"].items():
                for required, _ in needs_of(needs, holder, version):
                    found.setdefault(required, []).append(holder)
        return found

    def breaks(self, deployment_id: str, chosen: list[tuple[Package, Any]]) -> tuple | None:
        """The first requirement of or on an upgraded package of the deployment that would not
        hold with `chosen` added (rule 3, stage 3), as (holder, required package, range keys),
        or None. The plan's moves on the deployment already pass this check (nothing is added
        that does not), so only requirements of or on a package in `chosen` can break."""
        state = self.state
        packages = state.deployments[deployment_id]["packages"]
        moves = self.moves.get(deployment_id, {})
        new = {p: state.released[p][k] for p, k in chosen}

        def holds(required: Package, pair: list[tuple]) -> bool:
            there = new.get(required) or moves.get(required) or packages.get(required)
            return there is not None and within(key(required[0], there), pair)

        needs, users = state.needs, self.users_on(deployment_id)
        for package in (*moves, *new):
            chosen_now = package in new
            version = new[package] if chosen_now else moves[package]
            for required, pair in needs_of(needs, package, version):
                if (chosen_now or required in new) and not holds(required, pair):
                    return package, required, pair
            if not chosen_now:
                continue        # the plan's moves already hold among themselves and with the rest
            for holder in users.get(package, ()):
                if holder in moves or holder in new:
                    continue
                for required, pair in needs_of(needs, holder, packages[holder]):
                    if required == package and not holds(required, pair):
                        return holder, required, pair
        return None


def _guarded(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
             policy: str) -> tuple[list[Upgrade], float]:
    chosen: list = []
    planner_seconds = 0.0
    deadline = time.perf_counter() + TOP_UP_UNTIL
    if planner is not None:
        inputs = planner_input(state, day)
        started = time.perf_counter()
        try:
            chosen = list(planner(day, slots, policy=policy, **inputs))
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("planner failed on day %s; the guard plans alone", day)
            chosen = []
        planner_seconds = time.perf_counter() - started
    plan = Plan(state, day, slots, deadline)
    _keep(plan, chosen)
    _top_up(plan)
    return plan.upgrades, planner_seconds


def _keep(plan: Plan, chosen: list) -> None:
    """Keep the planner's upgrades that rule 3 allows: each one on its own, then each
    deployment's together, while they fit in the slots, deployments in the planner's order.
    A deployment whose upgrades break a requirement together, or do not fit, loses them all:
    keeping a part could break what the rest relied on."""
    sets: dict[str, list[tuple[Package, Any]]] = {}
    for upgrade in chosen:
        allowed = _allowed(plan, upgrade, sets)
        if allowed is None:
            log.warning("day %s: dropped upgrade %r (rule 3)", plan.day, upgrade)
            continue
        sets.setdefault(allowed[0], []).append(allowed[1:])
    for deployment_id, upgrades in sets.items():
        problem = plan.breaks(deployment_id, upgrades)
        if problem is not None or not plan.fits(upgrades):
            log.warning("day %s: dropped the upgrades of %s %r (%s)", plan.day, deployment_id,
                        upgrades, "slots" if problem is None else f"requirement {problem[:2]}")
            continue
        plan.add(deployment_id, upgrades)


def _allowed(plan: Plan, upgrade: object, sets: dict) -> tuple[str, Package, Any] | None:
    """(deployment, package, version key) when rule 3 allows `upgrade` on its own, else None."""
    if not isinstance(upgrade, dict):
        return None
    deployment_id, ecosystem, name, version = (
        upgrade.get(k) for k in ("deployment_id", "ecosystem", "package", "version"))
    if not all(isinstance(x, str) for x in (deployment_id, ecosystem, name, version)) \
            or ecosystem not in ECOSYSTEMS:
        return None
    state, package = plan.state, (ecosystem, name)
    row = state.deployments.get(deployment_id)
    if row is None or not plan.open_to(deployment_id) \
            or any(p == package for p, _ in sets.get(deployment_id, ())):
        return None
    running = row["packages"].get(package)
    if running is None:
        return None
    try:
        target = key(ecosystem, version)
    except ValueError:
        return None
    if target not in state.released.get(package, {}) or target in state.yanked[package] \
            or not key(ecosystem, running) < target:
        return None
    return deployment_id, package, target


def warm_caches(state: State) -> None:
    """Compute every version key the state names once, so the first plans after a start, reset
    or import find them in the key cache instead of parsing tens of thousands of them."""
    for (ecosystem, _), rows in state.releases.items():
        for _, text, _ in rows:
            key(ecosystem, text)
    for row in state.deployments.values():
        for (ecosystem, _), text in row["packages"].items():
            key(ecosystem, text)


class Closers:  # pylint: disable=too-few-public-methods
    """The keys of the released, not yanked versions newer than a running one that close an
    exposure (lie outside every range of its advisory), oldest first. Remembered per advisory
    and running version for one plan: many deployments run the same version."""

    def __init__(self, state: State):
        self.state = state
        self.known: dict[tuple[str, str], list] = {}

    def of(self, advisory_id: str, running: str) -> list:
        found = self.known.get((advisory_id, running))
        if found is None:
            state = self.state
            advisory = state.advisories[advisory_id]
            package = (advisory["ecosystem"], advisory["package"])
            rows = state.releases.get(package, [])
            yanked, bounds = state.yanked[package], state.bounds[advisory_id]
            at = bisect.bisect_right(rows, (key(package[0], running), "\uffff"))
            found = self.known[(advisory_id, running)] = [
                k for k, _, _ in rows[at:] if k not in yanked and not inside(k, bounds)]
        return found


Candidate = tuple[float, str, str, Package, list]   # -weight, deployment, advisory, package, keys
SEARCH_LIMIT = 20000       # sets one rule-4 search may look at before it gives up (and logs)


def _top_up(plan: Plan) -> None:
    """Rule 4 with the starting policy (stage 3): walk the open exposures the plan may still
    touch that some release closes, heaviest on the day first (then deployment, then advisory),
    adding the oldest closing release that rule 3 allows; walk again while a walk adds
    something. When one adds nothing, add the smallest set of one deployment's upgrades that
    rule 3 allows together and that closes the first exposure some such set closes, then walk
    again. Stop when no set closes any. Once every slot is taken, rule 4 asks nothing more:
    only single upgrades that join a shared slot are still added. A plan's answer must stay
    within the time limit, so no search starts after the plan's deadline (R3-10); in the
    quarters the instruments play it is never reached."""
    work = TopUp(plan, _candidates(plan))
    todo = set(range(len(work.candidates)))
    while True:
        while todo:
            todo = work.walk(todo)
        if plan.slots.used >= plan.slots.limit:
            return
        todo = work.add_set()
        if todo is None:
            if time.perf_counter() > plan.deadline:
                log.warning("day %s: the rule-4 top-up stopped at the time limit with %d of %d "
                            "slots taken", plan.day, plan.slots.used, plan.slots.limit)
            return


def _candidates(plan: Plan) -> list[Candidate]:
    state, slots = plan.state, plan.slots
    full = slots.used >= slots.limit
    if full:
        packages = {(e, p) for e, p, _ in slots.shared}
        pairs = [(d, a) for package in packages for a in state.by_package.get(package, ())
                 for d in state.running.get(package, ()) if a in state.open[d]]
    else:
        pairs = [(d, a) for d in state.deployment_order for a in state.open[d]]
    accepted = state.accepted_on(plan.day)          # rule 4 does not count these (stage 4)
    pairs = [(d, a) for d, a in pairs if a not in accepted.get(d, ())]
    open_to: dict[str, bool] = {}
    closers = Closers(state)
    found = []
    for d, a in pairs:
        allowed = open_to.get(d)
        if allowed is None:
            allowed = open_to[d] = plan.open_to(d)
        if not allowed:
            continue
        e = state.open[d][a]
        package = (e["ecosystem"], e["package"])
        if plan.moved(d, package):
            continue
        targets = closers.of(a, e["version"])
        if full:
            targets = [k for k in targets if (package[0], package[1], k) in slots.shared]
        if targets:
            found.append((-state.exposure_weight(d, a, plan.day), d, a, package, targets))
    found.sort(key=lambda c: c[:3])
    return found


class TopUp:
    """The walks and set searches of one top-up, done incrementally with the result of full
    walks: an attempt that failed can only succeed once the plan moves another package of its
    deployment (rule 3, what a set may move) or a release it needs joins a shared slot (slots
    taken only grow otherwise). Every addition names the candidates it may affect; only they
    are looked at again, in list order."""

    def __init__(self, plan: Plan, candidates: list[Candidate]):
        self.plan, self.candidates = plan, candidates
        self.of_deployment: dict[str, list[int]] = {}
        self.of_release: dict[tuple, list[int]] = {}
        for i, (_, d, _, package, targets) in enumerate(candidates):
            self.of_deployment.setdefault(d, []).append(i)
            for k in targets:
                self.of_release.setdefault((package[0], package[1], k), []).append(i)
        self.searchable = set(range(len(candidates)))     # whose set search may succeed
        self.pruned: dict[int, int] = {}                  # failed searches that slots cut short
        self.none: dict[tuple, list] = {}                 # see `add_set`

    def _add(self, d: str, chosen: list[tuple[Package, Any]]) -> set[int]:
        """Add the upgrades; the candidates whose attempts they may change."""
        shared = set(self.plan.slots.shared)
        self.plan.add(d, chosen)
        affected = set(self.of_deployment.get(d, ()))
        for release in self.plan.slots.shared - shared:
            affected.update(self.of_release.get(release, ()))
        self.searchable |= affected
        return affected

    def walk(self, todo: set[int]) -> set[int]:
        """One walk over the candidates in `todo`, in list order; returns the candidates the
        next walk must look at again (those before an addition that it may affect)."""
        plan, slots = self.plan, self.plan.slots
        heap = sorted(todo)
        later: set[int] = set()
        while heap:
            i = heapq.heappop(heap)
            while heap and heap[0] == i:
                heapq.heappop(heap)
            _, d, _, package, targets = self.candidates[i]
            if plan.moved(d, package) or time.perf_counter() > plan.deadline:
                continue
            for target in targets:
                if slots.fits(package[0], package[1], target) and \
                        plan.breaks(d, [(package, target)]) is None:
                    for j in self._add(d, [(package, target)]):
                        if j > i:
                            heapq.heappush(heap, j)
                        else:
                            later.add(j)
                    break
        return later

    def add_set(self) -> set[int] | None:
        """Add a set for the first candidate some set closes; the candidates to walk again, or
        None when no set closes any (or the deadline passed). A search that found no set
        without leaving any out for slots proves that none exists for those targets, or any
        of them, while the deployment's moves stay as they are: such searches are not run."""
        plan = self.plan
        shared = len(plan.slots.shared)
        self.searchable.update(i for i, at in self.pruned.items() if at != shared)
        for i in sorted(self.searchable):
            if time.perf_counter() > plan.deadline:
                return None
            _, d, a, package, targets = self.candidates[i]
            self.searchable.discard(i)
            self.pruned.pop(i, None)
            if plan.moved(d, package):
                continue
            moves, wanted = len(plan.moves.get(d, ())), set(targets)
            known = self.none.setdefault((d, package), [])
            if any(at == moves and wanted <= tried for at, tried in known):
                continue
            found, cut = _closing_set(plan, d, package, targets)
            if found is not None:
                return self._add(d, found)
            if cut:
                self.pruned[i] = shared
            else:
                known.append((moves, wanted))
            log.debug("day %s: no set closes %s on %s", plan.day, a, d)
        return None


def _closing_set(plan: Plan, deployment_id: str, package: Package,
                 targets: list) -> tuple[list[tuple[Package, Any]] | None, bool]:
    """The smallest set of upgrades of the deployment that rule 3 lets join the plan together
    and that moves `package` to one of `targets` (closing versions, oldest first), or None;
    and whether a set was left out because it did not fit in the slots.
    Exact: a requirement left broken is mended by moving the required package into its range
    or the requiring one to a newer release, each package at most once and only if the plan
    does not move it yet; every solution is among those choices, and a set only ever takes
    more slots as it grows, so a set that does not fit is not grown."""
    state, running = plan.state, plan.running(deployment_id)

    def newer(p: Package) -> list:
        if p not in running or plan.moved(deployment_id, p):
            return []
        rows = state.releases.get(p, [])
        at = bisect.bisect_right(rows, (key(p[0], running[p]), "\uffff"))
        yanked = state.yanked[p]
        return [k for k, _, _ in rows[at:] if k not in yanked]

    level = [((package, k),) for k in targets]
    seen: set[frozenset] = set()
    cut = False
    while level:
        deeper = []
        for chosen in level:
            mark = frozenset(chosen)
            if mark in seen:
                continue
            seen.add(mark)
            if len(seen) > SEARCH_LIMIT or time.perf_counter() > plan.deadline:
                log.warning("day %s: rule-4 search for %s %s gave up after %d sets", plan.day,
                            deployment_id, package, len(seen))
                return None, True
            upgrades = list(chosen)
            if not plan.fits(upgrades):
                cut = True
                continue
            problem = plan.breaks(deployment_id, upgrades)
            if problem is None:
                return upgrades, False
            holder, required, pair = problem
            moving = {p for p, _ in chosen}
            if required not in moving:
                deeper += [chosen + ((required, k),) for k in newer(required) if within(k, pair)]
            if holder not in moving:
                deeper += [chosen + ((holder, k),) for k in newer(holder)]
        level = deeper
    return None, cut
