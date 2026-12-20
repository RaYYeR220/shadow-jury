"""Reading the past (stage 3): the fleet as it stood at the end of an earlier day.

A day never changes once a later day is accepted (stale_time), so the end of day `D` is: every
exposure interval opened by `D` and not closed by `D`, with the version and `via` of its last
change by `D`; each deployment's reset values with its changes up to `D`; its last scan up to
`D`. A finished day's summary is kept when the next day starts (`State.apply`); a day on which
nothing happened is worked out from the intervals once and remembered in memory only
(`State.quiet_days`), so reading never changes the state.
"""
from __future__ import annotations

import bisect

from .model import State
from .rules import weight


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


def criticality(state: State, deployment_id: str, day: int) -> int:
    return deployment_at(state, deployment_id, day)["criticality"]


def deployment_at(state: State, deployment_id: str, day: int) -> dict:
    """The deployment as it stood at the end of `day`."""
    row = state.deployments[deployment_id]
    criticality_then, windows = row["initial"]["criticality"], row["initial"]["windows"]
    for change in state.changes_of[deployment_id]:
        if change["day"] > day:
            break
        criticality_then = change.get("criticality", criticality_then)
        windows = change.get("windows", windows)
    scans = state.scans_of[deployment_id]
    at = bisect.bisect_right([s["day"] for s in scans], day) - 1
    scan = scans[at] if at >= 0 else None
    return {"deployment_id": deployment_id, "team_id": row["team_id"],
            "criticality": criticality_then, "windows": list(windows),
            "packages": [] if scan is None else
            [{"ecosystem": e, "package": p, "version": v} for e, p, v in scan["packages"]],
            "last_scan_day": None if scan is None else scan["day"]}


def _row(state: State, interval: dict, day: int) -> dict:
    advisory = state.advisories[interval["advisory_id"]]
    _, version, reached = _as_of(interval, day)
    exploited_day = advisory["exploited_day"]
    return {"deployment_id": interval["deployment_id"], "advisory_id": interval["advisory_id"],
            "ecosystem": advisory["ecosystem"], "package": advisory["package"],
            "version": version, "via": list(reached), "opened_day": interval["opened_day"],
            "fix_by": interval["fix_by"],
            "exploited": exploited_day is not None and exploited_day <= day,
            "overdue": day > interval["fix_by"]}


def list_exposures(state: State, deployment_ids: list[str], after: tuple[str, str] | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                   limit: int, ecosystem: str | None, day: int) -> tuple[list[dict], bool]:
    """A page of the exposures open at the end of `day`, as `State.list_exposures`."""
    start = 0 if after is None else bisect.bisect_left(deployment_ids, after[0])
    rows: list[dict] = []
    for deployment_id in deployment_ids[start:]:
        intervals = state.intervals[deployment_id]          # in opening order
        opened = intervals[:bisect.bisect_right(intervals, day, key=_opened_day)]
        alive = sorted((i for i in opened if _alive(i, day)), key=_advisory_id)
        for interval in alive:
            advisory_id = interval["advisory_id"]
            if after is not None and (deployment_id, advisory_id) <= after:
                continue
            if ecosystem is not None and state.advisories[advisory_id]["ecosystem"] != ecosystem:
                continue
            if len(rows) == limit:
                return rows, True
            rows.append(_row(state, interval, day))
    return rows, False


def summary(state: State, day: int) -> dict:
    """`GET /summary` as of the end of `day` (at most the highest accepted day)."""
    if day == state.highest_day:
        return state.summary()
    kept = state.day_summaries.get(day) or state.quiet_days.get(day)
    if kept is None:
        kept = state.quiet_days[day] = _worked_out(state, day)
    return dict(kept)


def _worked_out(state: State, day: int) -> dict:
    count = overdue = exploited = risk = 0
    for deployment_id, intervals in state.intervals.items():
        level = None
        for interval in intervals:
            if not _alive(interval, day):
                continue
            if level is None:
                level = criticality(state, deployment_id, day)
            advisory = state.advisories[interval["advisory_id"]]
            exploited_day = advisory["exploited_day"]
            if exploited_day is not None and exploited_day > day:
                exploited_day = None
            count += 1
            overdue += day > interval["fix_by"]
            exploited += exploited_day is not None
            risk += weight(level, advisory["severity"], exploited_day, interval["fix_by"], day)
    return {"day": day, "open_exposures": count, "overdue": overdue,
            "exploited_open": exploited, "risk": risk}
