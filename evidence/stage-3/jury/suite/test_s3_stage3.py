"""Stage 3: requirements, top-level packages (via), plans with requirements, reading the past (as_of),
the stage-2 export upgrade."""
from __future__ import annotations

import os
import random

import pytest

import model as M
from conftest import FEED, OPS, SCAN, T1, Api, err, new_key, std_doc

OPEN = [{"introduced": None, "fixed": None}]
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]


def R(pkg, introduced=None, fixed=None):
    return {"package": pkg, "range": {"introduced": introduced, "fixed": fixed}}


def via_of(api, dep=None, **params):
    return {(e["deployment_id"], e["advisory_id"]): e["via"] for e in api.all_exposures(deployment_id=dep, **params)}


# --- Requirements: records and validation ----------------------------------------------------

def test_req_release_record_shows_requires(fleet):
    req = [R("libz", "1.2.0", "2.0.0")]
    r = fleet.release("app", "2.1.0", eco="wren", day=3, requires=req)
    assert r.status == 201 and r.json == {"release": {"ecosystem": "wren", "package": "app", "version": "2.1.0",
                                                      "day": 3, "requires": req}}, r


def test_req_empty_list_is_shown_as_empty(fleet):
    r = fleet.release("app", "1.0.0", requires=[])
    assert r.status == 201 and r.json["release"]["requires"] == [], r


def test_req_without_requires_shows_empty(fleet):
    r = fleet.release("app", "1.0.0", eco="heron")
    assert r.status == 201 and r.json["release"]["requires"] == [], r


def test_req_package_need_not_have_a_release(fleet):
    r = fleet.release("app", "1.0.0", requires=[R("ghost", None, "2.0.0")])
    assert r.status == 201 and r.json["release"]["requires"] == [R("ghost", None, "2.0.0")], r


def test_req_ranges_in_release_ecosystem(fleet):
    req = [R("libz", "1!0.3", "1!2.0rc1"), R("zlib", "2.0.post1", None)]
    r = fleet.release("app", "1.0", eco="heron", requires=req)
    assert r.status == 201 and r.json["release"]["requires"] == req, r
    req = [R("libz", "1.0~rc1", "1.0-1")]
    assert fleet.release("app", "1.0", eco="crane", requires=req).status == 201


def test_req_up_to_ten(fleet):
    ten = [R(f"lib{i}", None, "9.0.0") for i in range(10)]
    r = fleet.release("app", "1.0.0", requires=ten)
    assert r.status == 201 and r.json["release"]["requires"] == ten, r
    err(fleet.release("app", "1.0.1", requires=ten + [R("lib10", None, "9.0.0")]), 422, "validation_failed")


@pytest.mark.parametrize("requires", [
    [R("app", None, "2.0.0")],                                       # its own package
    [R("libz", None, "2.0.0"), R("libz", "3.0.0", None)],            # the same package twice
    [R("libz", "2.0.0", "1.0.0")],                                   # introduced not older than fixed
    [R("libz", "2.0.0", "2.0.0")],
    [R("libz", "1.0", None)],                                        # not a plain version
    [R("libz", None, "1.0.0-rc.1")],
    [R("BAD", None, "1.0.0")],                                       # not a package name
    [{"package": "libz"}],
    [{"range": {"introduced": None, "fixed": None}}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None}, "x": 1}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None, "x": 1}}],
    [{"package": "libz", "range": "1.0.0"}],
    [{"package": 5, "range": {"introduced": None, "fixed": None}}],
    ["libz"],
    {"package": "libz", "range": {"introduced": None, "fixed": None}},
    "libz",
])
def test_req_invalid_requires_is_422_and_records_nothing(fleet, requires):
    err(fleet.post("/releases", {"package": "app", "version": "1.0.0", "day": 0, "requires": requires},
                   token=FEED), 422, "validation_failed")
    assert fleet.release("app", "1.0.0").status == 201


def test_req_range_text_of_other_ecosystem_is_422(fleet):
    err(fleet.release("app", "1.0", eco="heron", requires=[R("libz", "1.0.0-rc.1", None)]), 422, "validation_failed")
    err(fleet.release("app", "1.0.0", eco="wren", requires=[R("libz", None, "2.0rc1")]), 422, "validation_failed")


def test_req_same_version_still_already_released(fleet):
    assert fleet.release("app", "1.0", eco="heron").status == 201
    err(fleet.release("app", "1.0.0", eco="heron", requires=[R("libz", None, "2.0")], day=1), 409, "already_released")


def test_req_repeat_returns_first_answer(fleet):
    k = new_key()
    req = [R("libz", None, "2.0.0")]
    r1 = fleet.release("app", "1.0.0", requires=req, key=k)
    r2 = fleet.release("app", "1.0.0", requires=req, key=k)
    assert r1.status == 201 and (r2.status, r2.json) == (r1.status, r1.json)
    err(fleet.release("app", "1.0.0", requires=[R("libz", None, "3.0.0")], key=k), 409, "idempotency_key_reuse")


def test_req_advisory_get_answers_the_whole_record(fleet):
    r = fleet.advisory("A1", "libz", [{"introduced": "1!0.3", "fixed": "1!2.0rc1"}, {"introduced": "3.0", "fixed": None}],
                       severity=75, likelihood=20, eco="heron", day=0)
    assert r.status == 201, r
    g = fleet.get("/advisories/A1", token=OPS)
    assert g.status == 200 and g.json == r.json, (r, g)


# --- Top-level packages: via ------------------------------------------------------------------

def rel(api, eco, pkg, v, requires=None, day=0):
    r = api.release(pkg, v, eco=eco, requires=requires, day=day)
    assert r.status == 201, r


def test_via_without_requirements_is_the_package(fleet):
    rel(fleet, "wren", "libz", "1.0.0")
    rel(fleet, "wren", "api", "1.0.0")
    assert fleet.advisory("A1", "libz", OPEN, eco="wren").status == 201
    assert fleet.scan("d1", [("wren", "libz", "1.0.0"), ("wren", "api", "1.0.0")], day=0).status == 200
    ex = fleet.all_exposures()
    assert [(e["package"], e["via"]) for e in ex] == [("libz", ["libz"])], ex


def test_via_two_clients(fleet):
    rel(fleet, "wren", "libz", "1.4.0")
    rel(fleet, "wren", "api", "1.0.0", [R("libz", None, "2.0.0")])
    rel(fleet, "wren", "worker", "1.0.0", [R("libz", "1.0.0", None)])
    assert fleet.advisory("A1", "libz", OPEN, eco="wren").status == 201
    assert fleet.advisory("A2", "api", OPEN, eco="wren").status == 201
    assert fleet.scan("d1", [("wren", "libz", "1.4.0"), ("wren", "worker", "1.0.0"), ("wren", "api", "1.0.0")],
                      day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["api", "worker"], ("d1", "A2"): ["api"]}


def test_via_chain(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "mid", "1.0.0", [R("libz")])
    rel(fleet, "plain", "app", "1.0.0", [R("mid")])
    for i, p in enumerate(("libz", "mid", "app")):
        assert fleet.advisory(f"A{i}", p, OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("mid", "1.0.0"), ("app", "1.0.0")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A0"): ["app"], ("d1", "A1"): ["app"], ("d1", "A2"): ["app"]}


def test_via_cycle_reaches_from_no_top_level(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "a", "1.0.0", [R("b"), R("libz")])
    rel(fleet, "plain", "b", "1.0.0", [R("a")])
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.advisory("A2", "a", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("a", "1.0.0"), ("b", "1.0.0")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): [], ("d1", "A2"): []}


def test_via_requirement_counts_even_when_not_holding(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "app", "1.0.0", [R("libz", "2.0.0", None)])
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("app", "1.0.0")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["app"]}


def test_via_only_packages_the_deployment_runs(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "app", "1.0.0", [R("libz")])
    rel(fleet, "plain", "other", "1.0.0", [R("ghost")])
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.advisory("A2", "other", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("other", "1.0.0")], day=0).status == 200
    assert fleet.scan("d3", [("libz", "1.0.0"), ("app", "1.0.0")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["libz"], ("d1", "A2"): ["other"], ("d3", "A1"): ["app"]}


def test_via_requirements_stay_in_their_ecosystem(fleet):
    for eco in ("plain", "wren"):
        rel(fleet, eco, "libz", "1.0.0")
    rel(fleet, "wren", "app", "1.0.0", [R("libz")])
    assert fleet.advisory("AP", "libz", OPEN).status == 201
    assert fleet.advisory("AW", "libz", OPEN, eco="wren").status == 201
    assert fleet.scan("d1", [("plain", "libz", "1.0.0"), ("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0")],
                      day=0).status == 200
    assert via_of(fleet) == {("d1", "AP"): ["libz"], ("d1", "AW"): ["app"]}


def test_via_uses_release_of_the_same_version(fleet):
    rel(fleet, "wren", "libz", "1.0.0")
    rel(fleet, "wren", "app", "1.0.0", [R("libz")])
    assert fleet.advisory("A1", "libz", OPEN, eco="wren").status == 201
    assert fleet.scan("d1", [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0+build.7")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["app"]}


def test_via_in_package_order_without_repeats(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "mid", "1.0.0", [R("libz")])
    tops = ["zeta", "alpha", "b1", "b-x", "a9"]
    for t in tops:
        rel(fleet, "plain", t, "1.0.0", [R("mid"), R("libz")])
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("mid", "1.0.0")] + [(t, "1.0.0") for t in tops], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): sorted(tops, key=str.encode)}
    assert sorted(tops, key=str.encode) == ["a9", "alpha", "b-x", "b1", "zeta"]


def test_via_follows_the_latest_scan(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "app", "1.0.0", [R("libz")])
    rel(fleet, "plain", "app", "2.0.0")
    assert fleet.advisory("A1", "libz", OPEN).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0"), ("app", "1.0.0")], day=0).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["app"]}
    assert fleet.scan("d1", [("libz", "1.0.0"), ("app", "2.0.0")], day=1).status == 200
    assert via_of(fleet) == {("d1", "A1"): ["libz"]}


def test_via_shown_with_every_filter(fleet):
    rel(fleet, "wren", "libz", "1.0.0")
    rel(fleet, "wren", "app", "1.0.0", [R("libz")])
    assert fleet.advisory("A1", "libz", OPEN, eco="wren").status == 201
    for d in ("d1", "d3"):
        assert fleet.scan(d, [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0")], day=0).status == 200
    for params in ({"deployment_id": "d3"}, {"ecosystem": "wren"}, {"limit": 1}):
        r = fleet.exposures(**params)
        assert r.status == 200 and all(e["via"] == ["app"] for e in r.json["exposures"]), r
    r = fleet.exposures(token=T1, deployment_id="d1")
    assert r.status == 200 and [e["via"] for e in r.json["exposures"]] == [["app"]], r


# --- Plans with requirements ----------------------------------------------------------------

def spec_example(api, extra_dep=False):
    rel(api, "plain", "libz", "1.0.0")
    rel(api, "plain", "libz", "1.1.0")
    rel(api, "plain", "libz", "2.0.0")
    rel(api, "plain", "api", "1.0.0", [R("libz", None, "1.1.0")])
    rel(api, "plain", "api", "2.0.0", [R("libz", "1.1.0", None)])
    rel(api, "plain", "worker", "1.0.0", [R("libz", None, "1.1.0")])
    rel(api, "plain", "worker", "2.0.0", [R("libz", "1.1.0", "2.0.0")])
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": "1.1.0"}], severity=95).status == 201
    assert api.scan("d3", [("libz", "1.0.0"), ("api", "1.0.0"), ("worker", "1.0.0")], day=0).status == 200
    m = M.Model(std_doc()["deployments"])
    for p, v, req in (("libz", "1.0.0", None), ("libz", "1.1.0", None), ("libz", "2.0.0", None),
                      ("api", "1.0.0", [R("libz", None, "1.1.0")]), ("api", "2.0.0", [R("libz", "1.1.0", None)]),
                      ("worker", "1.0.0", [R("libz", None, "1.1.0")]),
                      ("worker", "2.0.0", [R("libz", "1.1.0", "2.0.0")])):
        m.release(p, v, "plain", req)
    m.advisory("A1", "libz", [{"introduced": None, "fixed": "1.1.0"}], 95)
    m.scan("d3", [("libz", "1.0.0"), ("api", "1.0.0"), ("worker", "1.0.0")])
    return m


def test_plan_spec_example_three_slots_close_it(fleet):
    m = spec_example(fleet)
    p = fleet.plan(0, 3).json["plan"]
    got = sorted((u["deployment_id"], u["package"], u["version"]) for u in p["upgrades"])
    assert got == [("d3", "api", "2.0.0"), ("d3", "libz", "1.1.0"), ("d3", "worker", "2.0.0")], p
    assert m.check_plan(0, 3, p["upgrades"]) == [], p


def test_plan_spec_example_two_slots_no_set_fits(fleet):
    m = spec_example(fleet)
    p = fleet.plan(0, 2).json["plan"]
    assert m.check_plan(0, 2, p["upgrades"]) == [], p
    assert not any(u["package"] == "libz" for u in p["upgrades"]), p


def test_plan_spec_example_libz_alone_breaks_clients(fleet):
    m = spec_example(fleet)
    p = fleet.plan(0, 1).json["plan"]
    assert m.check_plan(0, 1, p["upgrades"]) == [], p
    assert p["upgrades"] == [], p


def test_plan_requirement_on_upgraded_package_holds(fleet):
    rel(fleet, "plain", "app", "1.0.0", [R("libz", "1.0.0", "2.0.0")])
    for v in ("1.0.0", "1.5.0", "2.0.0"):
        rel(fleet, "plain", "libz", v)
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "1.5.0"}]).status == 201
    assert fleet.scan("d3", [("app", "1.0.0"), ("libz", "1.0.0")], day=0).status == 200
    p = fleet.plan(0, 3).json["plan"]
    assert [(u["package"], u["version"]) for u in p["upgrades"]] == [("libz", "1.5.0")], p


def test_plan_requirement_of_upgraded_package_holds(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "libz", "1.5.0", [R("zlib", "2.0.0", None)])
    for v in ("1.0.0", "2.0.0"):
        rel(fleet, "plain", "zlib", v)
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "1.5.0"}]).status == 201
    assert fleet.scan("d3", [("libz", "1.0.0"), ("zlib", "1.0.0")], day=0).status == 200
    m = M.Model(std_doc()["deployments"])
    m.release("libz", "1.0.0")
    m.release("libz", "1.5.0", "plain", [R("zlib", "2.0.0", None)])
    for v in ("1.0.0", "2.0.0"):
        m.release("zlib", v)
    m.advisory("A1", "libz", [{"introduced": None, "fixed": "1.5.0"}], 50)
    m.scan("d3", [("libz", "1.0.0"), ("zlib", "1.0.0")])
    p = fleet.plan(0, 1).json["plan"]
    # libz alone breaks its own requirement and the pair takes two slots; zlib alone is allowed by rule 3
    assert m.check_plan(0, 1, p["upgrades"]) == [], p
    assert not any(u["package"] == "libz" for u in p["upgrades"]), p
    p = fleet.plan(1, 2).json["plan"]
    got = sorted((u["package"], u["version"]) for u in p["upgrades"])
    assert got == [("libz", "1.5.0"), ("zlib", "2.0.0")], p


def test_plan_requirement_on_package_not_run_never_holds(fleet):
    rel(fleet, "plain", "libz", "1.0.0")
    rel(fleet, "plain", "libz", "1.5.0", [R("ghost", None, None)])
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "1.5.0"}]).status == 201
    assert fleet.scan("d3", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.plan(0, 5).json["plan"]["upgrades"] == []


def test_plan_shared_slot_bundle_on_two_deployments(api):
    """wren bundle: libz, api and worker moved together on two deployments take three slots together."""
    doc = std_doc()
    api.reset(doc)
    m = M.Model(doc["deployments"])
    rows = [("libz", "1.0.0", None), ("libz", "1.0.1", None), ("libz", "2.0.0", None),
            ("api", "1.0.0", [R("libz", None, "1.0.1")]), ("api", "2.0.0", [R("libz", "1.0.1", None)]),
            ("worker", "1.0.0", [R("libz", None, "1.0.1")]), ("worker", "2.0.0", [R("libz", "1.0.1", "2.0.0")])]
    for p, v, req in rows:
        rel(api, "wren", p, v, req)
        m.release(p, v, "wren", req)
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": "1.0.1"}], eco="wren", severity=95).status == 201
    m.advisory("A1", "libz", [{"introduced": None, "fixed": "1.0.1"}], 95, "wren")
    for d in ("d1", "d3"):
        pk = [("wren", "libz", "1.0.0"), ("wren", "api", "1.0.0"), ("wren", "worker", "1.0.0")]
        assert api.scan(d, pk, day=0).status == 200
        m.scan(d, pk)
    # day 0: d1 and d3 both in window. At most three distinct slots exist (libz 2.0.0 breaks every worker), so
    # with four slots rule 4 requires every closing set, and d3's set joins d1's slots.
    p = api.plan(0, 4).json["plan"]
    assert m.check_plan(0, 4, p["upgrades"]) == [], p
    got = sorted((u["deployment_id"], u["package"], u["version"]) for u in p["upgrades"])
    assert got == sorted((d, pk, v) for d in ("d1", "d3") for pk, v in
                         (("api", "2.0.0"), ("libz", "1.0.1"), ("worker", "2.0.0"))), p


def random_req_fleet(api, rnd, eco):
    doc = std_doc()
    doc["deployments"] = [{"deployment_id": f"r{i:02d}", "team_id": "t1" if i % 2 else "t2",
                           "criticality": rnd.randint(1, 5),
                           "windows": sorted(rnd.sample(range(7), rnd.randint(2, 7)))} for i in range(8)]
    api.reset(doc)
    m = M.Model(doc["deployments"])
    chain = {"plain": ["1.0.0", "1.1.0", "1.2.0", "2.0.0", "2.1.0", "3.0.0"],
             "wren": ["1.0.0-rc.1", "1.0.0", "1.1.0", "2.0.0-alpha", "2.0.0", "3.0.0"],
             "heron": ["1.0", "1.1rc1", "1.1", "2.0", "2.0.post1", "3.0"],
             "crane": ["1.0-1", "1.1~rc1-1", "1.1-1", "2.0-1", "2.0-2", "3.0-1"]}[eco]
    names = [f"p{k}" for k in range(6)]
    rels = {}
    for n in names:
        idx = sorted(rnd.sample(range(len(chain)), rnd.randint(2, 4)))
        rels[n] = [chain[i] for i in idx]
    for n in names:
        for v in rels[n]:
            req = []
            for q in rnd.sample([x for x in names if x != n], rnd.choice([0, 0, 1, 1, 2])):
                qa = rels[q]
                lo = rnd.choice([None, *qa[:-1]])
                hi_opts = [x for x in qa if lo is None or M.older(eco, lo, x)] + [None]
                req.append(R(q, lo, rnd.choice(hi_opts)))
            rel(api, eco, n, v, req)
            m.release(n, v, eco, req)
    aid = 0
    for n in names:
        a, b = sorted(rnd.sample(range(len(rels[n])), 2))
        rng = [{"introduced": None if rnd.random() < 0.5 else rels[n][a], "fixed": rels[n][b]}]
        sev = rnd.randint(1, 100)
        assert api.advisory(f"A{aid}", n, rng, severity=sev, eco=eco).status == 201
        m.advisory(f"A{aid}", n, rng, sev, eco)
        aid += 1
    for d in doc["deployments"]:
        chosen = rnd.sample(names, rnd.randint(2, 5))
        entries = [(eco, n, rels[n][rnd.randrange(len(rels[n]) - 1)]) for n in chosen]
        assert api.scan(d["deployment_id"], entries, day=0).status == 200
        m.scan(d["deployment_id"], entries)
    return m, doc, names, rels


@pytest.mark.parametrize("seed,eco", [(3001, "plain"), (3002, "wren"), (3003, "heron"), (3004, "crane"),
                                      (3005, "wren"), (3006, "plain"), (3007, "heron"), (3008, "crane")])
def test_plan_rules_3_and_4_with_requirements_random(api, seed, eco):
    rnd = random.Random(seed)
    m, doc, names, rels = random_req_fleet(api, rnd, eco)
    day = 0
    for step in range(7):
        day += rnd.randint(1, 2)
        if rnd.random() < 0.3:
            n = rnd.choice(names)
            r = api.yank(n, rnd.choice(rels[n]), eco=eco, day=day)
            assert r.status in (200, 409), r
            if r.status == 200:
                m.yank(n, r.json["yank"]["version"], eco)
        slots = rnd.randint(1, 6)
        r = api.plan(day, slots)
        assert r.status == 201, r
        ups = r.json["plan"]["upgrades"]
        assert m.check_plan(day, slots, ups) == [], (seed, day, slots, m.check_plan(day, slots, ups)[:4], ups)
        # via of every exposure
        for e in api.all_exposures():
            k = M.key_of(e["ecosystem"], e["package"])
            assert e["via"] == m.via(e["deployment_id"], k), (seed, e, m.via(e["deployment_id"], k))
        # carry out the plan on some deployments
        moved = {}
        for u in ups:
            if rnd.random() < 0.7:
                moved.setdefault(u["deployment_id"], dict(m.deps[u["deployment_id"]]["runs"]))[
                    M.key_of(u["ecosystem"], u["package"])] = u["version"]
        for dep, runs in sorted(moved.items()):
            entries = [(M.split_key(k)[0], M.split_key(k)[1], v) for k, v in runs.items()]
            assert api.scan(dep, entries, day=day).status == 200
            m.scan(dep, entries)


# --- Reading the past ---------------------------------------------------------------------

@pytest.mark.parametrize("bad", [-1, "x", "1.5", "", "01x", 6, 100])
def test_asof_out_of_range_or_not_a_day_is_422(fleet, bad):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    err(fleet.exposures(as_of=bad), 422, "validation_failed")
    err(fleet.summary(as_of=bad), 422, "validation_failed")
    err(fleet.deployment("d1", as_of=bad), 422, "validation_failed")


def test_asof_highest_day_counts_only_accepted(fleet):
    assert fleet.release("libz", "1.0.0", day=5).status == 201
    err(fleet.release("libz", "1.0.0", day=9), 409, "already_released")
    err(fleet.summary(as_of=9), 422, "validation_failed")
    assert fleet.summary(as_of=5).status == 200
    assert fleet.summary(as_of=0).status == 200


def test_asof_bad_limit_still_422(fleet):
    err(fleet.exposures(as_of=0, limit=0), 422, "validation_failed")
    err(fleet.exposures(as_of=0, after="nope"), 422, "validation_failed")


def snapshot(api, deps):
    return {"ex": api.all_exposures(), "sum": api.summary().json,
            "deps": {d: api.deployment(d).json for d in deps}}


def timeline(api):
    """Play days 0..14, one or more accepted requests every day; snapshot the live state at each day's end."""
    deps = ["d1", "d2", "d3"]
    snaps = {}
    rel(api, "wren", "libz", "1.0.0")
    rel(api, "wren", "libz", "1.1.0")
    rel(api, "wren", "app", "1.0.0", [R("libz")])
    rel(api, "plain", "base", "1.0.0")
    assert api.scan("d1", [("wren", "libz", "1.0.0"), ("plain", "base", "1.0.0")], day=0).status == 200
    snaps[0] = snapshot(api, deps)
    script = {
        1: lambda: api.advisory("A1", "libz", [{"introduced": None, "fixed": "1.1.0"}], severity=95, likelihood=50,
                                eco="wren", day=1),
        2: lambda: api.scan("d3", [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0")], day=2),
        3: lambda: api.advisory("A2", "base", OPEN, severity=40, likelihood=10, day=3),
        4: lambda: api.change("d1", 4, criticality=5),
        5: lambda: api.exploited("A1", 5),
        6: lambda: api.scan("d2", [("plain", "base", "1.0.0")], day=6),
        7: lambda: api.release("app", "2.0.0", eco="wren", day=7),
        8: lambda: api.scan("d3", [("wren", "libz", "1.0.0"), ("wren", "app", "2.0.0")], day=8),
        9: lambda: api.change("d3", 9, windows=[1, 2]),
        10: lambda: api.scan("d1", [("plain", "base", "1.0.0")], day=10),
        11: lambda: api.plan(11, 3),
        12: lambda: api.advisory("A3", "app", OPEN, severity=75, likelihood=900, eco="wren", day=12),
        13: lambda: api.scan("d1", [("wren", "libz", "1.1.0"), ("plain", "base", "1.0.0")], day=13),
        14: lambda: api.freeze("d2", 15, 16, day=14),
    }
    for day in range(1, 15):
        r = script[day]()
        assert r.status in (200, 201), (day, r)
        if day in (3, 9):
            assert api.release("base", f"1.0.{day}", day=day).status == 201
        snaps[day] = snapshot(api, deps)
    return deps, snaps


def test_asof_shows_each_day_as_it_stood(fleet):
    deps, snaps = timeline(fleet)
    for day, s in snaps.items():
        assert fleet.all_exposures(as_of=day) == s["ex"], day
        assert fleet.summary(as_of=day).json == s["sum"], day
        for d in deps:
            g = fleet.deployment(d, as_of=day)
            assert g.status == 200 and g.json == s["deps"][d], (day, d, g, s["deps"][d])


def test_asof_other_query_parameters_apply(fleet):
    deps, snaps = timeline(fleet)
    for day in (2, 8, 13):
        want = snaps[day]["ex"]
        assert fleet.all_exposures(as_of=day, limit=1) == want, day
        assert fleet.all_exposures(as_of=day, deployment_id="d3") == [e for e in want if e["deployment_id"] == "d3"]
        assert fleet.all_exposures(as_of=day, ecosystem="wren") == [e for e in want if e["ecosystem"] == "wren"]
        r = fleet.exposures(token=T1, deployment_id="d1", as_of=day)
        assert r.status == 200 and r.json["exposures"] == [e for e in want if e["deployment_id"] == "d1"], r


def test_asof_overdue_and_exploited_by_that_day(fleet):
    deps, snaps = timeline(fleet)
    ex1 = {e["advisory_id"]: e for e in fleet.all_exposures(as_of=4) if e["deployment_id"] == "d1"}
    assert ex1["A1"]["exploited"] is False and ex1["A1"]["overdue"] is False
    ex = {(e["deployment_id"], e["advisory_id"]): e for e in fleet.all_exposures(as_of=9)}
    a1 = ex[("d1", "A1")]
    assert a1["exploited"] is True and a1["overdue"] is (9 > a1["fix_by"]), a1
    assert fleet.summary(as_of=9).json["day"] == 9


def test_asof_deployment_before_any_scan(fleet):
    assert fleet.release("libz", "1.0.0", day=0).status == 201
    assert fleet.scan("d2", [("libz", "1.0.0")], day=3).status == 200
    g = fleet.deployment("d2", as_of=2)
    assert g.status == 200, g
    d = g.json["deployment"]
    assert d["packages"] == [] and d["last_scan_day"] is None, d
    d = fleet.deployment("d2", as_of=3).json["deployment"]
    assert d["last_scan_day"] == 3 and len(d["packages"]) == 1, d


def test_asof_team_reads_own_deployment(fleet):
    assert fleet.release("libz", "1.0.0", day=0).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert fleet.deployment("d1", token=T1, as_of=0).status == 200
    err(fleet.deployment("d3", token=T1, as_of=0), 404, "not_found")


def test_asof_survives_export_and_import(fleet):
    deps, snaps = timeline(fleet)
    doc = fleet.get("/_test/export").json
    fleet.reset(std_doc())
    assert fleet.post("/_test/import", doc).status == 204
    for day in (0, 5, 9, 14):
        assert fleet.all_exposures(as_of=day) == snaps[day]["ex"], day
        assert fleet.summary(as_of=day).json == snaps[day]["sum"], day
        assert fleet.deployment("d3", as_of=day).json == snaps[day]["deps"]["d3"], day


# --- Upgrades: a stage-2 export ------------------------------------------------------------

S2 = os.environ.get("EXPOSURE_S2_BASE")


@pytest.mark.skipif(not S2, reason="needs a stage-2 service (EXPOSURE_S2_BASE)")
def test_upgrade_import_stage2_export(api):
    s2 = Api(S2)
    try:
        s2.reset(std_doc())
        k_rel = new_key()
        r_rel = s2.release("libz", "1.0", eco="heron", key=k_rel)
        assert r_rel.status == 201, r_rel
        assert s2.release("libz", "2.0", eco="heron", day=1).status == 201
        assert s2.release("app", "1.0.0", eco="wren", day=1).status == 201
        assert s2.release("base", "1.0.0", day=1).status == 201
        assert s2.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron", severity=95,
                           day=2).status == 201
        assert s2.advisory("A2", "base", OPEN, day=2).status == 201
        k_scan = new_key()
        r_scan = s2.scan("d1", [("heron", "libz", "1.0.0"), ("wren", "app", "1.0.0"), ("plain", "base", "1.0.0")],
                         day=3, key=k_scan)
        assert r_scan.status == 200, r_scan
        assert s2.scan("d3", [("heron", "libz", "1.0")], day=3).status == 200
        assert s2.yank("libz", "2.0", eco="heron", day=4).status == 200
        assert s2.freeze("d3", 6, 7, day=4).status == 201
        k_plan = new_key()
        r_plan = s2.plan(4, 2, key=k_plan)
        assert r_plan.status == 201, r_plan
        e2 = s2.all_exposures()
        sm2 = s2.summary().json
        dep2 = s2.deployment("d1").json
        exp = s2.get("/_test/export")
        assert exp.status == 200, exp
        doc = exp.json
    finally:
        s2.close()
    assert api.post("/_test/import", doc).status == 204
    assert api.deployment("d1").json == dep2
    assert api.all_exposures() == [{**e, "via": [e["package"]]} for e in e2]
    assert api.summary().json == sm2
    # completed responses are repeated exactly as they were
    again = api.release("libz", "1.0", eco="heron", key=k_rel)
    assert (again.status, again.text) == (r_rel.status, r_rel.text), (r_rel.text, again.text)
    again = api.scan("d1", [("heron", "libz", "1.0.0"), ("wren", "app", "1.0.0"), ("plain", "base", "1.0.0")],
                     day=3, key=k_scan)
    assert (again.status, again.text) == (r_scan.status, r_scan.text)
    again = api.plan(4, 2, key=k_plan)
    assert (again.status, again.text) == (r_plan.status, r_plan.text)
    # releases require nothing; the yank and the freeze still hold
    err(api.yank("libz", "2.0", eco="heron", day=4), 409, "already_yanked")
    assert api.plan(6, 5).json["plan"]["upgrades"] == []
    # as_of must be at least the highest day the document records
    for bad in (0, 3):
        err(api.summary(as_of=bad), 422, "validation_failed")
        err(api.exposures(as_of=bad), 422, "validation_failed")
        err(api.deployment("d1", as_of=bad), 422, "validation_failed")
    assert api.summary(as_of=4).json == sm2
    assert api.all_exposures(as_of=4) == api.all_exposures()
    # the quarter continues
    err(api.release("libz", "3.0", eco="heron", day=3), 409, "stale_time")
    r = api.release("libz", "3.0", eco="heron", day=6, requires=[R("zlib", None, None)])
    assert r.status == 201 and r.json["release"]["requires"] == [R("zlib", None, None)], r
    assert api.summary(as_of=5).status == 200
    err(api.summary(as_of=3), 422, "validation_failed")
