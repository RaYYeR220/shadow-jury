"""Independent model of the stage-2 spec: ecosystem version orders, slots, yanks, freezes.

Package keys: a `plain` package is keyed by its name (as at stage 1); any other by "<ecosystem>/<name>".
The stage-1 API of this module (Model, fix_by, in_any, inside, vkey) is kept so stage-1 tests run on it.
"""
from __future__ import annotations

import functools
import itertools
import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM = r"(?:0|[1-9][0-9]{0,8})"

PLAIN_RE = re.compile(rf"({NUM})\.({NUM})\.({NUM})")
WREN_ID = r"[0-9A-Za-z-]+"
WREN_RE = re.compile(rf"({NUM})\.({NUM})\.({NUM})(?:-({WREN_ID}(?:\.{WREN_ID})*))?(?:\+({WREN_ID}(?:\.{WREN_ID})*))?")
HERON_RE = re.compile(rf"(?:({NUM})!)?({NUM}(?:\.{NUM}){{0,4}})(?:(a|b|rc)({NUM})|\.(post|dev)({NUM}))?")
CRANE_RE = re.compile(r"(?:(" + NUM + r"):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")


def key_of(eco: str, name: str) -> str:
    return name if eco == "plain" else f"{eco}/{name}"


def split_key(key: str):
    return ("plain", key) if "/" not in key else tuple(key.split("/", 1))


def eco_of(key: str) -> str:
    return split_key(key)[0]


class Bad(ValueError):
    pass


def _digits_ok(s: str) -> bool:
    return all(len(run) <= 9 for run in re.findall(r"[0-9]+", s))


def _crane_part_key(s: str):
    out, i = [], 0
    while i < len(s):
        j = i
        while j < len(s) and not s[j].isdigit():
            j += 1
        nd = s[i:j]
        k = j
        while k < len(s) and s[k].isdigit():
            k += 1
        d = s[j:k]
        out.append((nd, int(d) if d else 0))
        i = k
    return out


def _crane_char(c: str) -> int:
    if c == "~":
        return -1
    if c.isalpha():
        return ord(c)  # letters compare as strings; all letters below '.' and '+'
    if c == ".":
        return 1000
    if c == "+":
        return 1001
    raise Bad(c)


def _crane_nd_cmp(a: str, b: str) -> int:
    for i in range(max(len(a), len(b))):
        ca = _crane_char(a[i]) if i < len(a) else 0  # end of run: after ~, before letters
        cb = _crane_char(b[i]) if i < len(b) else 0
        if ca != cb:
            return -1 if ca < cb else 1
    return 0


def _crane_part_cmp(a: str, b: str) -> int:
    ka, kb = _crane_part_key(a), _crane_part_key(b)
    for i in range(max(len(ka), len(kb))):
        na, da = ka[i] if i < len(ka) else ("", 0)
        nb, db = kb[i] if i < len(kb) else ("", 0)
        c = _crane_nd_cmp(na, nb)
        if c:
            return c
        if da != db:
            return -1 if da < db else 1
    return 0


@functools.lru_cache(maxsize=None)
def parse(eco: str, v: str):
    if not isinstance(v, str) or len(v) > 64:
        raise Bad(v)
    if eco == "plain":
        m = PLAIN_RE.fullmatch(v)
        if not m:
            raise Bad(v)
        return tuple(int(x) for x in m.groups())
    if eco == "wren":
        m = WREN_RE.fullmatch(v)
        if not m:
            raise Bad(v)
        pre = m.group(4)
        ids = []
        if pre is not None:
            for ident in pre.split("."):
                if ident.isdigit():
                    if not re.fullmatch(NUM, ident):
                        raise Bad(v)
                    ids.append((1, int(ident), ""))
                else:
                    ids.append((0, 0, ident))
        return (int(m.group(1)), int(m.group(2)), int(m.group(3))), ids, pre is None
    if eco == "heron":
        m = HERON_RE.fullmatch(v)
        if not m:
            raise Bad(v)
        epoch = int(m.group(1) or 0)
        rel = [int(x) for x in m.group(2).split(".")]
        while len(rel) < 5:
            rel.append(0)
        if m.group(3):
            rank = {"a": 1, "b": 2, "rc": 3}[m.group(3)]
            n = int(m.group(4))
        elif m.group(5):
            rank = {"dev": 0, "post": 5}[m.group(5)]
            n = int(m.group(6))
        else:
            rank, n = 4, 0
        return (epoch, tuple(rel), rank, n)
    if eco == "crane":
        m = CRANE_RE.fullmatch(v)
        if not m or not _digits_ok(m.group(2)) or (m.group(3) and not _digits_ok(m.group(3))):
            raise Bad(v)
        return (int(m.group(1) or 0), m.group(2), m.group(3) or "0")
    raise Bad(eco)


def valid(eco: str, v) -> bool:
    try:
        parse(eco, v)
        return True
    except Bad:
        return False


def _crane_key(part: str) -> tuple:
    runs = [(tuple(_crane_char(c) for c in nd) + (0,), int(d) if d else 0)
            for nd, d in re.findall(r"([^0-9]*)([0-9]*)", part) if nd or d]
    return (*runs, ((0,), 0))


@functools.lru_cache(maxsize=None)
def skey(eco: str, v: str) -> tuple:
    """A sort key: skey(a) < skey(b) exactly when a is older than b in eco's order."""
    p = parse(eco, v)
    if eco in ("plain", "heron"):
        return p
    if eco == "wren":
        core, ids, nopre = p
        return (core, 1 if nopre else 0, tuple(ids))
    return (p[0], _crane_key(p[1]), _crane_key(p[2]))


def cmp_slow(eco: str, a: str, b: str) -> int:
    """The rules as written, step by step (kept to cross-check skey)."""
    pa, pb = parse(eco, a), parse(eco, b)
    if eco in ("plain", "heron"):
        return (pa > pb) - (pa < pb)
    if eco == "wren":
        if pa[0] != pb[0]:
            return -1 if pa[0] < pb[0] else 1
        if pa[2] != pb[2]:
            return 1 if pa[2] else -1
        ia, ib = pa[1], pb[1]
        for x, y in zip(ia, ib):
            if x != y:
                if x[0] != y[0]:
                    return 1 if x[0] > y[0] else -1
                if x[0] == 1:
                    return -1 if x[1] < y[1] else 1
                return -1 if x[2] < y[2] else 1
        return (len(ia) > len(ib)) - (len(ia) < len(ib))
    if pa[0] != pb[0]:
        return -1 if pa[0] < pb[0] else 1
    c = _crane_part_cmp(pa[1], pb[1])
    if c:
        return c
    return _crane_part_cmp(pa[2], pb[2])


def cmp(eco: str, a: str, b: str) -> int:
    ka, kb = skey(eco, a), skey(eco, b)
    return (ka > kb) - (ka < kb)


def older(eco, a, b):
    return cmp(eco, a, b) < 0


def same(eco, a, b):
    return cmp(eco, a, b) == 0


def inside_eco(eco: str, v: str, rng: dict) -> bool:
    lo, hi = rng.get("introduced"), rng.get("fixed")
    return (lo is None or cmp(eco, v, lo) >= 0) and (hi is None or cmp(eco, v, hi) < 0)


def in_any_eco(eco, v, ranges) -> bool:
    return any(inside_eco(eco, v, r) for r in ranges)


# --- stage-1 API (plain) ---------------------------------------------------------------------

def vkey(v: str):
    return tuple(int(x) for x in v.split("."))


def inside(v: str, rng: dict) -> bool:
    return inside_eco("plain", v, rng)


def in_any(v: str, ranges) -> bool:
    return in_any_eco("plain", v, ranges)


def fix_by(opened: int, sev: int) -> int:
    if sev >= 90:
        return opened + 7
    if sev >= 70:
        return opened + 30
    if sev >= 40:
        return opened + 90
    return opened + 180


class Model:
    """Stage 3: releases carry requires; rule 3 checks requirements; rule 4 looks for sets of one deployment."""
    SEARCH_LIMIT = 200000

    def __init__(self, deployments):
        self.deps = {d["deployment_id"]: {"crit": d["criticality"], "windows": set(d["windows"]),
                                          "team": d["team_id"], "runs": {}, "freezes": []} for d in deployments}
        self.releases: dict[str, set] = {}
        self.req: dict[str, list] = {}          # key -> [(version text, [(required key, range)])]
        self.yanked: dict[str, set] = {}
        self.adv: dict[str, dict] = {}
        self.any_requires = False

    # inputs ------------------------------------------------------------------------------
    def release(self, p, v, eco="plain", requires=None):
        k = key_of(eco, p)
        self.releases.setdefault(k, set()).add(v)
        self.req.setdefault(k, []).append((v, [(key_of(eco, r["package"]), r["range"]) for r in (requires or [])]))
        if requires:
            self.any_requires = True

    def yank(self, p, v, eco="plain"):
        self.yanked.setdefault(key_of(eco, p), set()).add(v)

    def advisory(self, aid, p, ranges, sev, eco="plain"):
        self.adv[aid] = {"package": key_of(eco, p), "ranges": ranges, "severity": sev, "exploited": None}

    def scan(self, dep, pkgs):
        """pkgs: [(name, version)] (plain) or [(eco, name, version)] or [{"ecosystem"?, "package", "version"}]."""
        runs = {}
        for item in pkgs:
            if isinstance(item, dict):
                runs[key_of(item.get("ecosystem", "plain"), item["package"])] = item["version"]
            elif len(item) == 3:
                runs[key_of(item[0], item[1])] = item[2]
            else:
                runs[item[0]] = item[1]
        self.deps[dep]["runs"] = runs

    def freeze(self, dep, frm, until):
        self.deps[dep]["freezes"].append((frm, until))

    # requirements ------------------------------------------------------------------------
    def requires_of(self, key, v):
        if not self.any_requires:
            return []
        eco = eco_of(key)
        for text, reqs in self.req.get(key, ()):
            if same(eco, text, v):
                return reqs
        return []

    def via(self, dep, key, runs=None):
        runs = self.deps[dep]["runs"] if runs is None else runs
        edges = {p: {q for q, _ in self.requires_of(p, v) if q in runs and q != p} for p, v in runs.items()}
        required = set().union(*edges.values()) if edges else set()
        tops = [p for p in runs if p not in required]
        out = set()
        for t in tops:
            seen, todo = {t}, [t]
            while todo:
                x = todo.pop()
                for y in edges[x]:
                    if y not in seen:
                        seen.add(y)
                        todo.append(y)
            if key in seen:
                out.add(split_key(t)[1])
        return sorted(out)

    def broken(self, dep, moves: dict):
        """Requirements on or of a moved package that do not hold once `moves` {key: version} are carried out."""
        runs = dict(self.deps[dep]["runs"])
        runs.update(moves)
        out = []
        for p, v in runs.items():
            for q, rng in self.requires_of(p, v):
                if p in moves or q in moves:
                    there = runs.get(q)
                    if there is None or not inside_eco(eco_of(q), there, rng):
                        out.append(f"{p} {v} requires {q} in {rng}, runs {there}")
        return out

    # queries -----------------------------------------------------------------------------
    def frozen(self, dep, day):
        return any(a <= day <= b for a, b in self.deps[dep]["freezes"])

    def open_exposures(self):
        out = []
        for did, d in self.deps.items():
            for aid, a in self.adv.items():
                v = d["runs"].get(a["package"])
                if v is not None and in_any_eco(eco_of(a["package"]), v, a["ranges"]):
                    out.append((did, aid))
        return out

    def allowed_targets(self, key, current):
        """Released, not yanked, newer than current (as texts of the releases)."""
        eco = eco_of(key)
        ys = self.yanked.get(key, set())
        out = []
        for v in self.releases.get(key, ()):
            if any(same(eco, v, y) for y in ys):
                continue
            if older(eco, current, v):
                out.append(v)
        return out

    @staticmethod
    def count_slots(upgrades) -> int:
        """Plans: upgrades of one non-plain package to the same version share a slot; plain take one each."""
        reps, n = [], 0
        for u in upgrades:
            eco = u.get("ecosystem", "plain")
            if eco == "plain" or not valid(eco, u["version"]):
                n += 1
                continue
            k = key_of(eco, u["package"])
            if not any(rk == k and same(eco, rv, u["version"]) for rk, rv in reps):
                reps.append((k, u["version"]))
                n += 1
        return n

    def _component(self, dep, key, done):
        """Packages of dep linked to key by requirements of current or candidate versions (undirected)."""
        if not self.any_requires:
            return [key]
        runs = self.deps[dep]["runs"]
        adj = {p: set() for p in runs}
        for p, v in runs.items():
            for cand in [v, *self.allowed_targets(p, v)]:
                for q, _ in self.requires_of(p, cand):
                    if q in runs and q != p:
                        adj[p].add(q)
                        adj[q].add(p)
        seen, todo = {key}, [key]
        while todo:
            x = todo.pop()
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    todo.append(y)
        return sorted(seen)

    def closing_set(self, day, slots, upgrades, dep, aid):
        """A set of upgrades of dep that rule 3 lets join `upgrades` together and that closes aid, or None."""
        d, a = self.deps[dep], self.adv[aid]
        k = a["package"]
        mine = {key_of(u["ecosystem"], u["package"]): u["version"] for u in upgrades if u["deployment_id"] == dep}
        if k in mine:
            return None
        closers = [v for v in self.allowed_targets(k, d["runs"][k]) if not in_any_eco(eco_of(k), v, a["ranges"])]
        if not closers:
            return None
        others = [p for p in self._component(dep, k, mine) if p != k and p not in mine]
        choices = [[None, *self.allowed_targets(p, d["runs"][p])] for p in others]
        total = len(closers)
        for c in choices:
            total *= len(c)
        if total > self.SEARCH_LIMIT:
            raise RuntimeError(f"rule-4 search too large for {dep}/{aid}: {total}")
        for v in closers:
            for combo in itertools.product(*choices):
                moves = {**mine, k: v, **{p: t for p, t in zip(others, combo) if t is not None}}
                if self.broken(dep, moves):
                    continue
                extra = [{"deployment_id": dep, "ecosystem": eco_of(p), "package": split_key(p)[1], "version": t}
                         for p, t in moves.items() if p not in mine]
                if self.count_slots(list(upgrades) + extra) <= slots:
                    return extra
        return None

    def check_plan(self, day: int, slots: int, upgrades: list) -> list[str]:
        bad, seen = [], set()
        moves: dict[str, dict] = {}
        for u in upgrades:
            if set(u) != {"deployment_id", "ecosystem", "package", "version"}:
                bad.append(f"upgrade keys {sorted(u)} (an upgrade carries its ecosystem)")
                continue
            eco = u["ecosystem"]
            if eco not in ECOSYSTEMS:
                bad.append(f"upgrade ecosystem {eco!r}")
                continue
            did, k, v = u["deployment_id"], key_of(eco, u["package"]), u["version"]
            d = self.deps.get(did)
            if d is None:
                bad.append(f"unknown deployment {did}")
                continue
            if (day % 7) not in d["windows"]:
                bad.append(f"rule 3: {did} not in window on day {day}")
            if self.frozen(did, day):
                bad.append(f"rule 3: {did} is frozen on day {day}")
            if k not in d["runs"]:
                bad.append(f"rule 3: {did} does not run {k}")
            elif not valid(eco, v) or not any(same(eco, v, t) for t in self.allowed_targets(k, d["runs"][k])):
                bad.append(f"rule 3: {k} {v} is not a released, unyanked version newer than {d['runs'][k]}")
            if (did, k) in seen:
                bad.append(f"rule 3: two upgrades for {did}/{k}")
            seen.add((did, k))
            moves.setdefault(did, {})[k] = v
        for did, mv in moves.items():
            if did in self.deps and all(k in self.deps[did]["runs"] for k in mv):
                for problem in self.broken(did, mv):
                    bad.append(f"rule 3: on {did} after the plan, {problem}")
        ok_ups = [u for u in upgrades if isinstance(u, dict) and {"deployment_id", "ecosystem", "package",
                                                                     "version"} <= set(u)]
        used = self.count_slots(ok_ups)
        if used > slots:
            bad.append(f"rule 3: upgrades take {used} slots > {slots}")
        if used < slots and not bad:
            for did, aid in self.open_exposures():
                d = self.deps[did]
                if (day % 7) not in d["windows"] or self.frozen(did, day):
                    continue
                found = self.closing_set(day, slots, ok_ups, did, aid)
                if found:
                    bad.append(f"rule 4: plan takes {used} < {slots} slots but {found} would close {did}/{aid}")
                    break
        return bad

    def closable_pairs(self, day):
        pairs = set()
        for did, aid in self.open_exposures():
            d, a = self.deps[did], self.adv[aid]
            k = a["package"]
            if (day % 7) not in d["windows"] or self.frozen(did, day):
                continue
            if any(not in_any_eco(eco_of(k), v, a["ranges"]) for v in self.allowed_targets(k, d["runs"][k])):
                pairs.add((did, k))
        return pairs
