"""Stage 2: ecosystems, versions, slots, yanks, freezes, stage-1 import, the dashboard page (HTTP level)."""
from __future__ import annotations

import os
import random
import re

import httpx
import pytest

import model as M
from conftest import FEED, OPS, SCAN, T1, T2, Api, err, new_key, std_doc

OPEN = [{"introduced": None, "fixed": None}]
ECOS = ("plain", "wren", "heron", "crane")
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]

CHAINS = {
    "plain": ["0.9.9", "1.0.0", "1.0.1", "1.2.0", "1.10.0", "2.0.0", "10.0.0"],
    "wren": ["0.9.9", "1.0.0-Z", "1.0.0-alpha", "1.0.0-alpha.beta", "1.0.0-alpha.1", "1.0.0-alpha-2",
             "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0-0", "1.0.0-9", "1.0.0-10", "1.0.0", "1.9.0",
             "1.10.0", "10.0.0-x"],
    "heron": ["0.9", "1.0.dev0", "1.0.dev5", "1.0a1", "1.0a2", "1.0b1", "1.0rc1", "1.0rc10", "1.0", "1.0.post0",
              "1.0.post2", "1.0.1.dev0", "1.0.1", "1.0.1.1", "1.2", "1.10", "1!0.1"],
    "crane": ["0.9", "1.0~~", "1.0~", "1.0~rc1", "1.0~rc2", "1.0-0~", "1.0", "1.0-1", "1.0-1.1", "1.0-2", "1.0-10",
              "1.0A", "1.0a", "1.0a-1", "1.0.0", "1.0+dfsg", "1.0+dfsg.1", "1.9", "1.10", "2", "1:0.1"],
}
# (released text, other text of the same version)
SAME = {
    "wren": [("1.0.0", "1.0.0+build.1"), ("1.0.0-rc.1", "1.0.0-rc.1+x.y")],
    "heron": [("1.0", "1.0.0"), ("1.0", "1.0.0.0.0"), ("1.0", "0!1.0"), ("1.0rc1", "1.0.0rc1")],
    "crane": [("1.10", "1.010"), ("1.0", "1.0-0"), ("1.0", "0:1.0"), ("1.0.", "1.0.0"), ("1.10", "1.000000010")],
}
VALID = {
    "wren": ["1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7", "1.0.0-alpha-1", "1.0.0-0a", "1.0.0+001",
             "1.0.0--", "0.0.0-x.0", "999999999.0.0"],
    "heron": ["2.0", "1.4.2", "1!0.3", "2.0rc1", "2.0.post3", "3.1.dev0", "1.2.3.4.5", "0", "2.0a0", "2.0b12",
              "999999999!1"],
    "crane": ["1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "1", "0001.2", "1.2-a", "1.2~~", "1.2-0~", "1:1.0",
              "1.2-+", "123456789"],
    "plain": ["1.0.0", "0.0.0", "999999999.0.1"],
}
INVALID = {
    "wren": ["1.4", "01.4.0", "1.4.0-", "1.4.0-rc..2", "1.4.0-01", "1.4.0+", "1.4.0-rc_1", "v1.4.0",
             "1.4.0-1234567890", "1234567890.0.0", " 1.4.0", "1.4.0\n", "1.4.0-rc.1+", "1.4.0+a..b", "1.4.0-\u00e9"],
    "heron": ["1.2.3.4.5.6", "2.0rc", "2.0.rc1", "2.0-post3", "2.0post3", "2.0.post", "1!", "!1.0", "01.0",
              "2.0rc1.post1", "2.0RC1", "2.0c1", "1.0.", ".1", "1.0a01", "1234567890", "01!1.0", "1.0 "],
    "crane": ["a1.2", "1.2-", "1.2-3-4", "-1", ":1.0", "01:1.0", "1.2_3", "1.2 3", "1234567890", "1.0-1234567890",
              "1:", "1.0:2", "1.2-3:4", ".1", "~1", "1.0\n"],
    "plain": ["1.0.0-rc.1", "1.0", "1.0.0+b", "01.0.0", "2.0rc1", "1:1.0.0"],
}
# a version text of each ecosystem that is not a version of another
ONLY = {"plain": None, "wren": "1.0.0-rc.1", "heron": "2.0rc1", "crane": "1.0~rc1"}


def doc_with(n, prefix="e", team="t1"):
    d = std_doc()
    d["deployments"] = d["deployments"] + [
        {"deployment_id": f"{prefix}{i:02d}", "team_id": team, "criticality": 1 + i % 5, "windows": ALL_DAYS}
        for i in range(n)]
    return d


def exposure_pairs(api, **params):
    return {(e["deployment_id"], e["advisory_id"]) for e in all_exp(api, **params)}


def all_exp(api, token=OPS, limit=500, **params):
    out, after = [], None
    for _ in range(10000):
        p = {"limit": limit, **params}
        if after:
            p["after"] = after
        r = api.exposures(token=token, **p)
        assert r.status == 200, r
        items = r.json["exposures"]
        assert isinstance(r.json["has_more"], bool), r
        out.extend(items)
        if not r.json["has_more"]:
            return out
        assert items, "has_more true with an empty page"
        after = f"{items[-1]['deployment_id']}/{items[-1]['advisory_id']}"
    raise AssertionError("pagination did not end")


# --- Ecosystems: records ------------------------------------------------------------------

@pytest.mark.parametrize("eco,ver", [("plain", "1.0.0"), ("wren", "1.4.0-rc.2+exp.7"), ("heron", "1!0.3"),
                                     ("crane", "2:0.9~rc1-1")])
def test_eco_release_carries_its_ecosystem(fleet, eco, ver):
    r = fleet.release("libz", ver, eco=eco)
    assert r.status == 201 and r.json == {"release": {"ecosystem": eco, "package": "libz", "version": ver, "day": 0, "requires": []}}, r


def test_eco_release_without_ecosystem_is_plain(fleet):
    r = fleet.release("libz", "1.0.0")
    assert r.status == 201 and r.json["release"]["ecosystem"] == "plain", r
    err(fleet.release("libz", "1.0.0", eco="plain", day=1), 409, "already_released")


@pytest.mark.parametrize("bad", ["", "Plain", "HERON", "npm", " wren", 5, ["plain"], {"e": 1}, True])
def test_eco_other_ecosystem_value_is_422_on_release(fleet, bad):
    err(fleet.post("/releases", {"ecosystem": bad, "package": "libz", "version": "1.0.0", "day": 0}, token=FEED),
        422, "validation_failed")


@pytest.mark.parametrize("bad", ["", "Wren", "deb", 3])
def test_eco_other_ecosystem_value_is_422_on_advisory_scan_yank(fleet, bad):
    assert fleet.release("libz", "1.0.0").status == 201
    err(fleet.post("/advisories", {"advisory_id": "A1", "ecosystem": bad, "package": "libz", "ranges": OPEN,
                                   "severity": 50, "likelihood": 10, "day": 0}, token=FEED), 422, "validation_failed")
    err(fleet.post("/deployments/d1/scans", {"day": 0, "packages": [{"ecosystem": bad, "package": "libz",
                                                                     "version": "1.0.0"}]}, token=SCAN),
        422, "validation_failed")
    err(fleet.post("/yanks", {"ecosystem": bad, "package": "libz", "version": "1.0.0", "day": 0}, token=FEED),
        422, "validation_failed")
    # nothing was recorded
    assert fleet.all_exposures() == []
    assert fleet.deployment("d1").json["deployment"]["packages"] == []


def test_eco_same_name_in_two_ecosystems_are_two_packages(fleet):
    assert fleet.release("libz", "1.0.0", eco="wren").status == 201
    assert fleet.release("libz", "1.0.0", eco="crane").status == 201
    assert fleet.release("libz", "1.0.0").status == 201
    err(fleet.release("libz", "1.0.0", eco="wren", day=1), 409, "already_released")
    # 2.0 released only in heron: not a release of crane libz
    assert fleet.release("libz", "2.0", eco="heron", day=1).status == 201
    err(fleet.scan("d1", [("crane", "libz", "2.0")], day=1), 409, "unknown_release")
    assert fleet.scan("d1", [("heron", "libz", "2.0"), ("crane", "libz", "1.0.0")], day=1).status == 200


def test_eco_advisory_record_carries_ecosystem(fleet):
    r = fleet.advisory("A1", "libz", [{"introduced": "1!0.3", "fixed": "1!2.0rc1"}], severity=75, likelihood=20,
                       eco="heron", day=0)
    assert r.status == 201, r
    a = r.json["advisory"]
    assert a["ecosystem"] == "heron" and a["package"] == "libz", r
    assert a["ranges"] == [{"introduced": "1!0.3", "fixed": "1!2.0rc1"}], r
    g = fleet.get("/advisories/A1", token=OPS)
    if g.status == 200:
        assert g.json["advisory"]["ecosystem"] == "heron", g


def test_eco_advisory_only_touches_its_ecosystem(fleet):
    for eco in ("plain", "heron"):
        assert fleet.release("libz", "1.0.0", eco=eco).status == 201
    assert fleet.scan("d1", [("plain", "libz", "1.0.0"), ("heron", "libz", "1.0.0")], day=0).status == 200
    assert fleet.advisory("A1", "libz", OPEN, severity=75, eco="heron", day=1).status == 201
    ex = fleet.all_exposures()
    assert ex == [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "heron", "package": "libz",
                   "version": "1.0.0", "opened_day": 1, "fix_by": 31, "exploited": False, "overdue": False, "via": ["libz"]}], ex


def test_eco_deployment_packages_carry_ecosystem_and_order(fleet):
    rel = [("wren", "aa", "1.0.0"), ("plain", "zz", "1.0.0"), ("crane", "zz", "1"), ("heron", "bb", "1.0"),
           ("crane", "aa", "1"), ("plain", "aa", "1.0.0"), ("heron", "a-b", "1.0")]
    for eco, p, v in rel:
        assert fleet.release(p, v, eco=eco).status == 201
    pk = [{"package": p, "version": v} if eco == "plain" and p == "zz" else {"ecosystem": eco, "package": p, "version": v}
          for eco, p, v in rel]
    assert fleet.scan("d1", pk, day=0).status == 200
    got = fleet.deployment("d1").json["deployment"]["packages"]
    want = sorted(({"ecosystem": e, "package": p, "version": v} for e, p, v in rel),
                  key=lambda x: (x["ecosystem"].encode(), x["package"].encode()))
    assert got == want, got


def test_eco_scan_entry_without_ecosystem_is_plain(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.deployment("d1").json["deployment"]["packages"] == [
        {"ecosystem": "plain", "package": "libz", "version": "1.0.0"}]


def test_eco_exposures_filter_by_ecosystem(fleet):
    for i, eco in enumerate(ECOS):
        v = CHAINS[eco][1]
        assert fleet.release("libz", v, eco=eco).status == 201
        assert fleet.advisory(f"A{i}", "libz", OPEN, eco=eco).status == 201
    pk = [(eco, "libz", CHAINS[eco][1]) for eco in ECOS]
    for d in ("d1", "d2", "d3"):
        assert fleet.scan(d, pk, day=0).status == 200
    every = all_exp(fleet)
    assert len(every) == 12
    for eco in ECOS:
        sub = all_exp(fleet, ecosystem=eco, limit=2)
        assert sub == [e for e in every if e["ecosystem"] == eco], (eco, sub)
        assert len(sub) == 3
    sub = all_exp(fleet, ecosystem="heron", deployment_id="d2")
    assert [(e["deployment_id"], e["ecosystem"]) for e in sub] == [("d2", "heron")], sub


@pytest.mark.parametrize("bad", ["", "Heron", "npm", "plain,wren", "1"])
def test_eco_exposures_other_ecosystem_value_is_422(fleet, bad):
    err(fleet.exposures(ecosystem=bad), 422, "validation_failed")


# --- Versions: grammar ------------------------------------------------------------------

@pytest.mark.parametrize("eco,v", [(e, v) for e, vs in VALID.items() for v in vs])
def test_ver_valid_text_is_a_release(fleet, eco, v):
    r = fleet.release("libz", v, eco=eco)
    assert r.status == 201 and r.json["release"]["version"] == v, r


@pytest.mark.parametrize("eco,v", [(e, v) for e, vs in INVALID.items() for v in vs])
def test_ver_invalid_text_is_422(fleet, eco, v):
    err(fleet.release("libz", v, eco=eco), 422, "validation_failed")


@pytest.mark.parametrize("eco", ["wren", "heron", "crane"])
def test_ver_other_ecosystems_text_is_422(fleet, eco):
    for other, v in ONLY.items():
        if other != eco and v is not None and not M.valid(eco, v):
            err(fleet.release("libz", v, eco=eco), 422, "validation_failed")


LONG = {
    "wren": ("1.0.0-" + "a" * 58, "1.0.0-" + "a" * 59),
    "heron": ("999999999!999999999.999999999.999999999.999999999.99999999.post1",
              "999999999!999999999.999999999.999999999.999999999.999999999.post1"),
    "crane": ("1." + "a" * 62, "1." + "a" * 63),
}


@pytest.mark.parametrize("eco", list(LONG))
def test_ver_64_characters_accepted_65_is_422(fleet, eco):
    v64, v65 = LONG[eco]
    assert len(v64) == 64 and len(v65) == 65, (len(v64), len(v65))
    assert fleet.release("libz", v64, eco=eco).status == 201
    err(fleet.release("libz", v65, eco=eco), 422, "validation_failed")


def test_ver_range_bounds_in_advisory_ecosystem(fleet):
    assert fleet.advisory("A1", "libz", [{"introduced": "1!0.3", "fixed": "1!2.0rc1"}], eco="heron").status == 201
    err(fleet.advisory("A2", "libz", [{"introduced": None, "fixed": "2.0rc1"}]), 422, "validation_failed")
    err(fleet.advisory("A3", "libz", [{"introduced": "1.0.0-rc.1", "fixed": None}], eco="heron"),
        422, "validation_failed")
    assert fleet.advisory("A4", "libz", [{"introduced": "1.0~rc1", "fixed": "1.0-1"}], eco="crane").status == 201


def test_ver_scan_version_in_entry_ecosystem(fleet):
    assert fleet.release("libz", "2.0rc1", eco="heron").status == 201
    err(fleet.scan("d1", [("wren", "libz", "2.0rc1")], day=0), 422, "validation_failed")
    assert fleet.scan("d1", [("heron", "libz", "2.0rc1")], day=0).status == 200


# --- Versions: order ----------------------------------------------------------------------

@pytest.mark.parametrize("eco", list(CHAINS))
def test_ver_order_of_each_ecosystem(api, eco):
    """For a chain v0 < v1 < ...: deployment e_i runs v_i, advisory A_j covers versions older than v_j."""
    chain = CHAINS[eco]
    n = len(chain)
    api.reset(doc_with(n))
    for v in chain:
        assert api.release("pk", v, eco=eco).status == 201
    for j, v in enumerate(chain):
        assert api.advisory(f"A{j:02d}", "pk", [{"introduced": None, "fixed": v}], eco=eco).status == 201
    for i, v in enumerate(chain):
        assert api.scan(f"e{i:02d}", [(eco, "pk", v)], day=0).status == 200
    got = exposure_pairs(api)
    want = {(f"e{i:02d}", f"A{j:02d}") for i in range(n) for j in range(n) if i < j}
    assert got == want, f"{eco}: missing {sorted(want - got)[:8]} unexpected {sorted(got - want)[:8]}"
    # introduced bounds are inclusive: advisory B_j covers v_j and newer
    for j, v in enumerate(chain):
        assert api.advisory(f"B{j:02d}", "pk", [{"introduced": v, "fixed": None}], eco=eco).status == 201
    got = {p for p in exposure_pairs(api) if p[1].startswith("B")}
    want = {(f"e{i:02d}", f"B{j:02d}") for i in range(n) for j in range(n) if i >= j}
    assert got == want, f"{eco}: missing {sorted(want - got)[:8]} unexpected {sorted(got - want)[:8]}"


@pytest.mark.parametrize("eco,a,b", [(e, a, b) for e, ps in SAME.items() for a, b in ps])
def test_ver_same_version_written_differently(fleet, eco, a, b):
    assert fleet.release("libz", a, eco=eco).status == 201
    # a released version, not the same text
    err(fleet.release("libz", b, eco=eco, day=1), 409, "already_released")
    assert fleet.scan("d1", [(eco, "libz", b)], day=1).status == 200
    # the record keeps the text the scan wrote
    assert fleet.deployment("d1").json["deployment"]["packages"] == [{"ecosystem": eco, "package": "libz",
                                                                       "version": b}]
    # [a, ...) covers b; [..., a) does not
    assert fleet.advisory("A1", "libz", [{"introduced": a, "fixed": None}], eco=eco, day=1).status == 201
    assert fleet.advisory("A2", "libz", [{"introduced": None, "fixed": a}], eco=eco, day=1).status == 201
    ex = fleet.all_exposures()
    assert [(e["advisory_id"], e["version"]) for e in ex] == [("A1", b)], ex


def test_ver_records_keep_written_text(fleet):
    assert fleet.release("libz", "1.0", eco="heron").status == 201
    assert fleet.release("libz", "2.0.0", eco="heron").status == 201
    r = fleet.advisory("A1", "libz", [{"introduced": "1.0.0.0", "fixed": "2.0"}], eco="heron")
    assert r.json["advisory"]["ranges"] == [{"introduced": "1.0.0.0", "fixed": "2.0"}], r
    assert fleet.scan("d3", [("heron", "libz", "1")], day=0).status == 200
    ex = fleet.all_exposures()
    assert [(e["deployment_id"], e["version"]) for e in ex] == [("d3", "1")], ex
    p = fleet.plan(0, 5).json["plan"]
    assert len(p["upgrades"]) == 1 and M.same("heron", p["upgrades"][0]["version"], "2.0"), p
    assert p["upgrades"][0]["ecosystem"] == "heron", p
    # the plan's text is kept by the plan record (a repeat of the request answers the same)


# --- Plans: slots -------------------------------------------------------------------------

def slot_fleet(api, extra=4):
    api.reset(doc_with(extra))
    return api


def test_slots_shared_version_takes_one_slot(api):
    """heron libz to 2.0 on four deployments and plain liba on e00: 2 slots of 3, so every one is planned."""
    slot_fleet(api)
    assert api.release("libz", "1.0", eco="heron").status == 201
    assert api.release("libz", "2.0", eco="heron").status == 201
    assert api.release("liba", "1.0.0").status == 201
    assert api.release("liba", "2.0.0").status == 201
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron").status == 201
    assert api.advisory("A2", "liba", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    for i in range(4):
        pk = [("heron", "libz", "1.0")] + ([("plain", "liba", "1.0.0")] if i == 0 else [])
        assert api.scan(f"e{i:02d}", pk, day=0).status == 200
    p = api.plan(0, 3).json["plan"]
    got = sorted((u["deployment_id"], u["ecosystem"], u["package"]) for u in p["upgrades"])
    want = sorted([(f"e{i:02d}", "heron", "libz") for i in range(4)] + [("e00", "plain", "liba")])
    assert got == want, p
    assert all(M.same(u["ecosystem"], u["version"], "2.0" if u["ecosystem"] == "heron" else "2.0.0")
               for u in p["upgrades"]), p


def test_slots_plain_upgrades_take_a_slot_each(api):
    slot_fleet(api)
    assert api.release("liba", "1.0.0").status == 201
    assert api.release("liba", "2.0.0").status == 201
    assert api.advisory("A1", "liba", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    for i in range(4):
        assert api.scan(f"e{i:02d}", [("liba", "1.0.0")], day=0).status == 200
    p = api.plan(0, 2).json["plan"]
    assert len(p["upgrades"]) == 2, p


def test_slots_spec_example_three_slots(api):
    """heron libz 2.0 on three deployments, heron libz 2.1 on a fourth, crane libz 2.0: three slots."""
    slot_fleet(api)
    for v in ("1.0", "2.0", "2.0.post1", "2.1"):
        assert api.release("libz", v, eco="heron").status == 201
    for v in ("1.0", "2.0"):
        assert api.release("libz", v, eco="crane").status == 201
    # A1 covers heron 1.x only; A2 covers 2.0.post1 only; A3 covers crane libz before 2.0
    assert api.advisory("A1", "libz", [{"introduced": "1.0", "fixed": "2.0"}], eco="heron").status == 201
    assert api.advisory("A2", "libz", [{"introduced": "2.0.post1", "fixed": "2.1"}], eco="heron").status == 201
    assert api.advisory("A3", "libz", [{"introduced": None, "fixed": "2.0"}], eco="crane").status == 201
    for i in range(3):
        assert api.scan(f"e{i:02d}", [("heron", "libz", "1.0")], day=0).status == 200
    assert api.scan("e03", [("heron", "libz", "2.0.post1"), ("crane", "libz", "1.0")], day=0).status == 200
    m = M.Model(doc_with(4)["deployments"])
    for v in ("1.0", "2.0", "2.0.post1", "2.1"):
        m.release("libz", v, "heron")
    for v in ("1.0", "2.0"):
        m.release("libz", v, "crane")
    m.advisory("A1", "libz", [{"introduced": "1.0", "fixed": "2.0"}], 50, "heron")
    m.advisory("A2", "libz", [{"introduced": "2.0.post1", "fixed": "2.1"}], 50, "heron")
    m.advisory("A3", "libz", [{"introduced": None, "fixed": "2.0"}], 50, "crane")
    for i in range(3):
        m.scan(f"e{i:02d}", [("heron", "libz", "1.0")])
    m.scan("e03", [("heron", "libz", "2.0.post1"), ("crane", "libz", "1.0")])
    p = api.plan(0, 3).json["plan"]
    assert M.Model.count_slots(p["upgrades"]) <= 3, p
    assert m.check_plan(0, 3, p["upgrades"]) == [], p
    # heron 2.1 on all four and crane 2.0 take two slots: three slots always reach every exposure
    p1 = api.plan(1, 1).json["plan"]
    assert M.Model.count_slots(p1["upgrades"]) == 1 and len(p1["upgrades"]) >= 1, p1
    assert m.check_plan(1, 1, p1["upgrades"]) == [], p1


def test_slots_rule3_never_more_slots_than_asked(api):
    slot_fleet(api, extra=6)
    for eco in ("wren", "crane"):
        for v in ("1.0.0", "2.0.0", "3.0.0"):
            assert api.release("libz", v, eco=eco).status == 201
        assert api.advisory(f"A-{eco}", "libz", [{"introduced": None, "fixed": "2.0.0"}], eco=eco).status == 201
    for i in range(6):
        eco = "wren" if i % 2 else "crane"
        assert api.scan(f"e{i:02d}", [(eco, "libz", "1.0.0")], day=0).status == 200
    p = api.plan(0, 1).json["plan"]
    assert M.Model.count_slots(p["upgrades"]) <= 1, p
    assert len({u["ecosystem"] for u in p["upgrades"]}) == 1, p
    assert len(p["upgrades"]) >= 1, p


def random_fleet(api, rnd, n_dep=12, n_pkg=10):
    doc = std_doc()
    doc["deployments"] = [{"deployment_id": f"r{i:02d}", "team_id": "t1" if i % 2 else "t2",
                           "criticality": rnd.randint(1, 5),
                           "windows": sorted(rnd.sample(range(7), rnd.randint(1, 7)))} for i in range(n_dep)]
    api.reset(doc)
    m = M.Model(doc["deployments"])
    pkgs = []
    for k in range(n_pkg):
        eco = ECOS[k % 4]
        name = f"p{k}"
        chain = CHAINS[eco]
        rel = sorted(rnd.sample(range(len(chain)), rnd.randint(3, min(8, len(chain)))))
        for i in rel:
            assert api.release(name, chain[i], eco=eco).status == 201
            m.release(name, chain[i], eco)
        pkgs.append((eco, name, [chain[i] for i in rel]))
    aid = 0
    for eco, name, rel in pkgs:
        for _ in range(rnd.randint(1, 3)):
            a, b = sorted(rnd.sample(range(len(rel)), 2))
            rng = [{"introduced": rel[a] if rnd.random() < 0.5 else None, "fixed": rel[b]}]
            sev = rnd.randint(1, 100)
            assert api.advisory(f"A{aid:03d}", name, rng, severity=sev, eco=eco).status == 201
            m.advisory(f"A{aid:03d}", name, rng, sev, eco)
            aid += 1
    for d in doc["deployments"]:
        chosen = rnd.sample(pkgs, rnd.randint(2, 6))
        entries = [(eco, name, rel[rnd.randrange(len(rel) - 1)]) for eco, name, rel in chosen]
        assert api.scan(d["deployment_id"], entries, day=0).status == 200
        m.scan(d["deployment_id"], entries)
    return m, pkgs, doc


@pytest.mark.parametrize("seed", [2001, 2002, 2003, 2004, 2005, 2006])
def test_slots_rules_3_and_4_on_random_fleets(api, seed):
    rnd = random.Random(seed)
    m, pkgs, doc = random_fleet(api, rnd)
    day = 0
    for step in range(8):
        day += rnd.randint(1, 3)
        # yank or freeze now and then
        if rnd.random() < 0.5:
            eco, name, rel = rnd.choice(pkgs)
            v = rnd.choice(rel)
            r = api.yank(name, v, eco=eco, day=day)
            assert r.status in (200, 409), r
            if r.status == 200:
                m.yank(name, v, eco)
        if rnd.random() < 0.5:
            dep = rnd.choice(doc["deployments"])["deployment_id"]
            frm = day + rnd.randint(0, 2)
            until = frm + rnd.randint(0, 3)
            assert api.freeze(dep, frm, until, day=day).status == 201
            m.freeze(dep, frm, until)
        slots = rnd.randint(1, 6)
        r = api.plan(day, slots)
        assert r.status == 201, r
        ups = r.json["plan"]["upgrades"]
        bad = m.check_plan(day, slots, ups)
        assert bad == [], (seed, day, slots, bad[:5], ups)


# --- Yanked releases ----------------------------------------------------------------------

def test_yank_200_names_release_as_released(fleet):
    assert fleet.release("libz", "2.0", eco="heron").status == 201
    r = fleet.yank("libz", "2.0.0", eco="heron", day=9)
    assert r.status == 200 and r.json == {"yank": {"ecosystem": "heron", "package": "libz", "version": "2.0",
                                                   "day": 9}}, r


def test_yank_without_ecosystem_is_plain(fleet):
    assert fleet.release("libz", "2.0.0").status == 201
    r = fleet.yank("libz", "2.0.0", day=1)
    assert r.status == 200 and r.json == {"yank": {"ecosystem": "plain", "package": "libz", "version": "2.0.0",
                                                   "day": 1}}, r


def test_yank_unreleased_is_409_unknown_release(fleet):
    assert fleet.release("libz", "2.0.0", eco="wren").status == 201
    err(fleet.yank("libz", "2.0.1", eco="wren"), 409, "unknown_release")
    err(fleet.yank("libz", "2.0.0", eco="crane"), 409, "unknown_release")
    err(fleet.yank("libz", "2.0.0"), 409, "unknown_release")
    err(fleet.yank("nopkg", "1.0.0"), 409, "unknown_release")


def test_yank_twice_is_409_already_yanked(fleet):
    assert fleet.release("libz", "2.0.0", eco="wren").status == 201
    assert fleet.yank("libz", "2.0.0", eco="wren").status == 200
    err(fleet.yank("libz", "2.0.0", eco="wren", day=1), 409, "already_yanked")
    err(fleet.yank("libz", "2.0.0+meta", eco="wren", day=1), 409, "already_yanked")


@pytest.mark.parametrize("tok", [OPS, SCAN, T1])
def test_yank_is_for_the_feed_403(fleet, tok):
    assert fleet.release("libz", "2.0.0").status == 201
    err(fleet.yank("libz", "2.0.0", token=tok), 403, "forbidden")


def test_yank_without_token_is_401(fleet):
    err(fleet.post("/yanks", {"package": "libz", "version": "2.0.0", "day": 0}), 401, "unauthenticated")


@pytest.mark.parametrize("body", [{"package": "libz", "day": 0}, {"version": "2.0.0", "day": 0},
                                  {"package": "libz", "version": "2.0.0"},
                                  {"package": "libz", "version": "2.0", "day": 0},
                                  {"package": "libz", "version": "2.0.0", "day": 0, "x": 1},
                                  {"package": "libz", "version": "2.0.0", "day": -1},
                                  {"package": "libz", "version": 2, "day": 0}])
def test_yank_invalid_body_is_422(fleet, body):
    assert fleet.release("libz", "2.0.0").status == 201
    err(fleet.post("/yanks", body, token=FEED), 422, "validation_failed")


def test_yank_needs_idempotency_key(fleet):
    assert fleet.release("libz", "2.0.0").status == 201
    err(fleet.post("/yanks", {"package": "libz", "version": "2.0.0", "day": 0}, token=FEED, key=False),
        422, "validation_failed")
    # nothing was yanked
    assert fleet.yank("libz", "2.0.0").status == 200


def test_yank_repeat_returns_first_answer(fleet):
    assert fleet.release("libz", "2.0", eco="heron").status == 201
    k = new_key()
    r1 = fleet.yank("libz", "2.0.0", eco="heron", day=2, key=k)
    r2 = fleet.yank("libz", "2.0.0", eco="heron", day=2, key=k)
    assert r1.status == 200 and (r2.status, r2.json) == (r1.status, r1.json), (r1, r2)
    # the same key with another body is a reuse
    err(fleet.yank("libz", "2.0", eco="heron", day=2, key=k), 409, "idempotency_key_reuse")


def test_yank_stale_day_is_409(fleet):
    assert fleet.release("libz", "2.0.0", day=5).status == 201
    err(fleet.yank("libz", "2.0.0", day=4), 409, "stale_time")
    assert fleet.yank("libz", "2.0.0", day=6).status == 200
    err(fleet.release("libz", "3.0.0", day=5), 409, "stale_time")


def test_yank_excluded_from_plans(fleet):
    for v in ("1.0.0", "2.0.0", "2.1.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d3", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.yank("libz", "2.0.0", day=1).status == 200
    p = fleet.plan(1, 5).json["plan"]
    assert p["upgrades"] == [{"deployment_id": "d3", "ecosystem": "plain", "package": "libz", "version": "2.1.0"}], p
    assert fleet.yank("libz", "2.1.0", day=2).status == 200
    assert fleet.plan(2, 5).json["plan"]["upgrades"] == []


def test_yank_by_other_text_excluded_from_plans(fleet):
    for v in ("1.0", "2.0", "3.0"):
        assert fleet.release("libz", v, eco="heron").status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron").status == 201
    assert fleet.scan("d3", [("heron", "libz", "1.0")], day=0).status == 200
    assert fleet.yank("libz", "2.0.0.0", eco="heron", day=1).status == 200
    p = fleet.plan(1, 5).json["plan"]
    assert len(p["upgrades"]) == 1 and M.same("heron", p["upgrades"][0]["version"], "3.0"), p


def test_yank_scan_may_report_yanked_release(fleet):
    assert fleet.release("libz", "2.0.0").status == 201
    assert fleet.yank("libz", "2.0.0").status == 200
    assert fleet.scan("d1", [("libz", "2.0.0")], day=0).status == 200
    assert fleet.deployment("d1").json["deployment"]["packages"][0]["version"] == "2.0.0"


# --- Freezes ------------------------------------------------------------------------------

def test_freeze_201_echoes(fleet):
    r = fleet.freeze("d1", 12, 15, day=10)
    assert r.status == 201 and r.json == {"freeze": {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}}, r


def test_freeze_team_own_deployment(fleet):
    assert fleet.freeze("d1", 1, 1, token=T1).status == 201
    assert fleet.freeze("d3", 1, 2, token=T2).status == 201
    err(fleet.freeze("d3", 1, 2, token=T1), 404, "not_found")
    err(fleet.freeze("d1", 1, 2, token=T2), 404, "not_found")


@pytest.mark.parametrize("tok", [OPS, T1])
def test_freeze_unknown_deployment_is_404(fleet, tok):
    err(fleet.freeze("nope", 1, 2, token=tok), 404, "not_found")


@pytest.mark.parametrize("tok", [FEED, SCAN])
def test_freeze_feed_and_scanner_403(fleet, tok):
    err(fleet.freeze("d1", 1, 2, token=tok), 403, "forbidden")


def test_freeze_without_token_401(fleet):
    err(fleet.post("/freezes", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0}), 401, "unauthenticated")


@pytest.mark.parametrize("body", [
    {"deployment_id": "d1", "from": 4, "until": 6, "day": 5},       # from before day
    {"deployment_id": "d1", "from": 6, "until": 5, "day": 5},       # until before from
    {"deployment_id": "d1", "from": 6, "day": 5},
    {"deployment_id": "d1", "until": 6, "day": 5},
    {"from": 6, "until": 7, "day": 5},
    {"deployment_id": "d1", "from": 6, "until": 7},
    {"deployment_id": "d1", "from": "6", "until": 7, "day": 5},
    {"deployment_id": "d1", "from": 6.5, "until": 7, "day": 5},
    {"deployment_id": "d1", "from": 6, "until": None, "day": 5},
    {"deployment_id": "d1", "from": 6, "until": 7, "day": 5, "x": 1},
    {"deployment_id": 1, "from": 6, "until": 7, "day": 5},
])
def test_freeze_invalid_body_is_422(fleet, body):
    err(fleet.post("/freezes", body, token=OPS), 422, "validation_failed")


def test_freeze_from_equal_day_and_until_equal_from(fleet):
    assert fleet.freeze("d1", 5, 5, day=5).status == 201


def test_freeze_needs_idempotency_key(fleet):
    err(fleet.post("/freezes", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0}, token=OPS, key=False),
        422, "validation_failed")


def test_freeze_repeat_returns_first_answer(fleet):
    k = new_key()
    r1 = fleet.freeze("d1", 3, 4, day=2, key=k)
    r2 = fleet.freeze("d1", 3, 4, day=2, key=k)
    assert r1.status == 201 and (r2.status, r2.json) == (r1.status, r1.json), (r1, r2)
    err(fleet.freeze("d1", 3, 5, day=2, key=k), 409, "idempotency_key_reuse")


def test_freeze_stale_day_is_409(fleet):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    err(fleet.freeze("d1", 5, 6, day=4), 409, "stale_time")
    assert fleet.freeze("d1", 9, 9, day=8).status == 201
    err(fleet.release("libz", "1.0.1", day=7), 409, "stale_time")


def _frozen_fleet(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d3", [("libz", "1.0.0")], day=0).status == 200
    return fleet


def test_freeze_no_upgrade_on_frozen_days(fleet):
    _frozen_fleet(fleet)
    assert fleet.freeze("d3", 12, 15, day=10).status == 201
    for day in (12, 13, 14, 15):
        assert fleet.plan(day, 5).json["plan"]["upgrades"] == [], day
    p = fleet.plan(16, 5).json["plan"]
    assert [u["deployment_id"] for u in p["upgrades"]] == ["d3"], p


def test_freeze_day_before_from_is_not_frozen(fleet):
    _frozen_fleet(fleet)
    assert fleet.freeze("d3", 12, 15, day=10).status == 201
    p = fleet.plan(11, 5).json["plan"]
    assert [u["deployment_id"] for u in p["upgrades"]] == ["d3"], p


def test_freeze_every_freeze_counts(fleet):
    _frozen_fleet(fleet)
    assert fleet.freeze("d3", 3, 3, day=1).status == 201
    assert fleet.freeze("d3", 5, 6, day=1).status == 201
    assert fleet.plan(3, 5).json["plan"]["upgrades"] == []
    assert [u["deployment_id"] for u in fleet.plan(4, 5).json["plan"]["upgrades"]] == ["d3"]
    assert fleet.plan(5, 5).json["plan"]["upgrades"] == []
    assert fleet.plan(6, 5).json["plan"]["upgrades"] == []


def test_freeze_only_its_deployment(fleet):
    _frozen_fleet(fleet)
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.freeze("d3", 7, 7, day=1).status == 201
    p = fleet.plan(7, 5).json["plan"]   # day 7: weekday 0, d1 in window
    assert [u["deployment_id"] for u in p["upgrades"]] == ["d1"], p


# --- Upgrades: a stage-1 export -----------------------------------------------------------

S1 = os.environ.get("EXPOSURE_S1_BASE")


@pytest.mark.skipif(not S1, reason="needs a stage-1 service (EXPOSURE_S1_BASE)")
def test_upgrade_import_stage1_export(api):
    s1 = Api(S1)
    try:
        s1.reset(std_doc())
        k_rel = new_key()
        r_rel = s1.release("libz", "1.0.0", key=k_rel)
        assert r_rel.status == 201, r_rel
        assert s1.release("libz", "2.0.0", day=1).status == 201
        assert s1.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95, day=2).status == 201
        k_scan = new_key()
        r_scan = s1.scan("d1", [("libz", "1.0.0")], day=3, key=k_scan)
        assert r_scan.status == 200
        assert s1.scan("d3", [("libz", "1.0.0")], day=3).status == 200
        k_plan = new_key()
        r_plan = s1.plan(3, 1, key=k_plan)
        assert r_plan.status == 201, r_plan
        k_ref = new_key()
        r_ref = s1.release("libz", "1.0.0", day=4, key=k_ref)
        assert r_ref.status == 409, r_ref
        e1 = s1.all_exposures()
        sm1 = s1.summary().json
        exp = s1.get("/_test/export")
        assert exp.status == 200, exp
        doc = exp.json
    finally:
        s1.close()
    r = api.post("/_test/import", doc)
    assert r.status == 204, r
    # every package is plain
    d = api.deployment("d1").json["deployment"]
    assert d["packages"] == [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}], d
    e2 = api.all_exposures()
    assert e2 == [{**e, "ecosystem": "plain", "via": [e["package"]]} for e in e1], (e1, e2)
    assert api.summary().json == sm1
    # the quarter continues: day 3 is the highest day (the refusal on day 4 did not raise it)
    err(api.release("libz", "3.0.0", day=2), 409, "stale_time")
    # completed responses are repeated exactly as they were
    for k, call, first in ((k_rel, lambda k: api.release("libz", "1.0.0", key=k), r_rel),
                           (k_scan, lambda k: api.scan("d1", [("libz", "1.0.0")], day=3, key=k), r_scan),
                           (k_plan, lambda k: api.plan(3, 1, key=k), r_plan),
                           (k_ref, lambda k: api.release("libz", "1.0.0", day=4, key=k), r_ref)):
        again = call(k)
        assert (again.status, again.json) == (first.status, first.json), (first, again)
    # stage-2 features work on the imported quarter
    assert api.release("libz", "2.0", eco="heron", day=4).status == 201
    assert api.yank("libz", "2.0.0", day=4).status == 200
    assert api.plan(7, 5).json["plan"]["upgrades"] == []
    assert api.freeze("d1", 8, 9, day=7).status == 201


def test_upgrade_stage2_export_roundtrip_keeps_ecosystems_yanks_freezes(fleet):
    assert fleet.release("libz", "1.0", eco="heron").status == 201
    assert fleet.release("libz", "2.0", eco="heron").status == 201
    assert fleet.release("libz", "3.0", eco="heron").status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron").status == 201
    assert fleet.scan("d3", [("heron", "libz", "1.0.0")], day=0).status == 200
    assert fleet.yank("libz", "2.0", eco="heron", day=1).status == 200
    assert fleet.freeze("d3", 2, 2, day=1).status == 201
    e1 = fleet.all_exposures()
    doc = fleet.get("/_test/export").json
    fleet.reset(std_doc())
    assert fleet.post("/_test/import", doc).status == 204
    assert fleet.all_exposures() == e1
    err(fleet.yank("libz", "2.0", eco="heron", day=1), 409, "already_yanked")
    assert fleet.plan(2, 5).json["plan"]["upgrades"] == []
    p = fleet.plan(3, 5).json["plan"]
    assert len(p["upgrades"]) == 1 and M.same("heron", p["upgrades"][0]["version"], "3.0"), p


# --- Dashboard (HTTP level; the browser walk is in ui/) ------------------------------------

def test_dash_served_without_token(api):
    r = api.get("/dashboard")
    assert r.status == 200, r
    assert "text/html" in r.headers.get("content-type", ""), r.headers


def test_dash_loads_nothing_from_other_hosts(api):
    html = api.get("/dashboard").text
    refs = re.findall(r"""\bsrc\s*=\s*["']?\s*([^"'\s>]+)""", html, re.I)
    refs += re.findall(r"""<link\b[^>]*\bhref\s*=\s*["']?\s*([^"'\s>]+)""", html, re.I)
    refs += re.findall(r"""url\(\s*["']?([^"')]+)""", html, re.I)
    refs += re.findall(r"""@import\s+["']([^"']+)""", html, re.I)
    own = httpx.URL(api.base).host
    for ref in refs:
        low = ref.lower().strip()
        if low.startswith("//") or re.match(r"^[a-z][a-z0-9+.-]*://", low):
            assert httpx.URL(ref if not low.startswith("//") else "http:" + ref).host == own, \
                f"dashboard loads from another host: {ref}"
    # every same-origin script and stylesheet it names is served
    for ref in refs:
        if ref.startswith("/") and not ref.startswith("//") and re.search(r"\.(js|css|mjs)(\?|$)", ref):
            assert api.get(ref.split("#")[0]).status == 200, ref



def test_dash_names_every_testid(api):
    html = api.get("/dashboard").text
    # the static ids are in the page or in the scripts it serves
    texts = [html]
    for ref in re.findall(r"""src\s*=\s*["']([^"']+\.m?js[^"']*)""", html, re.I):
        if ref.startswith("/") and not ref.startswith("//"):
            texts.append(api.get(ref).text)
    blob = "\n".join(texts)
    for tid in ("dashboard-token", "dashboard-open", "dashboard-refresh", "dashboard-error", "summary-day",
                "summary-open-exposures", "summary-overdue", "summary-exploited-open", "summary-risk",
                "exposures-ecosystem", "exposures"):
        assert tid in blob, f"data-testid {tid} not found in the page or its scripts"
