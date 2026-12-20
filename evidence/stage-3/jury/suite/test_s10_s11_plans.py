"""§10 plans (rules 3 and 4 of §1), §11 summary and weights."""
import random

import pytest

from conftest import FEED, OPS, SCAN, T1, err, std_doc
from model import Model, fix_by, in_any

OPEN = [{"introduced": None, "fixed": None}]


def test_s10_plan_201_shape(fleet):
    for v in ("1.0.0", "1.2.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=75).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=4).status == 200
    r = fleet.plan(7, 12)
    assert r.status == 201, r
    assert r.json == {"plan": {"day": 7, "slots": 12, "upgrades": [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz",
                                                                    "version": "1.2.0"}]}}, r


@pytest.mark.parametrize("slots", [0, 1000])
def test_s10_slots_bounds_accepted(fleet, slots):
    r = fleet.plan(0, slots)
    assert r.status == 201 and r.json == {"plan": {"day": 0, "slots": slots, "upgrades": []}}, r


@pytest.mark.parametrize("body", [{"day": 0, "slots": 1001}, {"day": 0, "slots": -1}, {"day": 0, "slots": "1"},
                                  {"day": 0}, {"slots": 1}, {"day": 0, "slots": 1.5}, {"day": 0, "slots": None}])
def test_s10_invalid_plan_is_422(fleet, body):
    err(fleet.post("/plans", body, token=OPS), 422, "validation_failed")


def test_s10_one_plan_per_day(fleet):
    assert fleet.plan(3, 1).status == 201
    err(fleet.plan(3, 5), 409, "already_planned")
    err(fleet.plan(3, 1), 409, "already_planned")
    assert fleet.plan(4, 1).status == 201


def test_s10_zero_slots_makes_no_upgrade(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert fleet.plan(0, 0).json["plan"]["upgrades"] == []


def test_s10_plan_changes_nothing_a_deployment_runs(fleet):
    for v in ("1.0.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    before_d, before_e = fleet.deployment("d1").json, fleet.all_exposures()
    assert len(fleet.plan(0, 5).json["plan"]["upgrades"]) == 1
    assert fleet.deployment("d1").json == before_d
    assert fleet.all_exposures() == before_e


def test_s10_upgrade_only_to_newer_released_version(fleet):
    for v in ("1.5.0", "2.0.0", "2.0.5", "2.1.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": "2.0.0", "fixed": "2.1.0"}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", "2.0.0")], day=0).status == 200
    p = fleet.plan(0, 1).json["plan"]
    assert len(p["upgrades"]) == 1, p
    u = p["upgrades"][0]
    assert u["deployment_id"] == "d1" and u["package"] == "libz" and u["version"] in ("2.0.5", "2.1.0"), p
    # 2.1.0 is the only version that closes the exposure; 1.5.0 is older and never allowed


def test_s10_rule4_fill_up_to_slots_when_closable(api):
    deps = [{"deployment_id": f"w{i}", "team_id": "t1", "criticality": 1 + i % 5, "windows": [0]} for i in range(6)]
    api.reset(std_doc(extra_deployments=deps))
    for v in ("1.0.0", "2.0.0"):
        assert api.release("libz", v).status == 201
    assert api.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=50).status == 201
    for d in deps:
        assert api.scan(d["deployment_id"], [("libz", "1.0.0")], day=0).status == 200
    p = api.plan(0, 4).json["plan"]
    assert len(p["upgrades"]) == 4, p
    assert len({u["deployment_id"] for u in p["upgrades"]}) == 4, p
    p = api.plan(7, 100).json["plan"]
    assert len(p["upgrades"]) >= 6, p
    assert {u["deployment_id"] for u in p["upgrades"] if u["version"] == "2.0.0"} >= {d["deployment_id"] for d in deps}


def test_s10_one_upgrade_per_deployment_and_package(fleet):
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": "1.1.0"}], severity=95).status == 201
    assert fleet.advisory("A2", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    p = fleet.plan(0, 10).json["plan"]
    assert len(p["upgrades"]) == 1 and p["upgrades"][0]["deployment_id"] == "d1", p


def test_s10_only_packages_the_deployment_runs(fleet):
    for p in ("liba", "libb"):
        for v in ("1.0.0", "2.0.0"):
            assert fleet.release(p, v).status == 201
    assert fleet.advisory("A1", "liba", [{"introduced": None, "fixed": "2.0.0"}]).status == 201
    assert fleet.scan("d1", [("liba", "1.0.0")], day=0).status == 200
    assert fleet.scan("d3", [("libb", "1.0.0")], day=0).status == 200
    p = fleet.plan(0, 10).json["plan"]
    m = Model(std_doc()["deployments"])
    for pk in ("liba", "libb"):
        for v in ("1.0.0", "2.0.0"):
            m.release(pk, v)
    m.advisory("A1", "liba", [{"introduced": None, "fixed": "2.0.0"}], 50)
    m.scan("d1", [("liba", "1.0.0")])
    m.scan("d3", [("libb", "1.0.0")])
    assert m.check_plan(0, 10, p["upgrades"]) == [], p
    assert {"deployment_id": "d1", "ecosystem": "plain", "package": "liba", "version": "2.0.0"} in p["upgrades"], p


def test_s10_no_closing_version_means_no_obligation(fleet):
    for v in ("1.0.0", "1.1.0"):
        assert fleet.release("libz", v).status == 201
    assert fleet.advisory("A1", "libz", [{"introduced": None, "fixed": None}], severity=95).status == 201
    assert fleet.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    p = fleet.plan(0, 5).json["plan"]
    m = Model(std_doc()["deployments"])
    m.release("libz", "1.0.0"); m.release("libz", "1.1.0")
    m.advisory("A1", "libz", [{"introduced": None, "fixed": None}], 95)
    m.scan("d1", [("libz", "1.0.0")])
    assert m.check_plan(0, 5, p["upgrades"]) == [], p


def _random_world(api, seed, n_dep=40, n_pkg=10, n_adv=40, max_ver=8):
    rnd = random.Random(seed)
    deps = [{"deployment_id": f"r{i:03d}", "team_id": rnd.choice(["t1", "t2"]), "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(1, 3)))} for i in range(n_dep)]
    doc = std_doc()
    doc["deployments"] = deps
    api.reset(doc)
    m = Model(deps)
    vers = {}
    for p in range(n_pkg):
        name = f"pkg{p}"
        vs = sorted({(rnd.randint(0, 3), rnd.randint(0, 12), rnd.randint(0, 3)) for _ in range(max_ver)})
        vers[name] = [".".join(map(str, v)) for v in vs]
        for v in vers[name]:
            assert api.release(name, v).status == 201
            m.release(name, v)
    for a in range(n_adv):
        p = f"pkg{rnd.randrange(n_pkg)}"
        vs = vers[p]
        ranges = []
        for _ in range(rnd.randint(1, 3)):
            i = rnd.randrange(len(vs))
            j = rnd.randrange(i + 1, len(vs) + 1)
            ranges.append({"introduced": None if (i == 0 and rnd.random() < 0.5) else vs[i],
                           "fixed": vs[j] if j < len(vs) else None})
        sev = rnd.randint(0, 100)
        assert api.advisory(f"ADV-{a:03d}", p, ranges, severity=sev, likelihood=rnd.randint(0, 1000)).status == 201
        m.advisory(f"ADV-{a:03d}", p, ranges, sev)
    for d in deps:
        pk = rnd.sample(sorted(vers), rnd.randint(1, 5))
        run = [(p, rnd.choice(vers[p][:max(1, len(vers[p]) - 1)])) for p in pk]
        assert api.scan(d["deployment_id"], run, day=0).status == 200
        m.scan(d["deployment_id"], run)
    return m, rnd


@pytest.mark.parametrize("seed", [1101, 2202, 3303, 4404, 5505, 6606])
def test_s10_rules_3_and_4_on_random_fleets(api, seed):
    m, rnd = _random_world(api, seed)
    for day in range(0, 7):
        slots = rnd.choice([0, 1, 2, 3, 5, 8, 13, 40, 1000])
        r = api.plan(day, slots)
        assert r.status == 201, r
        p = r.json["plan"]
        assert p["day"] == day and p["slots"] == slots
        bad = m.check_plan(day, slots, p["upgrades"])
        assert bad == [], (seed, day, slots, bad[:5])
        assert len(p["upgrades"]) >= min(slots, len(m.closable_pairs(day)))


def test_s10_exposure_list_matches_model_on_random_fleet(api):
    m, _ = _random_world(api, 7707)
    got = sorted((e["deployment_id"], e["advisory_id"]) for e in api.all_exposures())
    assert got == sorted(m.open_exposures())
    for e in api.all_exposures():
        a = m.adv[e["advisory_id"]]
        assert e["package"] == a["package"]
        assert e["version"] == m.deps[e["deployment_id"]]["runs"][a["package"]]
        assert e["opened_day"] == 0 and e["fix_by"] == fix_by(0, a["severity"])


# --- §11 summary ------------------------------------------------------------------------

def test_s11_summary_empty_after_reset(fleet):
    r = fleet.summary()
    assert r.status == 200 and r.json == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0,
                                          "risk": 0}, r


def test_s11_summary_risk_weights(fleet):
    assert fleet.release("libz", "1.0.0").status == 201
    assert fleet.release("libq", "1.0.0").status == 201
    assert fleet.advisory("A1", "libz", OPEN, severity=75, day=0).status == 201     # fix_by 2+30
    assert fleet.advisory("A2", "libq", OPEN, severity=95, day=0).status == 201     # fix_by 2+7
    assert fleet.scan("d1", [("libz", "1.0.0"), ("libq", "1.0.0")], day=2).status == 200   # crit 3
    assert fleet.scan("d2", [("libz", "1.0.0")], day=2).status == 200                      # crit 1
    s = fleet.summary().json
    assert s == {"day": 2, "open_exposures": 3, "overdue": 0, "exploited_open": 0,
                 "risk": 3 * 75 + 3 * 95 + 1 * 75}, s
    assert fleet.exploited("A1", 5).status == 200
    s = fleet.summary().json
    assert s == {"day": 5, "open_exposures": 3, "overdue": 0, "exploited_open": 2,
                 "risk": 3 * 75 * 10 + 3 * 95 + 1 * 75 * 10}, s
    assert fleet.release("x", "1.0.0", day=10).status == 201     # A2 on d1 overdue (fix_by 9)
    s = fleet.summary().json
    assert s == {"day": 10, "open_exposures": 3, "overdue": 1, "exploited_open": 2,
                 "risk": 3 * 75 * 10 + 3 * 95 * 5 + 1 * 75 * 10}, s
    assert fleet.change("d1", 11, criticality=5).status == 200
    s = fleet.summary().json
    assert s["risk"] == 5 * 75 * 10 + 5 * 95 * 5 + 1 * 75 * 10, s
    assert fleet.release("x", "1.0.1", day=33).status == 201     # A1 overdue too (fix_by 32)
    s = fleet.summary().json
    assert s == {"day": 33, "open_exposures": 3, "overdue": 3, "exploited_open": 2,
                 "risk": 5 * 75 * 50 + 5 * 95 * 5 + 1 * 75 * 50}, s
    assert fleet.scan("d1", [], day=33).status == 200
    s = fleet.summary().json
    assert s == {"day": 33, "open_exposures": 1, "overdue": 1, "exploited_open": 1, "risk": 75 * 50}, s


def test_s11_summary_ops_only(fleet):
    for t in (FEED, SCAN, T1):
        err(fleet.summary(token=t), 403, "forbidden")
