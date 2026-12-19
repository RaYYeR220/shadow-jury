"""The service's state and the mutations that change it.

Every change goes through `State.apply(mutation)`, a JSON-serialisable dict. The same function
runs when a request is served and when the journal is replayed after a restart, so the two
cannot disagree. `apply` does no checking: handlers check first, then apply.
"""
from __future__ import annotations

import bisect
from typing import Any

from .rules import fix_by, weight
from .versions import inside, key

FORMAT = "exposure-state"
FORMAT_VERSION = 1


class State:  # pylint: disable=too-many-instance-attributes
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
                "packages": {}, "last_scan_day": None}
        self.deployment_order: list[str] = sorted(self.deployments)
        self.releases: dict[str, list[tuple]] = {}        # package -> sorted [(vtuple, text, day)]
        self.release_set: dict[str, set[str]] = {}         # package -> {text}
        self.release_texts: dict[str, list[str]] = {}      # package -> [text] ascending
        self.advisories: dict[str, dict] = {}
        self.by_package: dict[str, list[str]] = {}         # package -> [advisory]
        self.running: dict[str, set[str]] = {}             # package -> {deployment}
        self.open: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.open_count = 0
        self.closed: list[dict] = []
        self.scans: list[dict] = []
        self.changes: list[dict] = []
        self.grants: list[dict] = []
        self.plans: dict[int, dict] = {}
        self.idem: dict[tuple[str, str], dict] = {}
        self.highest_day = 0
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
        package, text = m["package"], m["version"]
        row = (key(text), text, m["day"])
        rows = self.releases.setdefault(package, [])
        at = bisect.bisect(rows, row)
        rows.insert(at, row)
        self.release_texts.setdefault(package, []).insert(at, text)
        self.release_set.setdefault(package, set()).add(text)

    def _apply_advisory(self, m: dict) -> None:
        advisory_id, package, d = m["advisory_id"], m["package"], m["day"]
        self.advisories[advisory_id] = {
            "advisory_id": advisory_id, "package": package,
            "ranges": [{"introduced": r["introduced"], "fixed": r["fixed"]} for r in m["ranges"]],
            "severity": m["severity"], "likelihood": m["likelihood"],
            "published_day": d, "exploited_day": None}
        ranges = self.advisories[advisory_id]["ranges"]
        self.by_package.setdefault(package, []).append(advisory_id)
        for deployment_id in sorted(self.running.get(package, ())):
            running = self.deployments[deployment_id]["packages"][package]
            if inside(running, ranges):
                self._open(deployment_id, advisory_id, package, running, d)

    def _apply_exploited(self, m: dict) -> None:
        self.advisories[m["advisory_id"]]["exploited_day"] = m["day"]

    def _apply_scan(self, m: dict) -> None:
        deployment_id, d = m["deployment_id"], m["day"]
        row = self.deployments[deployment_id]
        for package in row["packages"]:
            self.running[package].discard(deployment_id)
        row["packages"] = {p: v for p, v in sorted(m["packages"])}
        for package in row["packages"]:
            self.running.setdefault(package, set()).add(deployment_id)
        row["last_scan_day"] = d
        self.scans.append({"deployment_id": deployment_id, "day": d,
                           "packages": [list(p) for p in m["packages"]]})
        self._reevaluate(deployment_id, d)

    def _apply_change(self, m: dict) -> None:
        row = self.deployments[m["deployment_id"]]
        if "criticality" in m:
            row["criticality"] = m["criticality"]
        if "windows" in m:
            row["windows"] = list(m["windows"])
        self.changes.append({k: v for k, v in m.items() if k != "t"})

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
                                              "status": m["status"], "response": m["response"]}

    # --- exposures -------------------------------------------------------------------

    def _open(self, deployment_id: str, advisory_id: str, package: str, running: str,
              d: int) -> None:
        severity = self.advisories[advisory_id]["severity"]
        self.open[deployment_id][advisory_id] = {
            "deployment_id": deployment_id, "advisory_id": advisory_id, "package": package,
            "version": running, "opened_day": d, "fix_by": fix_by(d, severity)}
        self.open_count += 1

    def _reevaluate(self, deployment_id: str, d: int) -> None:
        """Open, keep or close the exposures of one deployment after a scan on day `d` (§9)."""
        packages = self.deployments[deployment_id]["packages"]
        holding: dict[str, tuple[str, str]] = {}
        for package, running in packages.items():
            for advisory_id in self.by_package.get(package, ()):
                if inside(running, self.advisories[advisory_id]["ranges"]):
                    holding[advisory_id] = (package, running)
        held = self.open[deployment_id]
        for advisory_id in [a for a in held if a not in holding]:
            exposure = held.pop(advisory_id)
            self.open_count -= 1
            self.closed.append({**exposure, "closed_day": d})
        for advisory_id, (package, running) in holding.items():
            if advisory_id in held:
                held[advisory_id]["version"] = running
            else:
                self._open(deployment_id, advisory_id, package, running, d)

    # --- views -----------------------------------------------------------------------

    def deployment_view(self, deployment_id: str) -> dict:
        row = self.deployments[deployment_id]
        return {"deployment_id": deployment_id, "team_id": row["team_id"],
                "criticality": row["criticality"], "windows": list(row["windows"]),
                "packages": [{"package": p, "version": v} for p, v in row["packages"].items()],
                "last_scan_day": row["last_scan_day"]}

    def advisory_view(self, advisory_id: str) -> dict:
        a = self.advisories[advisory_id]
        return {**a, "ranges": [dict(r) for r in a["ranges"]]}

    def exposure_view(self, deployment_id: str, advisory_id: str) -> dict:
        e = self.open[deployment_id][advisory_id]
        return {**e,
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

    def list_exposures(self, deployment_ids: list[str], after: tuple[str, str] | None,
                       limit: int) -> tuple[list[dict], bool]:
        """A page of open exposures among sorted `deployment_ids` that sort after `after`."""
        start = 0
        if after is not None:
            start = bisect.bisect_left(deployment_ids, after[0])
        rows: list[dict] = []
        for deployment_id in deployment_ids[start:]:
            held = self.open[deployment_id]
            if not held:
                continue
            for advisory_id in sorted(held):
                if after is not None and (deployment_id, advisory_id) <= after:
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
            "deployments": [{**row, "packages": sorted(row["packages"].items())}
                            for row in (self.deployments[d] for d in self.deployment_order)],
            "releases": [[p, text, d] for p, rows in sorted(self.releases.items())
                         for _, text, d in rows],
            "advisories": list(self.advisories.values()),
            "open": self.open_rows(),
            "closed": self.closed,
            "scans": self.scans,
            "changes": self.changes,
            "grants": self.grants,
            "plans": [self.plans[d] for d in sorted(self.plans)],
            "idem": [[c, k, r] for (c, k), r in self.idem.items()],
            "highest_day": self.highest_day,
        }

    @classmethod
    def load(cls, doc: dict) -> "State":
        """The state a `dump` describes. Raises KeyError/TypeError/ValueError on a bad one."""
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
                "packages": {p: v for p, v in row["packages"]},
                "last_scan_day": row["last_scan_day"]}
        s.deployment_order = sorted(s.deployments)
        s.running = {}
        for deployment_id, row in s.deployments.items():
            for package in row["packages"]:
                s.running.setdefault(package, set()).add(deployment_id)
        s.releases, s.release_set, s.release_texts = {}, {}, {}
        for package, text, d in doc["releases"]:
            s._apply_release({"package": package, "version": text, "day": d})
        s.advisories, s.by_package = {}, {}
        for a in doc["advisories"]:
            s.advisories[a["advisory_id"]] = {
                "advisory_id": a["advisory_id"], "package": a["package"],
                "ranges": [{"introduced": r["introduced"], "fixed": r["fixed"]} for r in a["ranges"]],
                "severity": a["severity"], "likelihood": a["likelihood"],
                "published_day": a["published_day"], "exploited_day": a["exploited_day"]}
            s.by_package.setdefault(a["package"], []).append(a["advisory_id"])
        s.open = {d: {} for d in s.deployments}
        for e in doc["open"]:
            s.open[e["deployment_id"]][e["advisory_id"]] = {
                name: e[name] for name in ("deployment_id", "advisory_id", "package", "version",
                                           "opened_day", "fix_by")}
        s.open_count = sum(len(h) for h in s.open.values())
        s.closed = list(doc["closed"])
        s.scans = list(doc["scans"])
        s.changes = list(doc["changes"])
        s.grants = list(doc["grants"])
        s.plans = {p["day"]: {"day": p["day"], "slots": p["slots"], "upgrades": p["upgrades"]}
                   for p in doc["plans"]}
        s.idem = {(c, k): r for c, k, r in doc["idem"]}
        s.highest_day = doc["highest_day"]
        s.seq = 1
        return s
