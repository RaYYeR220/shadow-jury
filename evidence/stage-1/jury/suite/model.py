"""Independent model of the spec, used to check rules 3 and 4 of §1 and §11 weights."""
from __future__ import annotations


def vkey(v: str):
    return tuple(int(x) for x in v.split("."))


def inside(v: str, rng: dict) -> bool:
    k = vkey(v)
    lo, hi = rng.get("introduced"), rng.get("fixed")
    return (lo is None or k >= vkey(lo)) and (hi is None or k < vkey(hi))


def in_any(v: str, ranges) -> bool:
    return any(inside(v, r) for r in ranges)


def fix_by(opened: int, sev: int) -> int:
    if sev >= 90:
        return opened + 7
    if sev >= 70:
        return opened + 30
    if sev >= 40:
        return opened + 90
    return opened + 180


class Model:
    def __init__(self, deployments):
        self.deps = {d["deployment_id"]: {"crit": d["criticality"], "windows": set(d["windows"]),
                                          "team": d["team_id"], "runs": {}} for d in deployments}
        self.releases: dict[str, set] = {}
        self.adv: dict[str, dict] = {}

    def release(self, p, v):
        self.releases.setdefault(p, set()).add(v)

    def advisory(self, aid, p, ranges, sev):
        self.adv[aid] = {"package": p, "ranges": ranges, "severity": sev, "exploited": None}

    def scan(self, dep, pkgs):
        self.deps[dep]["runs"] = dict(pkgs)

    def open_exposures(self):
        out = []
        for did, d in self.deps.items():
            for aid, a in self.adv.items():
                v = d["runs"].get(a["package"])
                if v is not None and in_any(v, a["ranges"]):
                    out.append((did, aid))
        return out

    def check_plan(self, day: int, slots: int, upgrades: list) -> list[str]:
        """Return the list of rule violations (empty when the plan obeys rules 3 and 4)."""
        bad = []
        if len(upgrades) > slots:
            bad.append(f"rule 3: {len(upgrades)} upgrades > slots {slots}")
        seen = set()
        for u in upgrades:
            if set(u) != {"deployment_id", "package", "version"}:
                bad.append(f"upgrade keys {sorted(u)}")
                continue
            did, p, v = u["deployment_id"], u["package"], u["version"]
            d = self.deps.get(did)
            if d is None:
                bad.append(f"unknown deployment {did}")
                continue
            if (day % 7) not in d["windows"]:
                bad.append(f"rule 3: {did} not in window on day {day}")
            if p not in d["runs"]:
                bad.append(f"rule 3: {did} does not run {p}")
            elif v not in self.releases.get(p, ()):
                bad.append(f"rule 3: {p} {v} not released")
            elif vkey(v) <= vkey(d["runs"][p]):
                bad.append(f"rule 3: {p} {v} not newer than {d['runs'][p]} on {did}")
            if (did, p) in seen:
                bad.append(f"rule 3: two upgrades for {did}/{p}")
            seen.add((did, p))
        if len(upgrades) < slots:
            for did, aid in self.open_exposures():
                d, a = self.deps[did], self.adv[aid]
                p = a["package"]
                if (day % 7) not in d["windows"] or (did, p) in seen:
                    continue
                cur = vkey(d["runs"][p])
                for v in self.releases.get(p, ()):
                    if vkey(v) > cur and not in_any(v, a["ranges"]):
                        bad.append(f"rule 4: plan has {len(upgrades)} < {slots} upgrades but {did}/{p}->{v} "
                                   f"would close {aid}")
                        break
        return bad

    def closable_pairs(self, day):
        pairs = set()
        for did, aid in self.open_exposures():
            d, a = self.deps[did], self.adv[aid]
            p = a["package"]
            if (day % 7) not in d["windows"]:
                continue
            cur = vkey(d["runs"][p])
            if any(vkey(v) > cur and not in_any(v, a["ranges"]) for v in self.releases.get(p, ())):
                pairs.add((did, p))
        return pairs
