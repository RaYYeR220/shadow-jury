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
from typing import Callable

from .model import State
from .versions import inside, key

log = logging.getLogger("exposure.planning")

POLICIES = ("candidate", "reference")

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
    """Copies of the state in the shapes `make_plan` takes."""
    return {
        "deployments": {d: {"criticality": row["criticality"], "windows": list(row["windows"]),
                            "packages": dict(row["packages"])}
                        for d, row in state.deployments.items()},
        "releases": {p: [text for _, text, _ in rows] for p, rows in state.releases.items()},
        "advisories": {a: {"package": row["package"],
                           "ranges": [dict(r) for r in row["ranges"]],
                           "severity": row["severity"], "likelihood": row["likelihood"],
                           "published_day": row["published_day"],
                           "exploited_day": row["exploited_day"]}
                       for a, row in state.advisories.items()},
        "exposures": [{"deployment_id": d, "advisory_id": a, **e}
                      for d in state.deployment_order for a, e in sorted(state.open[d].items())],
    }


def make_plan(state: State, day: int, slots: int, planner: MakePlan | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
              policy: str) -> list[tuple[str, str, str]]:
    chosen: list = []
    if planner is not None:
        try:
            chosen = list(planner(day, slots, policy=policy, **planner_input(state)))
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("planner failed on day %s; the guard plans alone", day)
            chosen = []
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
    return upgrades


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


def _top_up(state: State, day: int, slots: int, upgrades: list, used: set) -> None:
    """Rule 4 of §1 with the §14 choice: rank the open exposures in a window by weight on
    `day` (then deployment, then advisory) and add one closing upgrade for each deployment and
    package not yet in the plan, until `slots` or the list ends."""
    if len(upgrades) >= slots:
        return
    ranked = sorted(
        ((-state.exposure_weight(d, a, day), d, a)
         for d in state.deployment_order if in_window(state, d, day) for a in state.open[d]))
    for _, deployment_id, advisory_id in ranked:
        package = state.open[deployment_id][advisory_id]["package"]
        if (deployment_id, package) in used:
            continue
        target = first_closer(state, deployment_id, advisory_id)
        if target is None:
            continue
        used.add((deployment_id, package))
        upgrades.append((deployment_id, package, target))
        if len(upgrades) >= slots:
            return
