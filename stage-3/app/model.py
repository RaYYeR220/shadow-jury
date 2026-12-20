"""The service's state and the mutations that change it.

Every change goes through `State.apply(mutation)`, a JSON-serialisable dict. The same function
runs when a request is served and when the journal is replayed after a restart, so the two
cannot disagree. `apply` does no checking: handlers check first, then apply.

A package is the pair `(ecosystem, name)` (stage 2). Versions are compared by
`versions.key(ecosystem, text)`: equal keys are the same version, however written. Records keep
the text a request wrote.

State documents (snapshots, exports) carry a format version. Version 1 is stage 1's, where every
package is in `plain`; `upgrade_state` and `upgrade_mutation` read it.
"""
from __future__ import annotations

import bisect
from typing import Any

from .jsonio import response_text
from .rules import fix_by, weight
from .versions import key

FORMAT = "exposure-state"
FORMAT_VERSION = 2
PLAIN = "plain"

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
        self.releases: dict[Package, list[tuple]] = {}     # package -> sorted [(key, text, day)]
        self.released: dict[Package, dict] = {}            # package -> {key: text}
        self.yanked: dict[Package, dict] = {}              # package -> {key: day}
        self.release_texts: dict[Package, list[str]] = {}  # package -> [text] ascending, not yanked
        self.advisories: dict[str, dict] = {}
        self.bounds: dict[str, list[tuple]] = {}           # advisory -> range keys
        self.by_package: dict[Package, list[str]] = {}     # package -> [advisory]
        self.running: dict[Package, set[str]] = {}         # package -> {deployment}
        self.open: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.open_by_ecosystem: dict[str, dict[str, int]] = {d: {} for d in self.deployments}
        self.open_count = 0
        self.closed: list[dict] = []
        self.scans: list[dict] = []
        self.changes: list[dict] = []
        self.grants: list[dict] = []
        self.freezes: list[dict] = []
        self.frozen_spans: dict[str, list[tuple[int, int]]] = {}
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
        package, text = (m["ecosystem"], m["package"]), m["version"]
        k = key(package[0], text)
        row = (k, text, m["day"])
        rows = self.releases.setdefault(package, [])
        rows.insert(bisect.bisect(rows, row), row)
        self.released.setdefault(package, {})[k] = text
        self.yanked.setdefault(package, {})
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
        self.open[deployment_id][advisory_id] = {
            "deployment_id": deployment_id, "advisory_id": advisory_id, "ecosystem": package[0],
            "package": package[1], "version": running, "opened_day": d,
            "fix_by": fix_by(d, severity)}
        counts = self.open_by_ecosystem[deployment_id]
        counts[package[0]] = counts.get(package[0], 0) + 1
        self.open_count += 1

    def _reevaluate(self, deployment_id: str, d: int) -> None:
        """Open, keep or close the exposures of one deployment after a scan on day `d` (§9)."""
        packages = self.deployments[deployment_id]["packages"]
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
            counts[exposure["ecosystem"]] -= 1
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
                "packages": [{"ecosystem": e, "package": p, "version": v}
                             for (e, p), v in row["packages"].items()],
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
            "releases": [[e, p, text, d] for (e, p), rows in sorted(self.releases.items())
                         for _, text, d in rows],
            "yanks": [[e, p, self.released[(e, p)][k], d]
                      for (e, p), marks in sorted(self.yanked.items())
                      for k, d in sorted(marks.items(), key=lambda kv: (kv[1], kv[0]))],
            "advisories": list(self.advisories.values()),
            "open": self.open_rows(),
            "closed": self.closed,
            "scans": self.scans,
            "changes": self.changes,
            "grants": self.grants,
            "freezes": self.freezes,
            "plans": [self.plans[d] for d in sorted(self.plans)],
            "idem": [[c, k, r] for (c, k), r in self.idem.items()],
            "highest_day": self.highest_day,
        }

    @classmethod
    def load(cls, doc: dict) -> "State":
        """The state a version-2 `dump` describes. Raises KeyError/TypeError/ValueError on a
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
                "last_scan_day": row["last_scan_day"]}
        s.deployment_order = sorted(s.deployments)
        s.running = {}
        for deployment_id, row in s.deployments.items():
            for package in row["packages"]:
                s.running.setdefault(package, set()).add(deployment_id)
        for e, p, text, d in doc["releases"]:
            s._apply_release({"ecosystem": e, "package": p, "version": text, "day": d})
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
        s.open = {d: {} for d in s.deployments}
        s.open_by_ecosystem = {d: {} for d in s.deployments}
        for e in doc["open"]:
            s.open[e["deployment_id"]][e["advisory_id"]] = {
                name: e[name] for name in ("deployment_id", "advisory_id", "ecosystem", "package",
                                           "version", "opened_day", "fix_by")}
            counts = s.open_by_ecosystem[e["deployment_id"]]
            counts[e["ecosystem"]] = counts.get(e["ecosystem"], 0) + 1
        s.open_count = sum(len(h) for h in s.open.values())
        s.closed = list(doc["closed"])
        s.scans = list(doc["scans"])
        s.changes = list(doc["changes"])
        s.grants = list(doc["grants"])
        for f in doc["freezes"]:
            s._apply_freeze(f)
        s.plans = {p["day"]: {"day": p["day"], "slots": p["slots"], "upgrades": p["upgrades"]}
                   for p in doc["plans"]}
        s.idem = {(c, k): r for c, k, r in doc["idem"]}
        s.highest_day = doc["highest_day"]
        s.seq = 1
        return s


# --- reading earlier versions ----------------------------------------------------------

def upgrade_state(version: int, state: dict) -> dict:
    """A state document of format `version` as a version-2 one (a new dict; `state` is not
    changed). Version 1 is stage 1's: every package is in `plain`. ValueError for an unknown
    version; KeyError/TypeError/ValueError for a malformed document."""
    if version == FORMAT_VERSION:
        return state
    if version != 1:
        raise ValueError(f"unknown state format version {version!r}")

    def plain(record: dict) -> dict:
        return {**record, "ecosystem": PLAIN}
    return {
        **state,
        "deployments": [{**row, "packages": [[PLAIN, p, v] for p, v in row["packages"]]}
                        for row in state["deployments"]],
        "releases": [[PLAIN, p, text, d] for p, text, d in state["releases"]],
        "yanks": [],
        "advisories": [plain(a) for a in state["advisories"]],
        "open": [plain(e) for e in state["open"]],
        "closed": [plain(e) for e in state["closed"]],
        "scans": [{**s, "packages": [[PLAIN, p, v] for p, v in s["packages"]]}
                  for s in state["scans"]],
        "freezes": [],
        "plans": [{**p, "upgrades": [[d, PLAIN, pkg, v] for d, pkg, v in p["upgrades"]]}
                  for p in state["plans"]],
        "idem": [[c, k, completed(r)] for c, k, r in state["idem"]],
    }


# Stage 1 kept a completed response as JSON data, and its export wrote that data with sorted
# keys, so the order of the fields it sent is gone from the document. Every stage-1 body named
# these fields in this relative order (stage-1 service.py and model.py: release, advisory,
# deployment, token, plan and error bodies), so sorting by it restores the bytes it sent.
STAGE1_FIELDS = ("release", "advisory", "deployment", "token", "plan", "error",
                 "advisory_id", "deployment_id", "team_id", "role", "package", "version",
                 "ranges", "introduced", "fixed", "severity", "likelihood", "published_day",
                 "exploited_day", "criticality", "windows", "packages", "last_scan_day", "day",
                 "slots", "upgrades", "code", "message")
_RANK = {name: at for at, name in enumerate(STAGE1_FIELDS)}


def stage1_order(value: Any) -> Any:
    """A stage-1 response body with every object's fields in the order stage 1 sent them."""
    if isinstance(value, dict):
        return {k: stage1_order(value[k])
                for k in sorted(value, key=lambda k: _RANK.get(k, len(_RANK)))}
    if isinstance(value, list):
        return [stage1_order(item) for item in value]
    return value


def completed(record: dict) -> dict:
    """A stage-1 completed response (§12) as stage 2 keeps it: the text it was sent as."""
    if "raw" in record:
        return record
    return {"path": record["path"], "body": record["body"], "status": record["status"],
            "raw": response_text(stage1_order(record["response"]))}


def upgrade_mutation(m: dict) -> dict:
    """A journal mutation written by stage 1 as a stage-2 one (unchanged when it already is)."""
    t = m["t"]
    if t in ("release", "advisory") and "ecosystem" not in m:
        return {**m, "ecosystem": PLAIN}
    if t == "scan" and any(len(p) == 2 for p in m["packages"]):
        return {**m, "packages": [[PLAIN, *p] if len(p) == 2 else p for p in m["packages"]]}
    if t == "idem" and "raw" not in m:
        return {**{k: v for k, v in m.items() if k != "response"},
                "raw": response_text(m["response"])}      # a journal kept the order sent
    if t == "plan" and any(len(u) == 3 for u in m["upgrades"]):
        return {**m, "upgrades": [[u[0], PLAIN, *u[1:]] if len(u) == 3 else u
                                  for u in m["upgrades"]]}
    return m
