"""A day's plan: the Optimizer's `app.planner.make_plan`, held to rules 3 and 4 of §1 as stage 2
counts them (slots, yanks, freezes; R2-4, R2-5, R2-9).

The guard keeps the planner's upgrades that rule 3 allows, in its order, while they fit in
`slots` slots, then tops up (rule 4) with the starting policy's walk: every open exposure that
an allowed upgrade could close, heaviest first, gets the oldest closing release that still fits,
to the end of the list. Upgrades of one non-plain package to one version share a slot; every
plain upgrade takes its own. A planner can make a plan better or worse, never invalid.
"""
from __future__ import annotations

import bisect
import importlib
import logging
import os
import time
from typing import Any, Callable

from .jsonio import paused_gc
from .model import PLAIN, State, inside
from .versions import key

log = logging.getLogger("exposure.planning")

POLICIES = ("candidate", "reference")
ECOSYSTEMS = ("plain", "wren", "heron", "crane")
SLOW_PLAN = 0.1            # seconds: a plan slower than this is logged with its planner share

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
    """The state in the shapes `make_plan` takes (R2-9). The mappings are the live state, not
    copies: the planner only reads them; rows carry a few more fields than it uses."""
    return {
        "deployments": state.deployments,     # packages: {(ecosystem, name): text}
        "releases": state.release_texts,      # {(ecosystem, name): [text] ascending, not yanked}
        "advisories": state.advisories,
        "open_exposures": state.open,         # {deployment_id: {advisory_id: record}}
        "frozen": state.frozen_on(day),
    }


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


class Plan:  # pylint: disable=too-few-public-methods
    """A plan being built: its upgrades, the (deployment, package) pairs and the slots taken."""

    def __init__(self, state: State, day: int, slots: int):
        self.state, self.day = state, day
        self.frozen = state.frozen_on(day)
        self.slots = Slots(slots)
        self.upgrades: list[Upgrade] = []
        self.used: set[tuple[str, tuple[str, str]]] = set()

    def open_to(self, deployment_id: str) -> bool:
        """Whether rule 3 lets the plan touch the deployment at all on its day."""
        return deployment_id not in self.frozen and \
            self.day % 7 in self.state.deployments[deployment_id]["windows"]

    def add(self, deployment_id: str, package: tuple[str, str], version_key: Any) -> None:
        self.used.add((deployment_id, package))
        self.slots.take(package[0], package[1], version_key)
        self.upgrades.append((deployment_id, package[0], package[1],
                              self.state.released[package][version_key]))


def _guarded(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
             policy: str) -> tuple[list[Upgrade], float]:
    chosen: list = []
    planner_seconds = 0.0
    if planner is not None:
        inputs = planner_input(state, day)
        started = time.perf_counter()
        try:
            chosen = list(planner(day, slots, policy=policy, **inputs))
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("planner failed on day %s; the guard plans alone", day)
            chosen = []
        planner_seconds = time.perf_counter() - started
    plan = Plan(state, day, slots)
    for upgrade in chosen:
        allowed = _allowed(plan, upgrade)
        if allowed is None:
            log.warning("day %s: dropped upgrade %r (rule 3)", day, upgrade)
            continue
        plan.add(*allowed)
    _top_up(plan)
    return plan.upgrades, planner_seconds


def _allowed(plan: Plan, upgrade: object) -> tuple[str, tuple[str, str], Any] | None:
    """(deployment, package, version key) when rule 3 allows `upgrade` in `plan`, else None."""
    if not isinstance(upgrade, dict):
        return None
    deployment_id, ecosystem, name, version = (
        upgrade.get(k) for k in ("deployment_id", "ecosystem", "package", "version"))
    if not all(isinstance(x, str) for x in (deployment_id, ecosystem, name, version)) \
            or ecosystem not in ECOSYSTEMS:
        return None
    state, package = plan.state, (ecosystem, name)
    row = state.deployments.get(deployment_id)
    if row is None or not plan.open_to(deployment_id) or (deployment_id, package) in plan.used:
        return None
    running = row["packages"].get(package)
    if running is None:
        return None
    try:
        target = key(ecosystem, version)
    except ValueError:
        return None
    if target not in state.released.get(package, {}) or target in state.yanked[package] \
            or not key(ecosystem, running) < target or not plan.slots.fits(ecosystem, name, target):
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


def closers(state: State, deployment_id: str, advisory_id: str) -> list[Any]:
    """The keys of the released, not yanked versions newer than the one the deployment runs
    that close the exposure (lie outside every range of the advisory), oldest first."""
    advisory = state.advisories[advisory_id]
    package = (advisory["ecosystem"], advisory["package"])
    rows = state.releases.get(package, [])
    floor = key(package[0], state.deployments[deployment_id]["packages"][package])
    yanked, bounds = state.yanked[package], state.bounds[advisory_id]
    at = bisect.bisect_right(rows, (floor, "\uffff"))
    return [k for k, _, _ in rows[at:] if k not in yanked and not inside(k, bounds)]


def closable(state: State, deployment_id: str, advisory_id: str) -> bool:
    """Whether a newer released, not yanked version closes the exposure. Searched newest
    first: the newest release is usually past every range, so this answers in a step or two."""
    advisory = state.advisories[advisory_id]
    package = (advisory["ecosystem"], advisory["package"])
    rows = state.releases.get(package, [])
    floor = key(package[0], state.deployments[deployment_id]["packages"][package])
    yanked, bounds = state.yanked[package], state.bounds[advisory_id]
    for at in range(len(rows) - 1, -1, -1):
        k = rows[at][0]
        if k <= floor:
            return False
        if k not in yanked and not inside(k, bounds):
            return True
    return False


def _top_up(plan: Plan) -> None:
    """Rule 4 (R2-5) with the starting policy's choice: among the open exposures the plan may
    still touch that some allowed upgrade would close, heaviest on the day first (then
    deployment, then advisory), add the oldest closing release that fits in the slots; pass
    over an exposure no such release closes and go on to the end. Once every slot is taken,
    only releases that join a shared slot already in the plan fit, so only exposures of those
    packages are looked at."""
    state = plan.state
    if plan.slots.used >= plan.slots.limit:
        packages = {(e, p) for e, p, _ in plan.slots.shared}
        if not packages:
            return
        pairs = [(d, a) for package in packages for a in state.by_package.get(package, ())
                 for d in state.running.get(package, ()) if a in state.open[d]]
    else:
        pairs = [(d, a) for d in state.deployment_order for a in state.open[d]]
    candidates = []
    for d, a in pairs:
        e = state.open[d][a]
        package = (e["ecosystem"], e["package"])
        if (d, package) in plan.used or not plan.open_to(d) or not closable(state, d, a):
            continue
        candidates.append((-state.exposure_weight(d, a, plan.day), d, a, package))
    for _, d, a, package in sorted(candidates):
        if (d, package) in plan.used:
            continue
        for target in closers(state, d, a):
            if plan.slots.fits(package[0], package[1], target):
                plan.add(d, package, target)
                break
