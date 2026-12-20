"""The service's state and the mutations that change it.

Every change goes through `State.apply(mutation)`, a JSON-serialisable dict. The same function
runs when a request is served and when the journal is replayed after a restart, so the two
cannot disagree. `apply` does no checking: handlers check first, then apply.

A package is the pair `(ecosystem, name)` (stage 2). Versions are compared by
`versions.key(ecosystem, text)`: equal keys are the same version, however written. Records keep
the text a request wrote. A release may require versions of other packages (stage 3).

Every exposure is kept as an interval (opened, closed, and the version and `via` it had from
each day on), and a finished day's summary is kept, so the past can be read back (`history`).
Documents of earlier format versions are read by `formats`.
"""
from __future__ import annotations

import bisect
from typing import Any

from .formats import FORMAT_VERSION, PLAIN  # noqa: F401  (re-exported)
from .requires import compile_requires, via
from .rules import fix_by, weight
from .versions import key

FORMAT = "exposure-state"

Package = tuple[str, str]           # (ecosystem, name)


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


class State:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """Everything the service knows."""

    def __init__(self) -> None:
        self.load_reset({"teams": [], "deployments": [], "feed_token": "", "scanner_token": "",
                         "ops_token": ""})

    # --- reset -----------------------------------------------------------------------

    def load_reset(self, body: dict) -> None:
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
        self.bounds: dict[str, list[tuple]] = {}           # advisory -> range keys
        self.by_package: dict[Package, list[str]] = {}     # package -> [advisory]
        self.running: dict[Package, set[str]] = {}         # package -> {deployment}
        self.vias: dict[str, dict] = {d: {} for d in self.deployments}   # d -> {package: via}
        self.open: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.open_by_ecosystem: dict[str, dict[str, int]] = {d: {} for d in self.deployments}
        self.open_count = 0
        self.intervals: dict[str, list[dict]] = {d: [] for d in self.deployments}
        self.current: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.scans: list[dict] = []
        self.scans_of: dict[str, list[dict]] = {d: [] for d in self.deployments}
        self.changes: list[dict] = []
        self.changes_of: dict[str, list[dict]] = {d: [] for d in self.deployments}
        self.grants: list[dict] = []
        self.freezes: list[dict] = []
        self.frozen_spans: dict[str, list[tuple[int, int]]] = {}
        self.plans: dict[int, dict] = {}
        self.idem: dict[tuple[str, str], dict] = {}
        self.day_summaries: dict[int, dict] = {}           # finished day -> its summary
        self.quiet_days: dict[int, dict] = {}              # read cache, never dumped
        self.history_from = 0
        self.highest_day = 0
        self.seq = 0

    # --- mutations -------------------------------------------------------------------

    def apply(self, m: dict) -> None:
        """Apply one mutation (see the module doc). The first change of a later day closes the
        day before: its summary is kept for reads of the past."""
        self.seq += 1
        if m["t"] not in ("idem", "reset") and m.get("day", -1) > self.highest_day:
            self.day_summaries[self.highest_day] = self.summary()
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
            "ranges": [{"introduced": r["introduced"], "fixed": r["fixed"]} for r in m["ranges"]],
            "severity": m["severity"], "likelihood": m["likelihood"],
            "published_day": d, "exploited_day": None}
        bounds = self.bounds[advisory_id] = range_keys(package[0], m["ranges"])
        self.by_package.setdefault(package, []).append(advisory_id)
        for deployment_id in sorted(self.running.get(package, ())):
            running = self.deployments[deployment_id]["packages"][package]
            if inside(key(package[0], running), bounds):
                self._open(deployment_id, advisory_id, package, running, d)

    def _apply_exploited(self, m: dict) -> None:
        self.advisories[m["advisory_id"]]["exploited_day"] = m["day"]

    def _apply_scan(self, m: dict) -> None:
        deployment_id, d = m["deployment_id"], m["day"]
        row = self.deployments[deployment_id]
        for package in row["packages"]:
            self.running[package].discard(deployment_id)
        row["packages"] = {(e, p): v for e, p, v in sorted(m["packages"])}
        for package in row["packages"]:
            self.running.setdefault(package, set()).add(deployment_id)
        row["last_scan_day"] = d
        scan = {"deployment_id": deployment_id, "day": d,
                "packages": [list(p) for p in m["packages"]]}
        self.scans.append(scan)
        self.scans_of[deployment_id].append(scan)
        self.vias[deployment_id] = via(self.needs, row["packages"])
        self._reevaluate(deployment_id, d)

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

    # --- releases and freezes ----------------------------------------------------------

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

    # --- exposures -------------------------------------------------------------------

    def _open(self, deployment_id: str, advisory_id: str, package: Package, running: str,
              d: int) -> None:
        severity = self.advisories[advisory_id]["severity"]
        reached = self.vias[deployment_id].get(package, [])
        record = {"deployment_id": deployment_id, "advisory_id": advisory_id,
                  "ecosystem": package[0], "package": package[1], "version": running,
                  "via": reached, "opened_day": d, "fix_by": fix_by(d, severity)}
        self.open[deployment_id][advisory_id] = record
        interval = {"deployment_id": deployment_id, "advisory_id": advisory_id,
                    "opened_day": d, "fix_by": record["fix_by"], "closed_day": None,
                    "changes": [[d, running, reached]]}
        self.intervals[deployment_id].append(interval)
        self.current[deployment_id][advisory_id] = interval
        counts = self.open_by_ecosystem[deployment_id]
        counts[package[0]] = counts.get(package[0], 0) + 1
        self.open_count += 1

    def _reevaluate(self, deployment_id: str, d: int) -> None:
        """Open, keep or close the exposures of one deployment after a scan on day `d` (§9)."""
        packages = self.deployments[deployment_id]["packages"]
        vias = self.vias[deployment_id]
        holding: dict[str, tuple[Package, str]] = {}
        for package, running in packages.items():
            advisories = self.by_package.get(package)
            if not advisories:
                continue
            k = key(package[0], running)
            for advisory_id in advisories:
                if inside(k, self.bounds[advisory_id]):
                    holding[advisory_id] = (package, running)
        held = self.open[deployment_id]
        counts = self.open_by_ecosystem[deployment_id]
        for advisory_id in [a for a in held if a not in holding]:
            exposure = held.pop(advisory_id)
            self.current[deployment_id].pop(advisory_id)["closed_day"] = d
            counts[exposure["ecosystem"]] -= 1
            self.open_count -= 1
        for advisory_id, (package, running) in holding.items():
            if advisory_id in held:
                record, reached = held[advisory_id], vias.get(package, [])
                if (record["version"], record["via"]) != (running, reached):
                    record["version"], record["via"] = running, reached
                    changes = self.current[deployment_id][advisory_id]["changes"]
                    if changes[-1][0] == d:
                        changes[-1] = [d, running, reached]
                    else:
                        changes.append([d, running, reached])
            else:
                self._open(deployment_id, advisory_id, package, running, d)

    def start_history(self) -> None:
        """Reads of the past start at the highest day: the state was written by an earlier
        stage's service, which kept no history (stage 3, "Upgrades"). Leaves the state as an
        import of that service's export at this point would."""
        self.history_from = self.highest_day
        self.day_summaries.clear()
        self.quiet_days.clear()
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
        return {**e, "via": list(e["via"]),
                "exploited": self.advisories[advisory_id]["exploited_day"] is not None,
                "overdue": self.highest_day > e["fix_by"]}

    def open_rows(self) -> list[dict]:
        """Every open exposure record, in (deployment_id, advisory_id) order. The records are
        the live ones: read them, never change them."""
        return [e for d in self.deployment_order for _, e in sorted(self.open[d].items())]

    def exposure_weight(self, deployment_id: str, advisory_id: str, d: int) -> int:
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
                if d > e["fix_by"]:
                    overdue += 1
                if a["exploited_day"] is not None:
                    exploited += 1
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
            "exposures": [i for d in self.deployment_order for i in self.intervals[d]],
            "scans": self.scans,
            "changes": self.changes,
            "grants": self.grants,
            "freezes": self.freezes,
            "plans": [self.plans[d] for d in sorted(self.plans)],
            "idem": [[c, k, r] for (c, k), r in self.idem.items()],
            "day_summaries": [[d, self.day_summaries[d]] for d in sorted(self.day_summaries)],
            "history_from": self.history_from,
            "highest_day": self.highest_day,
        }

    @classmethod
    def load(cls, doc: dict) -> "State":  # pylint: disable=too-many-locals
        """The state a version-3 `dump` describes. Raises KeyError/TypeError/ValueError on a
        bad one."""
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
        for name in ("vias", "open", "open_by_ecosystem", "intervals", "current", "scans_of",
                     "changes_of"):
            setattr(s, name, {d: ({} if name in ("vias", "open", "open_by_ecosystem", "current")
                                  else []) for d in s.deployments})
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
                "package": a["package"],
                "ranges": [{"introduced": r["introduced"], "fixed": r["fixed"]} for r in a["ranges"]],
                "severity": a["severity"], "likelihood": a["likelihood"],
                "published_day": a["published_day"], "exploited_day": a["exploited_day"]}
            s.bounds[a["advisory_id"]] = range_keys(a["ecosystem"], a["ranges"])
            s.by_package.setdefault((a["ecosystem"], a["package"]), []).append(a["advisory_id"])
        for deployment_id, row in s.deployments.items():
            s.vias[deployment_id] = via(s.needs, row["packages"])
        for i in doc["exposures"]:
            interval = {"deployment_id": i["deployment_id"], "advisory_id": i["advisory_id"],
                        "opened_day": i["opened_day"], "fix_by": i["fix_by"],
                        "closed_day": i["closed_day"],
                        "changes": [[c[0], c[1], list(c[2])] for c in i["changes"]]}
            d, a = interval["deployment_id"], interval["advisory_id"]
            s.intervals[d].append(interval)
            if interval["closed_day"] is None:
                advisory = s.advisories[a]
                _, version, reached = interval["changes"][-1]
                s.current[d][a] = interval
                s.open[d][a] = {"deployment_id": d, "advisory_id": a,
                                "ecosystem": advisory["ecosystem"], "package": advisory["package"],
                                "version": version, "via": reached,
                                "opened_day": interval["opened_day"], "fix_by": interval["fix_by"]}
                counts = s.open_by_ecosystem[d]
                counts[advisory["ecosystem"]] = counts.get(advisory["ecosystem"], 0) + 1
        s.open_count = sum(len(h) for h in s.open.values())
        s.scans = list(doc["scans"])
        for scan in s.scans:
            s.scans_of[scan["deployment_id"]].append(scan)
        s.changes = list(doc["changes"])
        for change in s.changes:
            s.changes_of[change["deployment_id"]].append(change)
        s.grants = list(doc["grants"])
        for f in doc["freezes"]:
            s._apply_freeze(f)
        s.plans = {p["day"]: {"day": p["day"], "slots": p["slots"], "upgrades": p["upgrades"]}
                   for p in doc["plans"]}
        s.idem = {(c, k): r for c, k, r in doc["idem"]}
        s.day_summaries = {d: dict(summary) for d, summary in doc["day_summaries"]}
        s.history_from = doc["history_from"]
        s.highest_day = doc["highest_day"]
        s.seq = 1
        return s
