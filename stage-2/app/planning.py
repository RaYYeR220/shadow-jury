"""A day's plan: the Optimizer's `app.planner.make_plan`, held to rules 3 and 4 of §1.

The guard keeps the planner's upgrades that rule 3 allows (in its order, at most `slots`) and
then, while the plan has fewer than `slots` upgrades and some allowed upgrade would close an
open exposure, adds the §14 choice (rule 4). A planner can make a plan better or worse, never
invalid.
"""
from __future__ import annotations

import bisect
import importlib
import logging
import os
import time
from typing import Callable

from .jsonio import paused_gc
from .model import State
from .versions import inside, key

log = logging.getLogger("exposure.planning")

POLICIES = ("candidate", "reference")
SLOW_PLAN = 0.1            # seconds: a plan slower than this is logged with its planner share

MakePlan = Callable[..., list]


def policy_from_env() -> str:
    """The planning policy chosen at start-up by PLANNER (R-2)."""
    policy = os.environ.get("PLANNER", "candidate")
    if policy not in POLICIES:
        raise ValueError(f"PLANNER must be one of {POLICIES}, not {policy!r}")
    return policy


def load_planner() -> MakePlan | None:
    """`app.planner.make_plan`; None while that module is not part of the build, in which case
    the guard alone plans (it is the §14 policy)."""
    name = f"{__package__}.planner"
    try:
        return importlib.import_module(name).make_plan
    except ModuleNotFoundError as error:
        if error.name != name:
            raise
        log.warning("%s is missing: plans follow the starting policy (§14)", name)
        return None


def planner_input(state: State) -> dict:
    """The state in the shapes `make_plan` takes. The mappings are the live state, not copies:
    the planner only reads them (its owner's contract); rows carry a few more fields than it uses."""
    return {
        "deployments": state.deployments,
        "releases": state.release_texts,
        "advisories": state.advisories,
        "open_exposures": state.open,      # {deployment_id: {advisory_id: record}}
    }


def make_plan(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
              policy: str) -> list[tuple[str, str, str]]:
    started = time.perf_counter()
    with paused_gc():
        upgrades, planner_seconds = _guarded(state, day, slots, planner, policy)
    total = time.perf_counter() - started
    if total > SLOW_PLAN:
        log.warning("slow plan for day %s: %.3fs, of which the planner %.3fs", day, total,
                    planner_seconds)
    return upgrades


def _guarded(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
             policy: str) -> tuple[list[tuple[str, str, str]], float]:
    chosen: list = []
    planner_seconds = 0.0
    if planner is not None:
        inputs = planner_input(state)
        started = time.perf_counter()
        try:
            chosen = list(planner(day, slots, policy=policy, **inputs))
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("planner failed on day %s; the guard plans alone", day)
            chosen = []
        planner_seconds = time.perf_counter() - started
    upgrades: list[tuple[str, str, str]] = []
    used: set[tuple[str, str]] = set()
    for upgrade in chosen:
        if len(upgrades) >= slots:
            break
        kept = _allowed(state, day, upgrade, used)
        if kept is None:
            log.warning("day %s: dropped upgrade %r (rule 3)", day, upgrade)
            continue
        used.add(kept[:2])
        upgrades.append(kept)
    _top_up(state, day, slots, upgrades, used)
    return upgrades, planner_seconds


def warm_caches(state: State) -> None:
    """Parse every version the state names once, so the first plans after a start, reset or
    import find them in the version cache instead of parsing tens of thousands of them."""
    for rows in state.releases.values():
        for _, text, _ in rows:
            key(text)
    for advisory in state.advisories.values():
        for bound in advisory["ranges"]:
            for text in bound.values():
                if text is not None:
                    key(text)
    for row in state.deployments.values():
        for text in row["packages"].values():
            key(text)


def in_window(state: State, deployment_id: str, day: int) -> bool:
    return day % 7 in state.deployments[deployment_id]["windows"]


def _allowed(state: State, day: int, upgrade: object, used: set) -> tuple[str, str, str] | None:
    """`upgrade` when rule 3 of §1 allows it beside `used`, else None."""
    if not isinstance(upgrade, dict):
        return None
    deployment_id, package, version = (upgrade.get(k) for k in ("deployment_id", "package", "version"))
    if not all(isinstance(x, str) for x in (deployment_id, package, version)):
        return None
    row = state.deployments.get(deployment_id)
    if row is None or not in_window(state, deployment_id, day) or (deployment_id, package) in used:
        return None
    running = row["packages"].get(package)
    if running is None or version not in state.release_set.get(package, ()):
        return None
    if not key(running) < key(version):
        return None
    return deployment_id, package, version


def first_closer(state: State, deployment_id: str, advisory_id: str) -> str | None:
    """The oldest released version newer than the one the deployment runs that lies outside
    every range of the advisory (§14), or None."""
    advisory = state.advisories[advisory_id]
    package = advisory["package"]
    running = state.deployments[deployment_id]["packages"][package]
    rows = state.releases.get(package, [])
    for _, text, _ in rows[bisect.bisect_right(rows, (key(running), "\uffff")):]:
        if not inside(text, advisory["ranges"]):
            return text
    return None


def closable(state: State, deployment_id: str, advisory_id: str) -> bool:
    """Whether any newer released version closes the exposure. Searched newest first: the
    newest release is usually past every range, so this answers in a step or two."""
    advisory = state.advisories[advisory_id]
    package = advisory["package"]
    rows = state.releases.get(package, [])
    floor = key(state.deployments[deployment_id]["packages"][package])
    for at in range(len(rows) - 1, -1, -1):
        v, text, _ = rows[at]
        if v <= floor:
            return False
        if not inside(text, advisory["ranges"]):
            return True
    return False


def _top_up(state: State, day: int, slots: int, upgrades: list, used: set) -> None:
    """Rule 4 of §1 with the §14 choice: among the open exposures in a window whose deployment
    and package have no upgrade yet and that some upgrade would close, take the heaviest on
    `day` (then deployment, then advisory) and add its oldest closing upgrade, until `slots`
    or none is left. A planner that kept rule 4 leaves no such exposure, and finding that out
    costs one cheap check per remaining exposure."""
    if len(upgrades) >= slots:
        return
    candidates = [(-state.exposure_weight(d, a, day), d, a)
                  for d in state.deployment_order if in_window(state, d, day)
                  for a, e in state.open[d].items()
                  if (d, e["package"]) not in used and closable(state, d, a)]
    for _, deployment_id, advisory_id in sorted(candidates):
        package = state.open[deployment_id][advisory_id]["package"]
        if (deployment_id, package) in used:
            continue
        used.add((deployment_id, package))
        upgrades.append((deployment_id, package, first_closer(state, deployment_id, advisory_id)))
        if len(upgrades) >= slots:
            return
