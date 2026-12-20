"""The service's state and the mutations that change it.

Every change goes through `State.apply(mutation)`, a JSON-serialisable dict. The same function
runs when a request is served and when the journal is replayed after a restart, so the two
cannot disagree. `apply` does no checking: handlers check first, then apply.

A package is the pair `(ecosystem, name)` (stage 2). Versions are compared by
`versions.key(ecosystem, text)`: equal keys are the same version, however written. Records keep
the text a request wrote. A release may require versions of other packages (stage 3).

Exposures over time (stage 4). Requests are ordered by `day`, then by the order they were
accepted (`order`, a counter kept with the state). A scan, a publication, an amendment and a
withdrawal are each a *moment* of that order. Every exposure is kept as an interval (opened,
closed, and the version and `via` it had from each day on), built by visiting a deployment's
moments in order (`_scan_moment`, `_judge`). A moment dated today is the latest one, so it is
applied as it comes; a late scan (dated before the highest accepted day) rebuilds its
deployment's intervals from the end of its day (`_rebuild`), and the intervals it replaces are
kept with the day they stopped being what the service knew (`superseded`), for reads of what
was known (`intervals_known`). Documents of earlier format versions are read by `formats`.
"""
from __future__ import annotations

import bisect
from typing import Any

from .formats import FORMAT_VERSION, PLAIN  # noqa: F401  (re-exported)
from .replies import Replies
from .requires import compile_requires, via
from .rules import fix_by, weight
from .versions import key

FORMAT = "exposure-state"

Package = tuple[str, str]           # (ecosystem, name)
Moment = tuple[int, int]            # (day, order)


def inside(version_key: Any, bounds: list[tuple]) -> bool:
    """Whether a version (by key) lies in any range, given as (introduced, fixed) keys or None:
    `introduced` inclusive, `fixed` exclusive, None open."""
    for low, high in bounds:
        if (low is None or version_key >= low) and (high is None or version_key < high):
            return True
    return False


def range_keys(ecosystem: str, ranges: list[dict]) -> list[tuple]:
    return [(None if r["introduced"] is None else key(ecosystem, r["introduced"]),
             None if r["fixed"] is None else key(ecosystem, r["fixed"])) for r in ranges]


def _ranges(ranges: list[dict]) -> list[dict]:
    return [{"introduced": r["introduced"], "fixed": r["fixed"]} for r in ranges]


def _packages(scan: dict | None) -> dict[Package, str]:
    return {} if scan is None else {(e, p): v for e, p, v in sorted(scan["packages"])}


class State:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """Everything the service knows."""

    def __init__(self) -> None:
        self.load_reset({"teams": [], "deployments": [], "feed_token": "", "scanner_token": "",
                         "ops_token": ""})

    # --- reset -----------------------------------------------------------------------

    def load_reset(self, body: dict) -> None:  # pylint: disable=too-many-statements
        self.teams: dict[str, dict] = {t["team_id"]: {"team_id": t["team_id"]} for t in body["teams"]}
        self.caller_token: dict[str, str] = {}
        for role in ("feed", "scanner", "ops"):
            if body[f"{role}_token"]:
                self.caller_token[role] = body[f"{role}_token"]
        for team in body["teams"]:
            self.caller_token[f"team:{team['team_id']}"] = team["token"]
        self.tokens: dict[str, str] = {tok: caller for caller, tok in self.caller_token.items()}
        self.ever_tokens: set[str] = set(self.tokens)
        self.deployments: dict[str, dict] = {}
        for row in body["deployments"]:
            self.deployments[row["deployment_id"]] = {
                "deployment_id": row["deployment_id"], "team_id": row["team_id"],
                "criticality": row["criticality"], "windows": list(row["windows"]),
                "packages": {}, "last_scan_day": None,
                "initial": {"criticality": row["criticality"], "windows": list(row["windows"])}}
        self.deployment_order: list[str] = sorted(self.deployments)
        self.releases: dict[Package, list[tuple]] = {}     # package -> sorted [(key, text, day)]
        self.released: dict[Package, dict] = {}            # package -> {key: text}
        self.yanked: dict[Package, dict] = {}              # package -> {key: day}
        self.release_texts: dict[Package, list[str]] = {}  # package -> [text] ascending, not yanked
        self.requires: dict[Package, dict] = {}            # package -> {key: requires as given}
        self.needs: dict[Package, dict] = {}               # package -> {key: compiled requires}
        self.advisories: dict[str, dict] = {}
        self.bounds: dict[str, list[tuple]] = {}           # advisory -> range keys now
        self.revisions: dict[str, list[tuple]] = {}        # advisory -> [(day, order, bounds,
                                                           #   severity, ranges)]
        self.withdrawn_at: dict[str, Moment] = {}          # advisory -> its withdrawal
        self.flagged: dict[str, int] = {}                  # advisory -> day of its exploit flag
        self.by_package: dict[Package, list[str]] = {}     # package -> [advisory]
        self.running: dict[Package, set[str]] = {}         # package -> {deployment}
        self.vias: dict[str, dict] = {d: {} for d in self.deployments}   # d -> {package: via}
        self.open: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.open_by_ecosystem: dict[str, dict[str, int]] = {d: {} for d in self.deployments}
        self.open_count = 0
        self.intervals: dict[str, list[dict]] = {d: [] for d in self.deployments}
        self.current: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.superseded: dict[str, list[tuple[int, list]]] = {d: [] for d in self.deployments}
        self.scans: list[dict] = []
        self.scans_of: dict[str, list[dict]] = {d: [] for d in self.deployments}  # by moment
        self.changes: list[dict] = []
        self.changes_of: dict[str, list[dict]] = {d: [] for d in self.deployments}
        self.grants: list[dict] = []
        self.freezes: list[dict] = []
        self.frozen_spans: dict[str, list[tuple[int, int]]] = {}
        self.acceptances: list[dict] = []
        self.accepted: dict[tuple[str, str], list[tuple[int, int]]] = {}   # -> [(from, until)]
        self.plans: dict[int, dict] = {}
        self.idem = Replies()                              # (caller, key) -> response
        self.past: dict[tuple, dict] = {}                  # summaries of past days, never dumped
        self.past_version = 0                              # changes when a past day changes
        self.history_from = 0
        self.known_from = 0
        self.highest_day = 0
        self.order = 0
        self.seq = 0

    # --- mutations -------------------------------------------------------------------

    def apply(self, m: dict) -> None:
        """Apply one mutation (see the module doc)."""
        self.seq += 1
        getattr(self, "_apply_" + m["t"])(m)
        if "day" in m and m["t"] != "idem":
            self.highest_day = max(self.highest_day, m["day"])

    def _apply_reset(self, m: dict) -> None:
        self.load_reset(m["body"])
        self.seq = 1

    def _apply_release(self, m: dict) -> None:
        package, text = (m["ecosystem"], m["package"]), m["version"]
        k = key(package[0], text)
        row = (k, text, m["day"])
        rows = self.releases.setdefault(package, [])
        rows.insert(bisect.bisect(rows, row), row)
        self.released.setdefault(package, {})[k] = text
        self.yanked.setdefault(package, {})
        requires = m.get("requires") or []
        if requires:
            self.requires.setdefault(package, {})[k] = [
                ((package[0], r["package"]), r["range"]) for r in requires]
            self.needs.setdefault(package, {})[k] = compile_requires(package[0], requires)
        self._list_texts(package)

    def _apply_yank(self, m: dict) -> None:
        package = (m["ecosystem"], m["package"])
        k = key(package[0], m["version"])
        self.yanked[package][k] = m["day"]
        self._list_texts(package)

    def _list_texts(self, package: Package) -> None:
        yanked = self.yanked[package]
        self.release_texts[package] = [t for k, t, _ in self.releases[package] if k not in yanked]

    def _apply_advisory(self, m: dict) -> None:
        advisory_id, d = m["advisory_id"], m["day"]
        package = (m["ecosystem"], m["package"])
        self.advisories[advisory_id] = {
            "advisory_id": advisory_id, "ecosystem": package[0], "package": package[1],
            "ranges": _ranges(m["ranges"]), "severity": m["severity"],
            "likelihood": m["likelihood"], "published_day": d, "exploited_day": None,
            "amended_day": None, "withdrawn_day": None}
        self.by_package.setdefault(package, []).append(advisory_id)
        self.order += 1
        bounds = self.bounds[advisory_id] = range_keys(package[0], m["ranges"])
        self.revisions[advisory_id] = [(d, self.order, bounds, m["severity"],
                                        self.advisories[advisory_id]["ranges"])]
        self._advisory_moment(advisory_id, d)

    def _apply_amend(self, m: dict) -> None:
        advisory_id, d = m["advisory_id"], m["day"]
        advisory = self.advisories[advisory_id]
        if "ranges" in m:
            advisory["ranges"] = _ranges(m["ranges"])
            self.bounds[advisory_id] = range_keys(advisory["ecosystem"], m["ranges"])
        if "severity" in m:
            advisory["severity"] = m["severity"]
        advisory["amended_day"] = d
        self.order += 1
        self.revisions[advisory_id].append((d, self.order, self.bounds[advisory_id],
                                            advisory["severity"], advisory["ranges"]))
        self._advisory_moment(advisory_id, d)

    def _apply_withdraw(self, m: dict) -> None:
        advisory_id, d = m["advisory_id"], m["day"]
        self.advisories[advisory_id]["withdrawn_day"] = d
        self.order += 1
        self.withdrawn_at[advisory_id] = (d, self.order)
        self.bounds[advisory_id] = []
        self._advisory_moment(advisory_id, d)

    def _apply_exploited(self, m: dict) -> None:
        self.advisories[m["advisory_id"]]["exploited_day"] = m.get("since", m["day"])
        self.flagged[m["advisory_id"]] = m["day"]
        self.past_version += 1

    def _apply_scan(self, m: dict) -> None:
        deployment_id, d = m["deployment_id"], m["day"]
        self.order += 1
        scan = {"deployment_id": deployment_id, "day": d,
                "packages": [list(p) for p in m["packages"]],
                "order": self.order, "received": max(self.highest_day, d)}
        self.scans.append(scan)
        scans = self.scans_of[deployment_id]
        scans.insert(bisect.bisect_right(scans, d, key=_day), scan)
        if d < self.highest_day:
            self._rebuild(deployment_id, scan)
            self.past_version += 1
        else:
            checked = self._scan_moment(deployment_id, d, _packages(scan))
            for advisory_id in checked:
                self._sync(deployment_id, advisory_id)
        self.deployments[deployment_id]["last_scan_day"] = scans[-1]["day"]

    def _apply_change(self, m: dict) -> None:
        row = self.deployments[m["deployment_id"]]
        if "criticality" in m:
            row["criticality"] = m["criticality"]
        if "windows" in m:
            row["windows"] = list(m["windows"])
        change = {k: v for k, v in m.items() if k != "t"}
        self.changes.append(change)
        self.changes_of[m["deployment_id"]].append(change)

    def _apply_freeze(self, m: dict) -> None:
        record = {"deployment_id": m["deployment_id"], "from": m["from"], "until": m["until"],
                  "day": m["day"]}
        self.freezes.append(record)
        self.frozen_spans.setdefault(m["deployment_id"], []).append((m["from"], m["until"]))

    def _apply_accept(self, m: dict) -> None:
        record = {"deployment_id": m["deployment_id"], "advisory_id": m["advisory_id"],
                  "from": m["day"], "until": m["until"]}
        self.acceptances.append(record)
        self.accepted.setdefault((m["deployment_id"], m["advisory_id"]), []).append(
            (m["day"], m["until"]))

    def _apply_token(self, m: dict) -> None:
        caller, token = m["caller"], m["token"]
        old = self.caller_token.get(caller)
        if old is not None:
            self.tokens.pop(old, None)
        self.caller_token[caller] = token
        self.tokens[token] = caller
        self.ever_tokens.add(token)
        self.grants.append({"caller": caller, "day": m["day"]})

    def _apply_plan(self, m: dict) -> None:
        self.plans[m["day"]] = {"day": m["day"], "slots": m["slots"],
                                "upgrades": [list(u) for u in m["upgrades"]]}

    def _apply_idem(self, m: dict) -> None:
        self.idem[(m["caller"], m["key"])] = {"path": m["path"], "body": m["body"],
                                              "status": m["status"], "raw": m["raw"]}

    # --- releases, freezes, acceptances -----------------------------------------------

    def release_of(self, package: Package, version: str) -> str | None:
        """The release that is the same version as `version`, as it was released, or None."""
        return self.released.get(package, {}).get(key(package[0], version))

    def requires_of(self, package: Package, version: str) -> list[dict]:
        """What the release that `version` is the same version as requires, as given."""
        found = self.requires.get(package, {}).get(key(package[0], version), ())
        return [{"package": dep[1], "range": dict(rng)} for dep, rng in found]

    def release_view(self, package: Package, version: str) -> dict:
        released = self.release_of(package, version)
        day = next(d for k, t, d in self.releases[package] if t == released)
        return {"ecosystem": package[0], "package": package[1], "version": released,
                "day": day, "requires": self.requires_of(package, released)}

    def is_yanked(self, package: Package, version: str) -> bool:
        return key(package[0], version) in self.yanked.get(package, {})

    def frozen_on(self, day: int) -> set[str]:
        """The deployments frozen on `day`."""
        return {d for d, spans in self.frozen_spans.items()
                if any(start <= day <= end for start, end in spans)}

    def accepted_until(self, deployment_id: str, advisory_id: str, day: int) -> int | None:
        """The highest `until` among the acceptances of the pair that cover `day`, or None."""
        spans = self.accepted.get((deployment_id, advisory_id))
        if not spans:
            return None
        return max((until for start, until in spans if start <= day <= until), default=None)

    def accepted_on(self, day: int) -> dict[str, dict[str, int]]:
        """{deployment: {advisory: accepted_until}} for the open exposures accepted on `day`."""
        found: dict[str, dict[str, int]] = {}
        for (deployment_id, advisory_id), _ in self.accepted.items():
            if advisory_id in self.open[deployment_id]:
                until = self.accepted_until(deployment_id, advisory_id, day)
                if until is not None:
                    found.setdefault(deployment_id, {})[advisory_id] = until
        return found

    # --- advisories over time -----------------------------------------------------------

    def severity_on(self, advisory_id: str, day: int) -> int:
        """The advisory's severity at the end of `day` (its publication's before then)."""
        revisions = self.revisions[advisory_id]
        at = bisect.bisect_right(revisions, day, key=_first) - 1
        return revisions[max(at, 0)][3]

    def _bounds_at(self, advisory_id: str, at: Moment) -> list[tuple]:
        """The ranges (as keys) the advisory has at moment `at`: none once withdrawn."""
        withdrawn = self.withdrawn_at.get(advisory_id)
        if withdrawn is not None and withdrawn <= at:
            return []
        found: list[tuple] = []
        for day, order, bounds, *_ in self.revisions[advisory_id]:
            if (day, order) > at:
                break
            found = bounds
        return found

    # --- exposures over time ------------------------------------------------------------

    def _advisory_moment(self, advisory_id: str, d: int) -> None:
        """An advisory changed now: judge it on every deployment running its package."""
        advisory = self.advisories[advisory_id]
        package = (advisory["ecosystem"], advisory["package"])
        for deployment_id in sorted(self.running.get(package, ())):
            self._judge(deployment_id, advisory_id, d)
            self._sync(deployment_id, advisory_id)

    def _set_running(self, deployment_id: str, packages: dict[Package, str]) -> None:
        row = self.deployments[deployment_id]
        for package in row["packages"]:
            self.running[package].discard(deployment_id)
        row["packages"] = packages
        for package in packages:
            self.running.setdefault(package, set()).add(deployment_id)
        self.vias[deployment_id] = via(self.needs, packages)

    def _scan_moment(self, deployment_id: str, d: int, packages: dict[Package, str],
                     at: Moment | None = None) -> set[str]:
        """The deployment runs `packages` from this moment on: judge every advisory of them
        and every exposure held. Returns the advisories judged."""
        self._set_running(deployment_id, packages)
        checked = {a for package in packages for a in self.by_package.get(package, ())}
        checked.update(self.current[deployment_id])
        for advisory_id in sorted(checked):
            self._judge(deployment_id, advisory_id, d, at)
        return checked

    def _judge(self, deployment_id: str, advisory_id: str, d: int,
               at: Moment | None = None) -> None:
        """Rule 2 at one moment of day `d` (`at`, or now): open, change or close the exposure
        of the deployment to the advisory. A change replaces one made earlier the same day."""
        advisory = self.advisories[advisory_id]
        package = (advisory["ecosystem"], advisory["package"])
        running = self.deployments[deployment_id]["packages"].get(package)
        bounds = self.bounds[advisory_id] if at is None else self._bounds_at(advisory_id, at)
        held = self.current[deployment_id]
        interval = held.get(advisory_id)
        if running is None or not inside(key(package[0], running), bounds):
            if interval is not None:
                interval["closed_day"] = d
                del held[advisory_id]
            return
        if interval is None:
            interval = held[advisory_id] = {"deployment_id": deployment_id,
                                            "advisory_id": advisory_id, "opened_day": d,
                                            "closed_day": None, "changes": []}
            self.intervals[deployment_id].append(interval)
        change = [d, running, self.vias[deployment_id].get(package, [])]
        changes = interval["changes"]
        if changes and changes[-1][0] == d:
            changes.pop()
        if not changes or changes[-1][1:] != change[1:]:
            changes.append(change)

    def _rebuild(self, deployment_id: str, scan: dict) -> None:
        """A late scan: the deployment's intervals as they stood at the end of the scan's day,
        then that scan and every later moment of the deployment again, in order."""
        d, old = scan["day"], self.intervals[deployment_id]
        self.superseded[deployment_id].append((scan["received"], old))
        kept, held = [], {}
        for interval in old:
            closed = interval["closed_day"]
            if interval["opened_day"] > d:
                continue
            if closed is not None and closed <= d:
                kept.append(interval)
                continue
            interval = {**interval, "closed_day": None,
                        "changes": [c for c in interval["changes"] if c[0] <= d]}
            kept.append(interval)
            held[interval["advisory_id"]] = interval
        self.intervals[deployment_id], self.current[deployment_id] = kept, held
        scans = self.scans_of[deployment_id]
        at = next(i for i, s in enumerate(scans) if s is scan)
        self._set_running(deployment_id, _packages(scans[at - 1] if at else None))
        moments: list[tuple] = [(s["day"], s["order"], s) for s in scans[at:]]
        packages = set(self.deployments[deployment_id]["packages"])
        for s in scans[at:]:
            packages.update((e, p) for e, p, _ in s["packages"])
        for package in packages:
            for advisory_id in self.by_package.get(package, ()):
                moments += [(day, order, advisory_id)
                            for day, order, *_ in self.revisions[advisory_id] if day > d]
                withdrawn = self.withdrawn_at.get(advisory_id)
                if withdrawn is not None and withdrawn[0] > d:
                    moments.append((*withdrawn, advisory_id))
        moments.sort(key=lambda m: m[:2])
        for day, order, what in moments:
            if isinstance(what, dict):
                self._scan_moment(deployment_id, day, _packages(what), (day, order))
            else:
                self._judge(deployment_id, what, day, (day, order))
        for advisory_id in {*self.open[deployment_id], *held, *self.current[deployment_id]}:
            self._sync(deployment_id, advisory_id)

    def _sync(self, deployment_id: str, advisory_id: str) -> None:
        """The open-exposure record of the pair (read by views and the planner) from its
        interval; its `fix_by` from the advisory's severity now (rule 5, stage 4)."""
        held, interval = self.open[deployment_id], self.current[deployment_id].get(advisory_id)
        advisory = self.advisories[advisory_id]
        counts = self.open_by_ecosystem[deployment_id]
        if interval is None:
            if held.pop(advisory_id, None) is not None:
                counts[advisory["ecosystem"]] -= 1
                self.open_count -= 1
            return
        if advisory_id not in held:
            counts[advisory["ecosystem"]] = counts.get(advisory["ecosystem"], 0) + 1
            self.open_count += 1
        _, version, reached = interval["changes"][-1]
        held[advisory_id] = {
            "deployment_id": deployment_id, "advisory_id": advisory_id,
            "ecosystem": advisory["ecosystem"], "package": advisory["package"],
            "version": version, "via": reached, "opened_day": interval["opened_day"],
            "fix_by": fix_by(interval["opened_day"], advisory["severity"])}

    def intervals_known(self, deployment_id: str, known: int | None) -> list[dict]:
        """The deployment's intervals as the service knew them at the end of day `known`
        (None: now): those a late scan received after that day replaced, if any."""
        if known is not None:
            for received, old in self.superseded[deployment_id]:
                if received > known:
                    return old
        return self.intervals[deployment_id]

    def start_history(self, version: int) -> None:
        """The state was written by an earlier stage's service (format `version`): leave it as
        an import of that service's export at this point would. Reads of what was known, and
        late scans, start at the highest day (stage 4, "Upgrades"); reads of the past start
        there too when the service kept no history (stage 3, "Upgrades")."""
        self.known_from = self.highest_day
        self.order = 0
        for scan in self.scans:
            scan["order"], scan["received"] = 0, scan["day"]
        for advisory_id, revisions in self.revisions.items():
            self.revisions[advisory_id] = [(r[0], 0, *r[2:]) for r in revisions]
        self.flagged = {a: r["exploited_day"] for a, r in self.advisories.items()
                        if r["exploited_day"] is not None}
        self.past.clear()
        if version >= 3:
            return
        self.history_from = self.highest_day
        for intervals in self.intervals.values():
            for interval in intervals:
                interval["changes"] = [[interval["opened_day"], *interval["changes"][-1][1:]]]
            intervals.sort(key=lambda i: (i["opened_day"], i["advisory_id"]))
        for row in self.deployments.values():
            row["initial"] = {"criticality": row["criticality"], "windows": list(row["windows"])}

    # --- views -----------------------------------------------------------------------

    def deployment_view(self, deployment_id: str) -> dict:
        row = self.deployments[deployment_id]
        return {"deployment_id": deployment_id, "team_id": row["team_id"],
                "criticality": row["criticality"], "windows": list(row["windows"]),
                "packages": [{"ecosystem": e, "package": p, "version": v}
                             for (e, p), v in row["packages"].items()],
                "last_scan_day": row["last_scan_day"]}

    def advisory_view(self, advisory_id: str) -> dict:
        a = self.advisories[advisory_id]
        return {**a, "ranges": [dict(r) for r in a["ranges"]]}

    def exposure_view(self, deployment_id: str, advisory_id: str) -> dict:
        e = self.open[deployment_id][advisory_id]
        until = self.accepted_until(deployment_id, advisory_id, self.highest_day)
        return {**e, "via": list(e["via"]),
                "exploited": self.advisories[advisory_id]["exploited_day"] is not None,
                "overdue": self.highest_day > e["fix_by"] and until is None,
                "accepted_until": until}

    def open_rows(self) -> list[dict]:
        """Every open exposure record, in (deployment_id, advisory_id) order. The records are
        the live ones: read them, never change them."""
        return [e for d in self.deployment_order for _, e in sorted(self.open[d].items())]

    def exposure_weight(self, deployment_id: str, advisory_id: str, d: int) -> int:
        """§11 on day `d`: 0 while the exposure is accepted."""
        if self.accepted_until(deployment_id, advisory_id, d) is not None:
            return 0
        e = self.open[deployment_id][advisory_id]
        a = self.advisories[advisory_id]
        return weight(self.deployments[deployment_id]["criticality"], a["severity"],
                      a["exploited_day"], e["fix_by"], d)

    def list_exposures(self, deployment_ids: list[str], after: tuple[str, str] | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                       limit: int, ecosystem: str | None = None) -> tuple[list[dict], bool]:
        """A page of open exposures among sorted `deployment_ids` that sort after `after`, of
        packages in `ecosystem` when given."""
        start = 0
        if after is not None:
            start = bisect.bisect_left(deployment_ids, after[0])
        rows: list[dict] = []
        for deployment_id in deployment_ids[start:]:
            held = self.open[deployment_id]
            if not held or (ecosystem is not None
                            and not self.open_by_ecosystem[deployment_id].get(ecosystem)):
                continue
            for advisory_id in sorted(held):
                if after is not None and (deployment_id, advisory_id) <= after:
                    continue
                if ecosystem is not None and held[advisory_id]["ecosystem"] != ecosystem:
                    continue
                if len(rows) == limit:
                    return rows, True
                rows.append(self.exposure_view(deployment_id, advisory_id))
        return rows, False

    def summary(self) -> dict:
        d = self.highest_day
        overdue = exploited = risk = 0
        for deployment_id, held in self.open.items():
            criticality = self.deployments[deployment_id]["criticality"]
            for advisory_id, e in held.items():
                a = self.advisories[advisory_id]
                if a["exploited_day"] is not None:
                    exploited += 1
                if self.accepted_until(deployment_id, advisory_id, d) is not None:
                    continue
                if d > e["fix_by"]:
                    overdue += 1
                risk += weight(criticality, a["severity"], a["exploited_day"], e["fix_by"], d)
        return {"day": d, "open_exposures": self.open_count, "overdue": overdue,
                "exploited_open": exploited, "risk": risk}

    # --- whole-state documents ---------------------------------------------------------

    def dump(self) -> dict[str, Any]:
        """Everything, as JSON-ready data (the body of a snapshot and of an export)."""
        return {
            "teams": sorted(self.teams),
            "caller_token": dict(self.caller_token),
            "ever_tokens": sorted(self.ever_tokens),
            "deployments": [{**row, "packages": [[e, p, v] for (e, p), v in row["packages"].items()]}
                            for row in (self.deployments[d] for d in self.deployment_order)],
            "releases": [[e, p, text, d, self.requires_of((e, p), text)]
                         for (e, p), rows in sorted(self.releases.items())
                         for _, text, d in rows],
            "yanks": [[e, p, self.released[(e, p)][k], d]
                      for (e, p), marks in sorted(self.yanked.items())
                      for k, d in sorted(marks.items(), key=lambda kv: (kv[1], kv[0]))],
            "advisories": list(self.advisories.values()),
            "revisions": [[a, d, order, ranges, severity]
                          for a, rows in self.revisions.items()
                          for d, order, _, severity, ranges in rows],
            "withdrawals": [[a, d, order] for a, (d, order) in self.withdrawn_at.items()],
            "flags": [[a, d] for a, d in self.flagged.items()],
            "exposures": [i for d in self.deployment_order for i in self.intervals[d]],
            "superseded": [[d, received, old] for d in self.deployment_order
                           for received, old in self.superseded[d]],
            "scans": self.scans,
            "changes": self.changes,
            "grants": self.grants,
            "freezes": self.freezes,
            "acceptances": self.acceptances,
            "plans": [self.plans[d] for d in sorted(self.plans)],
            "idem": self.idem.dumped(),
            "history_from": self.history_from,
            "known_from": self.known_from,
            "highest_day": self.highest_day,
            "order": self.order,
        }

    @classmethod
    def load(cls, doc: dict, replies: Replies | None = None) -> "State":  # pylint: disable=too-many-locals,too-many-statements
        """The state a version-4 `dump` describes. Raises KeyError/TypeError/ValueError on a
        bad one. `doc` must have been parsed for this call: its interval records are kept.
        `replies`, when given, stands for its "idem" (then absent from `doc`)."""
        s = cls()
        s.teams = {t: {"team_id": t} for t in doc["teams"]}
        s.caller_token = dict(doc["caller_token"])
        s.tokens = {tok: caller for caller, tok in s.caller_token.items()}
        s.ever_tokens = set(doc["ever_tokens"])
        s.deployments = {}
        for row in doc["deployments"]:
            s.deployments[row["deployment_id"]] = {
                "deployment_id": row["deployment_id"], "team_id": row["team_id"],
                "criticality": row["criticality"], "windows": list(row["windows"]),
                "packages": {(e, p): v for e, p, v in row["packages"]},
                "last_scan_day": row["last_scan_day"],
                "initial": {"criticality": row["initial"]["criticality"],
                            "windows": list(row["initial"]["windows"])}}
        s.deployment_order = sorted(s.deployments)
        for name in ("vias", "open", "open_by_ecosystem", "current"):
            setattr(s, name, {d: {} for d in s.deployments})
        for name in ("intervals", "superseded", "scans_of", "changes_of"):
            setattr(s, name, {d: [] for d in s.deployments})
        s.running = {}
        for deployment_id, row in s.deployments.items():
            for package in row["packages"]:
                s.running.setdefault(package, set()).add(deployment_id)
        for e, p, text, d, requires in doc["releases"]:
            s._apply_release({"ecosystem": e, "package": p, "version": text, "day": d,
                              "requires": requires})
        for e, p, text, d in doc["yanks"]:
            s._apply_yank({"ecosystem": e, "package": p, "version": text, "day": d})
        for a in doc["advisories"]:
            s.advisories[a["advisory_id"]] = {
                "advisory_id": a["advisory_id"], "ecosystem": a["ecosystem"],
                "package": a["package"], "ranges": _ranges(a["ranges"]),
                "severity": a["severity"], "likelihood": a["likelihood"],
                "published_day": a["published_day"], "exploited_day": a["exploited_day"],
                "amended_day": a["amended_day"], "withdrawn_day": a["withdrawn_day"]}
            s.by_package.setdefault((a["ecosystem"], a["package"]), []).append(a["advisory_id"])
        for a, d, order, ranges, severity in doc["revisions"]:
            bounds = range_keys(s.advisories[a]["ecosystem"], ranges)
            s.revisions.setdefault(a, []).append((d, order, bounds, severity, _ranges(ranges)))
            s.bounds[a] = bounds
        for a, d, order in doc["withdrawals"]:
            s.withdrawn_at[a] = (d, order)
            s.bounds[a] = []
        s.flagged = {a: d for a, d in doc["flags"]}
        for deployment_id, row in s.deployments.items():
            s.vias[deployment_id] = via(s.needs, row["packages"])
        for interval in doc["exposures"]:     # parsed for this load alone: kept as they are
            d, a = interval["deployment_id"], interval["advisory_id"]
            s.intervals[d].append(interval)
            if interval["closed_day"] is None:
                s.current[d][a] = interval
                s._sync(d, a)
        for d, received, old in doc["superseded"]:
            s.superseded[d].append((received, old))
        s.scans = [dict(scan) for scan in doc["scans"]]
        for scan in s.scans:
            s.scans_of[scan["deployment_id"]].append(scan)
        for scans in s.scans_of.values():
            scans.sort(key=lambda scan: (scan["day"], scan["order"]))
        s.changes = list(doc["changes"])
        for change in s.changes:
            s.changes_of[change["deployment_id"]].append(change)
        s.grants = list(doc["grants"])
        for f in doc["freezes"]:
            s._apply_freeze(f)
        for record in doc["acceptances"]:
            s._apply_accept({**record, "day": record["from"]})
        s.plans = {p["day"]: {"day": p["day"], "slots": p["slots"], "upgrades": p["upgrades"]}
                   for p in doc["plans"]}
        s.idem = replies if replies is not None else Replies(
            {(c, k): r for c, k, r in doc["idem"]})
        s.history_from = doc["history_from"]
        s.known_from = doc["known_from"]
        s.highest_day = doc["highest_day"]
        s.order = doc["order"]
        s.seq = 1
        return s


def _day(scan: dict) -> int:
    return scan["day"]


def _first(row: tuple) -> int:
    return row[0]

