"""Reading the past (stage 3) and what was known of it (stage 4).

The end of day `D` is: every exposure interval opened by `D` and not closed by `D`, with the
version and `via` of its last change by `D`; each deployment's reset values with its changes
up to `D`; its last scan up to `D`. A late scan rewrites the intervals of its deployment, so a
day is shown as it is known now (`State.intervals`), or, with `known`, as the service knew it
at the end of day `known` (`State.intervals_known`; an exploit flag sent after that day is
not known either). An exposure's fix-by day follows its advisory's severity on the day read,
and an exposure accepted on that day is not overdue and weighs nothing (stage 4).

A past day's summary is worked out from the intervals and remembered in memory only
(`State.past`): one as known on an earlier day never changes again; one as known now is kept
until a late scan or an exploit flag changes the past (`State.past_version`).
"""
from __future__ import annotations

import bisect
from itertools import islice

from .model import State
from .rules import EXPLOITED_FACTOR, OVERDUE_FACTOR, fix_by

PAST_KEPT = 4096          # summaries of past days remembered at most


def _alive(interval: dict, day: int) -> bool:
    closed = interval["closed_day"]
    return interval["opened_day"] <= day and (closed is None or closed > day)


def _opened_day(interval: dict) -> int:
    return interval["opened_day"]


def _advisory_id(interval: dict) -> str:
    return interval["advisory_id"]


def _as_of(interval: dict, day: int) -> list:
    """The [day, version, via] change in force at the end of `day`."""
    changes = interval["changes"]
    at = bisect.bisect_right([c[0] for c in changes], day) - 1 if len(changes) > 1 else 0
    return changes[at]


def _alive_on(intervals: list[dict], day: int) -> list[dict]:
    """The intervals (in opening order) alive at the end of `day`."""
    end = bisect.bisect_right(intervals, day, key=_opened_day)
    return [i for i in islice(intervals, end)
            if i["closed_day"] is None or i["closed_day"] > day]


def criticality(state: State, deployment_id: str, day: int) -> int:
    """The deployment's criticality at the end of `day`."""
    level = state.deployments[deployment_id]["initial"]["criticality"]
    for change in state.changes_of[deployment_id]:
        if change["day"] > day:
            break
        level = change.get("criticality", level)
    return level


def deployment_at(state: State, deployment_id: str, day: int) -> dict:
    """The deployment as it stood at the end of `day`, as known now."""
    row = state.deployments[deployment_id]
    criticality_then, windows = row["initial"]["criticality"], row["initial"]["windows"]
    for change in state.changes_of[deployment_id]:
        if change["day"] > day:
            break
        criticality_then = change.get("criticality", criticality_then)
        windows = change.get("windows", windows)
    scans = state.scans_of[deployment_id]
    at = bisect.bisect_right(scans, day, key=lambda s: s["day"]) - 1
    scan = scans[at] if at >= 0 else None
    return {"deployment_id": deployment_id, "team_id": row["team_id"],
            "criticality": criticality_then, "windows": list(windows),
            "packages": [] if scan is None else
            [{"ecosystem": e, "package": p, "version": v} for e, p, v in scan["packages"]],
            "last_scan_day": None if scan is None else scan["day"]}


def exploited_day(state: State, advisory_id: str, day: int, known: int | None) -> int | None:
    """The day the advisory's exploitation began if it had begun by `day`, as known at the
    end of day `known` (None: now); else None."""
    began = state.advisories[advisory_id]["exploited_day"]
    if began is None or began > day or (known is not None
                                        and state.flagged[advisory_id] > known):
        return None
    return began


def _row(state: State, interval: dict, day: int, known: int | None) -> dict:
    deployment_id, advisory_id = interval["deployment_id"], interval["advisory_id"]
    advisory = state.advisories[advisory_id]
    _, version, reached = _as_of(interval, day)
    due = fix_by(interval["opened_day"], state.severity_on(advisory_id, day))
    until = state.accepted_until(deployment_id, advisory_id, day)
    return {"deployment_id": deployment_id, "advisory_id": advisory_id,
            "ecosystem": advisory["ecosystem"], "package": advisory["package"],
            "version": version, "via": list(reached), "opened_day": interval["opened_day"],
            "fix_by": due,
            "exploited": exploited_day(state, advisory_id, day, known) is not None,
            "overdue": day > due and until is None, "accepted_until": until}


def list_exposures(state: State, deployment_ids: list[str], after: tuple[str, str] | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                   limit: int, ecosystem: str | None, day: int,
                   known: int | None = None) -> tuple[list[dict], bool]:
    """A page of the exposures open at the end of `day` as known at the end of day `known`
    (None: now), as `State.list_exposures`."""
    start = 0 if after is None else bisect.bisect_left(deployment_ids, after[0])
    rows: list[dict] = []
    for deployment_id in deployment_ids[start:]:
        alive = sorted(_alive_on(state.intervals_known(deployment_id, known), day),
                       key=_advisory_id)
        for interval in alive:
            advisory_id = interval["advisory_id"]
            if after is not None and (deployment_id, advisory_id) <= after:
                continue
            if ecosystem is not None and state.advisories[advisory_id]["ecosystem"] != ecosystem:
                continue
            if len(rows) == limit:
                return rows, True
            rows.append(_row(state, interval, day, known))
    return rows, False


def summary(state: State, day: int, known: int | None = None) -> dict:
    """`GET /summary` as of the end of `day` (below the highest accepted day), as known at the
    end of day `known` (None, or the highest accepted day: now)."""
    if known is not None and known >= state.highest_day:
        known = None
    kept_as = (day, known, state.past_version if known is None else None)
    kept = state.past.get(kept_as)
    if kept is None:
        if len(state.past) >= PAST_KEPT:
            state.past.clear()
        kept = state.past[kept_as] = _worked_out(state, day, known)
    return dict(kept)


def _worked_out(state: State, day: int, known: int | None) -> dict:
    """§11 over the exposures open at the end of `day` as known at the end of `known`: `fix_by`
    and `weight` (rules.py) taken apart, per advisory once, as this runs over every interval."""
    count = overdue = exploited = risk = 0
    seen: dict[str, tuple[int, int, int]] = {}    # advisory -> severity, fix days, factor
    accepted = state.accepted
    for deployment_id in state.deployment_order:
        level = None
        for interval in _alive_on(state.intervals_known(deployment_id, known), day):
            advisory_id = interval["advisory_id"]
            found = seen.get(advisory_id)
            if found is None:
                severity = state.severity_on(advisory_id, day)
                began = exploited_day(state, advisory_id, day, known)
                found = seen[advisory_id] = (severity, fix_by(0, severity),
                                             1 if began is None else EXPLOITED_FACTOR)
            severity, days, factor = found
            count += 1
            exploited += factor != 1
            if (deployment_id, advisory_id) in accepted and \
                    state.accepted_until(deployment_id, advisory_id, day) is not None:
                continue
            if level is None:
                level = criticality(state, deployment_id, day)
            if day > interval["opened_day"] + days:
                overdue += 1
                risk += level * severity * factor * OVERDUE_FACTOR
            else:
                risk += level * severity * factor
    return {"day": day, "open_exposures": count, "overdue": overdue,
            "exploited_open": exploited, "risk": risk}
