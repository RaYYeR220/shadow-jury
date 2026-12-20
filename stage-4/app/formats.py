"""Reading state written by earlier versions of the service.

A state document (snapshot, export) carries a format version: 1 from stage 1, 2 from stage 2,
3 from stage 3, 4 now. `upgrade_state` turns any of them into a version-4 document;
`upgrade_mutation` does the same for a journal line. Every later version reads every earlier
one.

- 1 → 2: every package is in `plain`; completed responses become the text stage 1 sent.
- 2 → 3: releases require nothing, so every package a deployment runs is top-level and an
  exposure's `via` is its own package; exposures become intervals; the past before the
  document's highest day is not known (`history_from`).
- 3 → 4: no advisory was amended or withdrawn and nothing was accepted; an exploit flag's day
  is the exploit's; an exposure's fix-by day follows its advisory's severity on the day read,
  so it is no longer kept; day summaries are worked out from the intervals again. Every
  earlier moment is ordered before any later one (`order` 0), no scan was late, and what was
  known can be read, and a scan dated, from the document's highest day on (`known_from`).
"""
from __future__ import annotations

from typing import Any

from .jsonio import response_text

PLAIN = "plain"
FORMAT_VERSION = 4


def upgrade_state(version: int, state: dict) -> dict:
    """A state document of format `version` as a version-4 one (a new dict; `state` is not
    changed). ValueError for an unknown version; KeyError/TypeError/ValueError for a
    malformed document."""
    if version == FORMAT_VERSION:
        return state
    if version == 1:
        return _from_3(_from_2(_from_1(state)))
    if version == 2:
        return _from_3(_from_2(state))
    if version == 3:
        return _from_3(state)
    raise ValueError(f"unknown state format version {version!r}")


def _from_1(state: dict) -> dict:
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


def _from_2(state: dict) -> dict:
    order = [row["deployment_id"] for row in state["deployments"]]
    grouped: dict[str, list] = {d: [] for d in order}
    for e in state["closed"]:
        grouped[e["deployment_id"]].append(_interval(e, e["closed_day"]))
    for e in state["open"]:
        grouped[e["deployment_id"]].append(_interval(e, None))
    rest = {k: v for k, v in state.items() if k not in ("open", "closed")}
    return {
        **rest,
        "deployments": [{**row, "initial": {"criticality": row["criticality"],
                                            "windows": row["windows"]}}
                        for row in state["deployments"]],
        "releases": [[e, p, text, d, []] for e, p, text, d in state["releases"]],
        "exposures": [i for d in order for i in sorted(
            grouped[d], key=lambda i: (i["opened_day"], i["advisory_id"]))],
        "day_summaries": [],
        "history_from": state["highest_day"],
    }


def _from_3(state: dict) -> dict:
    rest = {k: v for k, v in state.items() if k != "day_summaries"}
    advisories = state["advisories"]
    return {
        **rest,
        "advisories": [{**a, "amended_day": None, "withdrawn_day": None} for a in advisories],
        "revisions": [[a["advisory_id"], a["published_day"], 0, a["ranges"], a["severity"]]
                      for a in advisories],
        "withdrawals": [],
        "flags": [[a["advisory_id"], a["exploited_day"]] for a in advisories
                  if a["exploited_day"] is not None],
        "exposures": [{k: v for k, v in i.items() if k != "fix_by"}
                      for i in state["exposures"]],
        "superseded": [],
        "scans": [{**s, "order": 0, "received": s["day"]} for s in state["scans"]],
        "acceptances": [],
        "known_from": state["highest_day"],
        "order": 0,
    }


def _interval(exposure: dict, closed_day: int | None) -> dict:
    return {"deployment_id": exposure["deployment_id"], "advisory_id": exposure["advisory_id"],
            "opened_day": exposure["opened_day"], "fix_by": exposure["fix_by"],
            "closed_day": closed_day,
            "changes": [[exposure["opened_day"], exposure["version"], [exposure["package"]]]]}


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
    """A stage-1 completed response (§12) as it is kept now: the text it was sent as."""
    if "raw" in record:
        return record
    return {"path": record["path"], "body": record["body"], "status": record["status"],
            "raw": response_text(stage1_order(record["response"]))}


def upgrade_mutation(m: dict) -> dict:
    """A journal mutation written by an earlier stage as a current one (unchanged when it
    already is). Stage-2 lines need nothing: a release without `requires` requires nothing."""
    t = m["t"]
    if t in ("release", "advisory") and "ecosystem" not in m:
        m = {**m, "ecosystem": PLAIN}
    if t == "scan" and any(len(p) == 2 for p in m["packages"]):
        return {**m, "packages": [[PLAIN, *p] if len(p) == 2 else p for p in m["packages"]]}
    if t == "idem" and "raw" not in m:
        return {**{k: v for k, v in m.items() if k != "response"},
                "raw": response_text(m["response"])}      # a journal kept the order sent
    if t == "plan" and any(len(u) == 3 for u in m["upgrades"]):
        return {**m, "upgrades": [[u[0], PLAIN, *u[1:]] if len(u) == 3 else u
                                  for u in m["upgrades"]]}
    return m
