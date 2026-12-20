"""Stage 4: amendments and withdrawals, exploits found late, exposures over time, late scans, reading what
was known, accepted risk, and the stage-3 export. Every test reads whole records (stage-4 shapes)."""
from __future__ import annotations

import os

import pytest

from conftest import FEED, OPS, SCAN, T1, T2, Api, err, new_key, std_doc

OPEN = [{"introduced": None, "fixed": None}]


def FIX(opened, sev):
    """§9 / stage-4 rule 5: opened_day plus the days for the severity on the day read."""
    return opened + (7 if sev >= 90 else 30 if sev >= 70 else 90 if sev >= 40 else 180)


def X(dep, aid, ver, opened, sev, pkg="libz", exploited=False, overdue=False, accepted=None, via=None, eco="plain"):
    return {"deployment_id": dep, "advisory_id": aid, "ecosystem": eco, "package": pkg, "version": ver,
            "opened_day": opened, "fix_by": FIX(opened, sev), "exploited": exploited, "overdue": overdue,
            "via": via if via is not None else [pkg], "accepted_until": accepted}


def ADV(aid, ranges, sev, pub, pkg="libz", lik=100, expl=None, amended=None, withdrawn=None, eco="plain"):
    return {"advisory_id": aid, "ecosystem": eco, "package": pkg, "ranges": ranges, "severity": sev,
            "likelihood": lik, "published_day": pub, "exploited_day": expl, "amended_day": amended,
            "withdrawn_day": withdrawn}


def SUM(day, open_, overdue, exploited, risk):
    return {"day": day, "open_exposures": open_, "overdue": overdue, "exploited_open": exploited, "risk": risk}


def tick(f, day):
    """Raise the highest accepted day to `day` with a release that touches nothing else."""
    r = f.release("tick", f"{day}.0.0", day=day)
    assert r.status == 201, r


def adv_get(f, aid):
    g = f.get(f"/advisories/{aid}", token=OPS)
    assert g.status == 200, g
    return g.json


# --- Amendments and withdrawals ---------------------------------------------------------------

def test_amend_record_shows_new_values_and_amended_day(f4):
    r0 = f4.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], severity=75, likelihood=120, day=3)
    assert r0.status == 201 and r0.json == {"advisory": ADV("A1", [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                                                                 75, 3, lik=120)}, r0
    new = [{"introduced": "1.0.0", "fixed": "1.3.0"}]
    r = f4.amend("A1", 12, ranges=new, severity=85)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", new, 85, 3, lik=120, amended=12)}, r
    assert adv_get(f4, "A1") == r.json


def test_amend_severity_only_keeps_ranges(f4):
    rg = [{"introduced": None, "fixed": "2.0.0"}]
    assert f4.advisory("A1", "libz", rg, severity=40, day=1).status == 201
    r = f4.amend("A1", 2, severity=91)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", rg, 91, 1, amended=2)}, r
    r = f4.amend("A1", 5, ranges=OPEN)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", OPEN, 91, 1, amended=5)}, r
    assert adv_get(f4, "A1") == r.json


BAD_AMEND = [
    {"day": 5},
    {"severity": 50},
    {"day": 5, "severity": 101},
    {"day": 5, "severity": -1},
    {"day": 5, "severity": "50"},
    {"day": 5, "severity": 50.5},
    {"day": 5, "ranges": []},
    {"day": 5, "ranges": [{"introduced": None, "fixed": None}] * 11},
    {"day": 5, "ranges": [{"introduced": "1.2.0", "fixed": "1.0.0"}]},
    {"day": 5, "ranges": [{"introduced": "1.0", "fixed": None}]},
    {"day": 5, "ranges": [{"introduced": None}]},
    {"day": 5, "ranges": [{"introduced": None, "fixed": None, "extra": 1}]},
    {"day": 5, "ranges": "1.0.0"},
    {"day": 5, "severity": 50, "likelihood": 10},
    {"day": 5, "severity": 50, "package": "libz"},
    {"day": -1, "severity": 50},
    {"day": "5", "severity": 50},
    {"day": 5, "severity": None},                                     # v3: R4-1 null is 422
    {"day": 5, "ranges": None},
    {"day": 5, "severity": 50, "ranges": None},
    {"day": 5, "severity": 50, "ecosystem": "plain"},
]


@pytest.mark.parametrize("body", BAD_AMEND, ids=[str(i) for i in range(len(BAD_AMEND))])
def test_amend_invalid_body_is_422_and_changes_nothing(f4, body):
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=1).status == 201
    before = adv_get(f4, "A1")
    err(f4.post("/advisories/A1/amendments", body, token=FEED), 422, "validation_failed")
    assert adv_get(f4, "A1") == before


def test_amend_and_withdraw_unknown_advisory_404(f4):
    err(f4.amend("nope", 1, severity=5), 404, "not_found")
    err(f4.withdraw("nope", 1), 404, "not_found")


@pytest.mark.parametrize("token,status", [(SCAN, 403), (OPS, 403), (T1, 403), (None, 401), ("bogus", 401)])
def test_amend_and_withdraw_are_feed_only(f4, token, status):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    code = "forbidden" if status == 403 else "unauthenticated"
    err(f4.amend("A1", 2, severity=5, token=token), status, code)
    err(f4.withdraw("A1", 2, token=token), status, code)
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 1)


def test_amend_and_withdraw_need_idempotency_key(f4):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    err(f4.amend("A1", 2, severity=5, key=False), 422, "validation_failed")
    err(f4.withdraw("A1", 2, key=False), 422, "validation_failed")
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 1)


def test_amend_repeat_returns_first_response(f4):
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=1).status == 201
    k = new_key()
    r1 = f4.amend("A1", 3, severity=60, key=k)
    assert r1.status == 200, r1
    assert f4.amend("A1", 4, severity=70).status == 200
    r2 = f4.amend("A1", 3, severity=60, key=k)
    assert (r2.status, r2.json) == (r1.status, r1.json)
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 70, 1, amended=4)
    err(f4.amend("A1", 3, severity=61, key=k), 409, "idempotency_key_reuse")
    kw = new_key()
    w1 = f4.withdraw("A1", 5, key=kw)
    assert w1.status == 200 and w1.json == {"advisory": ADV("A1", OPEN, 70, 1, amended=4, withdrawn=5)}, w1
    w2 = f4.withdraw("A1", 5, key=kw)
    assert (w2.status, w2.json) == (w1.status, w1.json)
    err(f4.withdraw("A1", 6, key=kw), 409, "idempotency_key_reuse")


def test_amend_and_withdraw_keep_stale_time(f4):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    tick(f4, 10)
    err(f4.amend("A1", 9, severity=5), 409, "stale_time")
    err(f4.withdraw("A1", 9), 409, "stale_time")
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 1)


def test_withdrawal_record(f4):
    rg = [{"introduced": "1.0.0", "fixed": "1.3.0"}]
    assert f4.advisory("A1", "libz", rg, severity=85, day=2).status == 201
    r = f4.withdraw("A1", 14)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", rg, 85, 2, withdrawn=14)}, r
    assert adv_get(f4, "A1") == r.json


BAD_WITHDRAW = [{}, {"day": -1}, {"day": "5"}, {"day": 5, "severity": 1}, {"day": 5, "x": 1}, {"day": None}]


@pytest.mark.parametrize("body", BAD_WITHDRAW, ids=[str(i) for i in range(len(BAD_WITHDRAW))])
def test_withdrawal_invalid_body_is_422(f4, body):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    err(f4.post("/advisories/A1/withdrawal", body, token=FEED), 422, "validation_failed")
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 1)


def test_withdrawn_advisory_refuses_amend_withdraw_and_flag(f4):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    assert f4.withdraw("A1", 2).status == 200
    err(f4.amend("A1", 3, severity=5), 409, "withdrawn")
    err(f4.amend("A1", 3, ranges=[{"introduced": "1.0.0", "fixed": None}]), 409, "withdrawn")
    err(f4.withdraw("A1", 3), 409, "withdrawn")
    err(f4.exploited("A1", 3), 409, "withdrawn")
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 1, withdrawn=2)


def test_withdrawn_order_body_and_stale_time_first(f4):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    assert f4.withdraw("A1", 5).status == 200
    err(f4.post("/advisories/A1/amendments", {"day": 6}, token=FEED), 422, "validation_failed")
    err(f4.amend("A1", 4, severity=5), 409, "stale_time")
    err(f4.withdraw("A1", 4), 409, "stale_time")
    err(f4.exploited("A1", 4), 409, "stale_time")


def test_amended_ranges_close_and_open_exposures(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.release("libz", "1.2.0", day=0).status == 201
    assert f4.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert f4.scan("d2", [("libz", "1.2.0")], day=1).status == 200
    assert f4.advisory("A1", "libz", [{"introduced": None, "fixed": "1.2.0"}], severity=50, day=2).status == 201
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 2, 50)]
    assert f4.amend("A1", 6, ranges=[{"introduced": "1.2.0", "fixed": None}]).status == 200
    assert f4.all_exposures() == [X("d2", "A1", "1.2.0", 6, 50)]
    assert f4.all_exposures(as_of=5) == [X("d1", "A1", "1.0.0", 2, 50)]
    assert f4.all_exposures(as_of=6) == [X("d2", "A1", "1.2.0", 6, 50)]
    # covering d1 again is a new exposure; d2's continues
    assert f4.amend("A1", 8, ranges=OPEN).status == 200
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 8, 50), X("d2", "A1", "1.2.0", 6, 50)]
    assert f4.summary().json == SUM(8, 2, 0, 0, 3 * 50 + 1 * 50)


def test_amended_severity_moves_fix_by_on_the_day_read(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=1).status == 201
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 1, 50)]
    assert f4.amend("A1", 4, severity=95).status == 200
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 1, 95)]      # fix_by 8, opened_day unchanged
    tick(f4, 9)
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 1, 95, overdue=True)]
    assert f4.summary().json == SUM(9, 1, 1, 0, 3 * 95 * 5)
    # the past keeps the severity it had then
    assert f4.all_exposures(as_of=3) == [X("d1", "A1", "1.0.0", 1, 50)]
    assert f4.summary(as_of=3).json == SUM(3, 1, 0, 0, 3 * 50)
    assert f4.all_exposures(as_of=4) == [X("d1", "A1", "1.0.0", 1, 95)]
    assert f4.summary(as_of=4).json == SUM(4, 1, 0, 0, 3 * 95)


def test_withdrawal_exposes_nothing_from_then_on(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert f4.advisory("A1", "libz", OPEN, severity=75, day=2).status == 201
    assert f4.withdraw("A1", 5).status == 200
    assert f4.all_exposures() == []
    assert f4.summary().json == SUM(5, 0, 0, 0, 0)
    assert f4.all_exposures(as_of=4) == [X("d1", "A1", "1.0.0", 2, 75)]
    assert f4.summary(as_of=4).json == SUM(4, 1, 0, 0, 3 * 75)
    assert f4.all_exposures(as_of=5) == []
    assert f4.scan("d2", [("libz", "1.0.0")], day=6).status == 200
    assert f4.all_exposures() == []


# --- Exploits found late ------------------------------------------------------------------------

def test_since_sets_exploited_day(f4):
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=3).status == 201
    tick(f4, 29)
    r = f4.exploited("A1", 30, since=24)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", OPEN, 50, 3, expl=24)}, r
    assert adv_get(f4, "A1") == r.json


@pytest.mark.parametrize("since", [0, 7])
def test_since_bounds_inclusive(f4, since):
    assert f4.advisory("A1", "libz", OPEN, day=0).status == 201
    r = f4.exploited("A1", 7, since=since)
    assert r.status == 200 and r.json["advisory"]["exploited_day"] == since, r


@pytest.mark.parametrize("since", [-1, 8, "3", 2.5, True, [3], None])
def test_since_out_of_range_is_422(f4, since):
    assert f4.advisory("A1", "libz", OPEN, day=0).status == 201
    err(f4.post("/advisories/A1/exploited", {"day": 7, "since": since}, token=FEED), 422, "validation_failed")
    assert adv_get(f4, "A1")["advisory"]["exploited_day"] is None


def test_since_before_publication_is_409(f4):
    assert f4.advisory("A1", "libz", OPEN, day=5).status == 201
    err(f4.exploited("A1", 9, since=4), 409, "before_publication")
    assert adv_get(f4, "A1")["advisory"]["exploited_day"] is None
    r = f4.exploited("A1", 9, since=5)
    assert r.status == 200 and r.json["advisory"]["exploited_day"] == 5, r
    err(f4.exploited("A1", 9, since=6), 409, "already_exploited")


def test_since_counts_from_that_day_as_known_now(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=3).status == 201
    tick(f4, 25)
    assert f4.exploited("A1", 30, since=24).status == 200
    assert f4.summary(as_of=23).json == SUM(23, 1, 0, 0, 150)
    assert f4.summary(as_of=24).json == SUM(24, 1, 0, 1, 1500)
    assert f4.all_exposures(as_of=23) == [X("d1", "A1", "1.0.0", 3, 50)]
    assert f4.all_exposures(as_of=24) == [X("d1", "A1", "1.0.0", 3, 50, exploited=True)]
    # what was known at the end of day 25 (and 29): not yet flagged
    for k in (25, 29):
        assert f4.summary(as_of=25, known=k).json == SUM(25, 1, 0, 0, 150), k
        assert f4.all_exposures(as_of=25, known=k) == [X("d1", "A1", "1.0.0", 3, 50)], k
    assert f4.summary(as_of=25, known=30).json == SUM(25, 1, 0, 1, 1500)


# --- Late scans -----------------------------------------------------------------------------------

def base_libz(f):
    assert f.release("libz", "1.0.0", day=0).status == 201
    assert f.release("libz", "2.0.0", day=0).status == 201
    assert f.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=50, day=0).status == 201


def test_late_scan_up_to_14_days_lower(f4):
    base_libz(f4)
    tick(f4, 20)
    assert f4.scan("d1", [("libz", "1.0.0")], day=6).status == 200
    err(f4.scan("d2", [("libz", "1.0.0")], day=5), 409, "stale_time")
    err(f4.scan("d1", [("libz", "2.0.0")], day=5), 409, "stale_time")
    assert f4.deployment("d2").json["deployment"]["last_scan_day"] is None
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 6, 50)]


@pytest.mark.parametrize("kind", ["release", "advisory", "exploited", "amend", "withdraw", "change", "plan",
                                  "tokens", "acceptance"])
def test_late_requests_other_than_scans_keep_stale_time(f4, kind):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    tick(f4, 10)
    r = {"release": lambda: f4.release("libz", "3.0.0", day=9),
         "advisory": lambda: f4.advisory("A2", "libz", OPEN, day=9),
         "exploited": lambda: f4.exploited("A1", 9),
         "amend": lambda: f4.amend("A1", 9, severity=5),
         "withdraw": lambda: f4.withdraw("A1", 9),
         "change": lambda: f4.change("d1", 9, criticality=5),
         "plan": lambda: f4.plan(9, 1),
         "tokens": lambda: f4.post("/tokens", {"team_id": "t1", "token": "brand-new", "day": 9}, token=OPS),
         "acceptance": lambda: f4.accept("d1", "A1", 20, 9)}[kind]()
    err(r, 409, "stale_time")
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 0, 50)]
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", [{"introduced": None, "fixed": "2.0.0"}], 50, 0)


def test_late_scan_more_than_14_lower_is_stale_and_changes_nothing(f4):
    """Stage-4 version of the carried 'every state change is checked for stale_time' for scans."""
    base_libz(f4)
    assert f4.scan("d1", [("libz", "2.0.0")], day=0).status == 200
    tick(f4, 15)
    err(f4.scan("d1", [("libz", "1.0.0")], day=0), 409, "stale_time")
    assert f4.all_exposures() == []
    assert f4.all_exposures(as_of=0) == []
    d = f4.deployment("d1").json["deployment"]
    assert d["packages"] == [{"ecosystem": "plain", "package": "libz", "version": "2.0.0"}] and d["last_scan_day"] == 0, d


def test_late_scan_order_stale_time_before_state(f4):
    """Stage-4 version of the carried §4 order test: stale_time is checked before the release is known."""
    assert f4.release("libz", "1.0.0", day=0).status == 201
    tick(f4, 20)
    err(f4.scan("d1", [("libz", "9.9.9")], day=5), 409, "stale_time")
    err(f4.scan("d1", [("libz", "9.9.9")], day=6), 409, "unknown_release")
    err(f4.scan("nope", [("libz", "1.0.0")], day=5), 404, "not_found")
    err(f4.post("/deployments/d1/scans", {"day": 5, "packages": "x"}, token=SCAN), 422, "validation_failed")


def test_late_scan_backdates_opened_day(f4):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "1.0.0")], day=10).status == 200
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 10, 50)]
    tick(f4, 20)
    r = f4.scan("d1", [("libz", "1.0.0")], day=7)
    assert r.status == 200 and r.json["deployment"]["deployment_id"] == "d1", r
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 7, 50)]
    d = f4.deployment("d1").json["deployment"]
    assert d["last_scan_day"] == 10 and d["packages"] == [{"ecosystem": "plain", "package": "libz",
                                                          "version": "1.0.0"}], d
    assert f4.all_exposures(as_of=8) == [X("d1", "A1", "1.0.0", 7, 50)]
    assert f4.all_exposures(as_of=6) == []
    d8 = f4.deployment("d1", as_of=8).json["deployment"]
    assert d8["last_scan_day"] == 7 and d8["packages"] == d["packages"], d8


def test_late_scan_that_is_the_latest_changes_now(f4):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "1.0.0")], day=10).status == 200
    tick(f4, 20)
    assert f4.scan("d1", [("libz", "2.0.0")], day=12).status == 200
    assert f4.all_exposures() == []
    d = f4.deployment("d1").json["deployment"]
    assert d["last_scan_day"] == 12 and d["packages"] == [{"ecosystem": "plain", "package": "libz",
                                                          "version": "2.0.0"}], d
    assert f4.all_exposures(as_of=11) == [X("d1", "A1", "1.0.0", 10, 50)]
    assert f4.all_exposures(as_of=12) == []
    assert f4.summary().json == SUM(20, 0, 0, 0, 0)


def test_late_scan_changes_only_until_the_later_scan(f4):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "1.0.0")], day=10).status == 200
    assert f4.scan("d1", [("libz", "1.0.0")], day=18).status == 200
    tick(f4, 20)
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 10, 50)]
    assert f4.scan("d1", [("libz", "2.0.0")], day=12).status == 200
    # the exposure closed on day 12; the one that holds now opened with the day-18 scan
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 18, 50)]
    assert f4.all_exposures(as_of=11) == [X("d1", "A1", "1.0.0", 10, 50)]
    assert f4.all_exposures(as_of=15) == []
    d = f4.deployment("d1").json["deployment"]
    assert d["last_scan_day"] == 18 and d["packages"][0]["version"] == "1.0.0", d
    d15 = f4.deployment("d1", as_of=15).json["deployment"]
    assert d15["last_scan_day"] == 12 and d15["packages"][0]["version"] == "2.0.0", d15


def test_late_scan_same_day_follows_acceptance_order(f4):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "1.0.0")], day=10).status == 200
    tick(f4, 20)
    assert f4.scan("d1", [("libz", "2.0.0")], day=10).status == 200
    assert f4.all_exposures() == []
    assert f4.all_exposures(as_of=10) == []
    d = f4.deployment("d1").json["deployment"]
    assert d["last_scan_day"] == 10 and d["packages"][0]["version"] == "2.0.0", d


def test_late_scan_before_publication_opens_at_publication(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    tick(f4, 4)
    assert f4.advisory("A1", "libz", OPEN, severity=95, day=8).status == 201
    tick(f4, 16)
    assert f4.scan("d1", [("libz", "1.0.0")], day=3).status == 200
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 8, 95, overdue=True)]
    assert f4.all_exposures(as_of=7) == []
    assert f4.summary().json == SUM(16, 1, 1, 0, 3 * 95 * 5)


def test_late_scan_respects_withdrawal(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=2).status == 201
    assert f4.withdraw("A1", 6).status == 200
    tick(f4, 10)
    assert f4.scan("d1", [("libz", "1.0.0")], day=1).status == 200
    assert f4.all_exposures() == []
    assert f4.all_exposures(as_of=3) == [X("d1", "A1", "1.0.0", 2, 50)]
    assert f4.all_exposures(as_of=6) == []


# --- Reading what was known ----------------------------------------------------------------------

@pytest.mark.parametrize("params", [
    {"known": 5}, {"as_of": 10, "known": 9}, {"as_of": 10, "known": 21}, {"as_of": 10, "known": "x"},
    {"as_of": 10, "known": "-1"}, {"as_of": 10, "known": "1.5"}, {"as_of": 10, "known": ""},
    {"as_of": 21, "known": 21}, {"as_of": "x", "known": 12},
])
def test_known_out_of_range_is_422(f4, params):
    tick(f4, 20)
    err(f4.exposures(**params), 422, "validation_failed")
    err(f4.get("/summary", token=OPS, params=params), 422, "validation_failed")


def test_known_bounds_inclusive(f4):
    tick(f4, 20)
    for a, k in ((10, 10), (10, 20), (0, 0), (20, 20)):
        assert f4.exposures(as_of=a, known=k).status == 200, (a, k)
        assert f4.summary(as_of=a, known=k).json == SUM(a, 0, 0, 0, 0), (a, k)


def test_known_hides_what_was_accepted_later(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.advisory("A1", "libz", OPEN, severity=50, day=0).status == 201
    tick(f4, 12)
    assert f4.scan("d1", [("libz", "1.0.0")], day=5).status == 200       # accepted while the highest day is 12
    tick(f4, 20)
    assert f4.scan("d2", [("libz", "1.0.0")], day=8).status == 200       # accepted while the highest day is 20
    both = [X("d1", "A1", "1.0.0", 5, 50), X("d2", "A1", "1.0.0", 8, 50)]
    assert f4.all_exposures(as_of=9) == both
    assert f4.all_exposures(as_of=9, known=9) == []
    assert f4.all_exposures(as_of=9, known=11) == []
    assert f4.all_exposures(as_of=9, known=12) == both[:1]
    assert f4.all_exposures(as_of=9, known=19) == both[:1]
    assert f4.all_exposures(as_of=9, known=20) == both
    assert f4.summary(as_of=9, known=12).json == SUM(9, 1, 0, 0, 150)
    assert f4.summary(as_of=9, known=20).json == SUM(9, 2, 0, 0, 200)
    # other parameters still apply
    assert f4.all_exposures(as_of=9, known=20, deployment_id="d2") == both[1:]
    r = f4.exposures(as_of=9, known=20, limit=1)
    assert r.status == 200 and r.json == {"exposures": both[:1], "has_more": True}, r
    assert f4.all_exposures(as_of=9, known=20, token=T1) == both
    assert f4.all_exposures(as_of=9, known=20, token=T2) == []


def timeline(f):
    """Days 0..15 with late scans, amendments, a late exploit, acceptances and a withdrawal. Reads, at the
    end of each day k, the past (as_of a <= k) as it was known then. Returns {(a, k): (exposures, summary)}."""
    seen = {}
    rel = [("libz", "1.0.0"), ("libz", "1.1.0"), ("libz", "2.0.0"), ("libq", "1.0.0"), ("libq", "2.0.0")]
    script = {
        0: [*[(lambda p=p, v=v: f.release(p, v, day=0)) for p, v in rel],
            lambda: f.scan("d1", [("libz", "1.0.0"), ("libq", "1.0.0")], day=0),
            lambda: f.scan("d3", [("libz", "1.1.0")], day=0)],
        1: [lambda: f.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=60, day=1)],
        2: [lambda: f.advisory("A2", "libq", [{"introduced": None, "fixed": "2.0.0"}], severity=80, day=2),
            lambda: f.scan("d2", [("libq", "1.0.0")], day=2)],
        3: [lambda: f.accept("d1", "A1", 6, 3)],
        4: [lambda: f.amend("A1", 4, severity=92)],
        5: [lambda: f.scan("d2", [("libz", "1.0.0")], day=1)],
        6: [lambda: f.exploited("A2", 6, since=3)],
        7: [lambda: f.scan("d1", [("libz", "2.0.0"), ("libq", "1.0.0")], day=7)],
        8: [lambda: f.scan("d3", [("libz", "2.0.0")], day=2)],
        9: [lambda: f.amend("A2", 9, ranges=[{"introduced": "1.0.0", "fixed": "1.5.0"}])],
        10: [lambda: f.withdraw("A1", 10)],
        11: [lambda: f.scan("d1", [("libz", "1.0.0"), ("libq", "2.0.0")], day=4)],
        12: [lambda: f.advisory("A3", "libz", OPEN, severity=30, day=12),
             lambda: f.accept("d3", "A3", 30, 12)],
        13: [lambda: f.scan("d2", [], day=13)],
        14: [lambda: f.change("d1", 14, criticality=5)],
        15: [lambda: f.scan("d1", [("libz", "1.1.0"), ("libq", "1.0.0")], day=1)],
    }
    for k in range(16):
        if k:
            tick(f, k)
        for step in script[k]:
            r = step()
            assert r.status in (200, 201), (k, r)
        for a in sorted({0, max(0, k - 3), k}):
            seen[(a, k)] = (f.all_exposures(as_of=a), f.summary(as_of=a).json)
    return seen


def test_known_shows_the_past_as_it_was_read_then(f4):
    seen = timeline(f4)
    for (a, k), (ex, sm) in seen.items():
        assert f4.all_exposures(as_of=a, known=k) == ex, (a, k)
        assert f4.summary(as_of=a, known=k).json == sm, (a, k)
    # known = the highest day is the past as known now
    for a in (0, 3, 9, 15):
        assert f4.all_exposures(as_of=a, known=15) == f4.all_exposures(as_of=a), a
        assert f4.summary(as_of=a, known=15).json == f4.summary(as_of=a).json, a


def test_timeline_now_and_past_as_known_now(f4):
    seen = timeline(f4)
    # what was read at the end of day 3
    assert seen[(3, 3)][0] == [X("d1", "A1", "1.0.0", 1, 60, accepted=6), X("d1", "A2", "1.0.0", 2, 80, pkg="libq"),
                               X("d2", "A2", "1.0.0", 2, 80, pkg="libq", via=["libq"]),
                               X("d3", "A1", "1.1.0", 1, 60)]
    assert seen[(3, 3)][1] == SUM(3, 4, 0, 0, 0 + 3 * 80 + 1 * 80 + 5 * 60)
    # day 3 as known now: d1 ran libz 1.1.0 from day 1, d3 moved off libz 1.x on day 2, A2 exploited since 3
    assert f4.all_exposures(as_of=3) == [X("d1", "A1", "1.1.0", 1, 60, accepted=6),
                                         X("d1", "A2", "1.0.0", 2, 80, pkg="libq", exploited=True),
                                         X("d2", "A2", "1.0.0", 2, 80, pkg="libq", exploited=True)]
    assert f4.summary(as_of=3).json == SUM(3, 3, 0, 2, 0 + 3 * 80 * 10 + 1 * 80 * 10)
    # now (day 15): A1 withdrawn; d1's A2 closed on day 4 and opened again on day 7; d3's A3 accepted
    assert f4.all_exposures() == [X("d1", "A2", "1.0.0", 7, 80, pkg="libq", exploited=True),
                                  X("d1", "A3", "2.0.0", 12, 30),
                                  X("d3", "A3", "2.0.0", 12, 30, accepted=30)]
    assert f4.summary().json == SUM(15, 3, 0, 1, 5 * 80 * 10 + 5 * 30 + 0)
    d = f4.deployment("d1").json["deployment"]
    assert d["last_scan_day"] == 7 and d["criticality"] == 5, d
    d2 = f4.deployment("d1", as_of=2).json["deployment"]
    assert d2["last_scan_day"] == 1 and d2["packages"] == [
        {"ecosystem": "plain", "package": "libq", "version": "1.0.0"},
        {"ecosystem": "plain", "package": "libz", "version": "1.1.0"}], d2


def test_timeline_survives_export_and_import(f4):
    seen = timeline(f4)
    now = (f4.all_exposures(), f4.summary().json, [adv_get(f4, a) for a in ("A1", "A2", "A3")],
           [f4.deployment(d).json for d in ("d1", "d2", "d3")])
    past = {a: (f4.all_exposures(as_of=a), f4.summary(as_of=a).json) for a in (0, 3, 7, 12)}
    doc = f4.get("/_test/export").json
    f4.reset(std_doc())
    assert f4.post("/_test/import", doc).status == 204
    assert (f4.all_exposures(), f4.summary().json, [adv_get(f4, a) for a in ("A1", "A2", "A3")],
            [f4.deployment(d).json for d in ("d1", "d2", "d3")]) == now
    for a, v in past.items():
        assert (f4.all_exposures(as_of=a), f4.summary(as_of=a).json) == v, a
    for (a, k), (ex, sm) in seen.items():
        assert f4.all_exposures(as_of=a, known=k) == ex, (a, k)
    # the late-scan window continues from the export: 14 lower than day 15 is accepted
    assert f4.scan("d2", [("libz", "1.0.0")], day=1).status == 200
    err(f4.scan("d2", [("libz", "1.0.0")], day=0), 409, "stale_time")


# --- Accepted risk -----------------------------------------------------------------------------

def accept_base(f):
    assert f.release("libz", "1.0.0", day=0).status == 201
    assert f.release("libz", "2.0.0", day=0).status == 201
    assert f.scan("d1", [("libz", "1.0.0")], day=0).status == 200
    assert f.scan("d3", [("libz", "1.0.0")], day=0).status == 200
    assert f.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=50, day=0).status == 201


def test_acceptance_record(f4):
    accept_base(f4)
    r = f4.accept("d1", "A1", 40, 12)
    assert r.status == 201 and r.json == {"acceptance": {"deployment_id": "d1", "advisory_id": "A1",
                                                         "from": 12, "until": 40}}, r
    r = f4.accept("d1", "A1", 12, 12, token=T1)
    assert r.status == 201 and r.json == {"acceptance": {"deployment_id": "d1", "advisory_id": "A1",
                                                         "from": 12, "until": 12}}, r


BAD_ACCEPT = [
    {"deployment_id": "d1", "advisory_id": "A1", "until": 11, "day": 12},
    {"deployment_id": "d1", "advisory_id": "A1", "day": 12},
    {"deployment_id": "d1", "advisory_id": "A1", "until": 40},
    {"advisory_id": "A1", "until": 40, "day": 12},
    {"deployment_id": "d1", "until": 40, "day": 12},
    {"deployment_id": "d1", "advisory_id": "A1", "until": "40", "day": 12},
    {"deployment_id": "d1", "advisory_id": "A1", "until": 40, "day": -1},
    {"deployment_id": "d1", "advisory_id": "A1", "until": 40.5, "day": 12},
    {"deployment_id": "d1", "advisory_id": "A1", "until": 40, "day": 12, "from": 12},
    {"deployment_id": 1, "advisory_id": "A1", "until": 40, "day": 12},
    {"deployment_id": "d1", "advisory_id": None, "until": 40, "day": 12},
]


@pytest.mark.parametrize("body", BAD_ACCEPT, ids=[str(i) for i in range(len(BAD_ACCEPT))])
def test_acceptance_invalid_body_is_422(f4, body):
    accept_base(f4)
    err(f4.post("/acceptances", body, token=OPS), 422, "validation_failed")
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50)]


def test_acceptance_unknown_or_other_teams_deployment_is_404(f4):
    accept_base(f4)
    err(f4.accept("nope", "A1", 40, 12), 404, "not_found")
    err(f4.accept("d3", "A1", 40, 12, token=T1), 404, "not_found")
    err(f4.accept("d1", "A1", 40, 12, token=T2), 404, "not_found")
    assert f4.accept("d3", "A1", 40, 12, token=T2).status == 201


@pytest.mark.parametrize("token,status", [(FEED, 403), (SCAN, 403), (None, 401), ("bogus", 401)])
def test_acceptance_callers(f4, token, status):
    accept_base(f4)
    err(f4.accept("d1", "A1", 40, 12, token=token), status, "forbidden" if status == 403 else "unauthenticated")
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50)]


def test_acceptance_needs_an_open_exposure(f4):
    accept_base(f4)
    err(f4.accept("d1", "nope", 40, 12), 409, "not_exposed")
    err(f4.accept("d2", "A1", 40, 12), 409, "not_exposed")
    assert f4.scan("d1", [("libz", "2.0.0")], day=12).status == 200
    err(f4.accept("d1", "A1", 40, 12), 409, "not_exposed")
    assert f4.withdraw("A1", 13).status == 200
    err(f4.accept("d3", "A1", 40, 13), 409, "not_exposed")


def test_acceptance_needs_idempotency_key_and_repeats(f4):
    accept_base(f4)
    err(f4.accept("d1", "A1", 40, 12, key=False), 422, "validation_failed")
    k = new_key()
    r1 = f4.accept("d1", "A1", 40, 12, key=k)
    assert r1.status == 201, r1
    r2 = f4.accept("d1", "A1", 40, 12, key=k)
    assert (r2.status, r2.json) == (r1.status, r1.json)
    err(f4.accept("d1", "A1", 41, 12, key=k), 409, "idempotency_key_reuse")
    # a refusal is repeated too
    k2 = new_key()
    e1 = f4.accept("d2", "A1", 40, 12, key=k2)
    err(e1, 409, "not_exposed")
    assert f4.scan("d2", [("libz", "1.0.0")], day=12).status == 200
    e2 = f4.accept("d2", "A1", 40, 12, key=k2)
    assert (e2.status, e2.json) == (e1.status, e1.json)


def test_accepted_exposure_is_not_overdue_and_weighs_nothing(f4):
    accept_base(f4)
    assert f4.accept("d1", "A1", 40, 12).status == 201
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 0, 50, accepted=40), X("d3", "A1", "1.0.0", 0, 50)]
    assert f4.summary().json == SUM(12, 2, 0, 0, 5 * 50)
    tick(f4, 95)
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 0, 50, overdue=True),
                                  X("d3", "A1", "1.0.0", 0, 50, overdue=True)]
    assert f4.accept("d3", "A1", 100, 95).status == 201
    assert f4.all_exposures() == [X("d1", "A1", "1.0.0", 0, 50, overdue=True),
                                  X("d3", "A1", "1.0.0", 0, 50, accepted=100)]
    assert f4.summary().json == SUM(95, 2, 1, 0, 3 * 50 * 5)
    # the past: accepted from 12 to 40
    assert f4.all_exposures(as_of=11) == [X("d1", "A1", "1.0.0", 0, 50), X("d3", "A1", "1.0.0", 0, 50)]
    assert f4.all_exposures(as_of=40) == [X("d1", "A1", "1.0.0", 0, 50, accepted=40), X("d3", "A1", "1.0.0", 0, 50)]
    assert f4.summary(as_of=40).json == SUM(40, 2, 0, 0, 5 * 50)
    assert f4.summary(as_of=91).json == SUM(91, 2, 2, 0, 3 * 50 * 5 + 5 * 50 * 5)


def test_accepted_until_is_the_highest_covering_until(f4):
    accept_base(f4)
    assert f4.accept("d1", "A1", 30, 5).status == 201
    assert f4.accept("d1", "A1", 20, 6).status == 201
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50, accepted=30)]
    assert f4.accept("d1", "A1", 50, 25).status == 201
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50, accepted=50)]
    assert f4.all_exposures(as_of=5, deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50, accepted=30)]
    assert f4.all_exposures(as_of=6, deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50, accepted=30)]
    assert f4.all_exposures(as_of=4, deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50)]
    tick(f4, 31)
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50, accepted=50)]
    tick(f4, 51)
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 0, 50)]


def test_acceptance_covers_the_deployment_and_advisory_not_one_exposure(f4):
    accept_base(f4)
    assert f4.accept("d1", "A1", 40, 12).status == 201
    assert f4.scan("d1", [("libz", "2.0.0")], day=13).status == 200
    assert f4.scan("d1", [("libz", "1.0.0")], day=14).status == 200
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 14, 50, accepted=40)]


def test_team_reads_accepted_until(f4):
    accept_base(f4)
    assert f4.accept("d1", "A1", 40, 12, token=T1).status == 201
    assert f4.all_exposures(token=T1) == [X("d1", "A1", "1.0.0", 0, 50, accepted=40)]


# --- Plans and accepted risk ------------------------------------------------------------------

def plan_base(f):
    for p in ("libz", "libq"):
        assert f.release(p, "1.0.0", day=0).status == 201
        assert f.release(p, "2.0.0", day=0).status == 201
    assert f.scan("d1", [("libq", "1.0.0"), ("libz", "1.0.0")], day=0).status == 200
    assert f.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], severity=95, day=0).status == 201
    assert f.advisory("A2", "libq", [{"introduced": None, "fixed": "2.0.0"}], severity=20, day=0).status == 201


def test_plan_rule4_does_not_count_an_accepted_exposure(f4):
    plan_base(f4)
    assert f4.accept("d1", "A1", 10, 0).status == 201
    # day 3 is in d1's windows [0, 3]; only A2 counts for rule 4, so two slots must include closing it
    r = f4.plan(3, 2)
    assert r.status == 201, r
    ups = {(u["deployment_id"], u["package"], u["version"]) for u in r.json["plan"]["upgrades"]}
    assert ("d1", "libq", "2.0.0") in ups, r
    assert ups <= {("d1", "libq", "2.0.0"), ("d1", "libz", "2.0.0")}, r
    assert r.json["plan"]["day"] == 3 and r.json["plan"]["slots"] == 2, r


def test_plan_may_leave_only_accepted_exposures_open(f4):
    plan_base(f4)
    assert f4.accept("d1", "A1", 10, 0).status == 201
    assert f4.accept("d1", "A2", 10, 0).status == 201
    r = f4.plan(3, 5)
    assert r.status == 201, r
    ups = {(u["deployment_id"], u["package"], u["version"]) for u in r.json["plan"]["upgrades"]}
    assert ups <= {("d1", "libq", "2.0.0"), ("d1", "libz", "2.0.0")}, r


def test_plan_counts_an_exposure_whose_acceptance_ended(f4):
    plan_base(f4)
    assert f4.accept("d1", "A1", 2, 0).status == 201
    assert f4.accept("d1", "A2", 2, 0).status == 201
    r = f4.plan(3, 2)
    assert r.status == 201, r
    ups = {(u["deployment_id"], u["package"], u["version"]) for u in r.json["plan"]["upgrades"]}
    assert ups == {("d1", "libq", "2.0.0"), ("d1", "libz", "2.0.0")}, r


def test_plan_after_amendment_and_withdrawal_uses_current_advisories(f4):
    plan_base(f4)
    assert f4.withdraw("A1", 1).status == 200
    assert f4.amend("A2", 1, ranges=[{"introduced": "1.0.0", "fixed": None}]).status == 200
    # nothing open can be closed by an upgrade (A1 withdrawn; A2 now covers every libq from 1.0.0)
    r = f4.plan(3, 2)
    assert r.status == 201, r
    for u in r.json["plan"]["upgrades"]:
        assert (u["deployment_id"], u["package"], u["version"]) in {("d1", "libq", "2.0.0"), ("d1", "libz", "2.0.0")}, r
    assert f4.amend("A2", 7, ranges=[{"introduced": None, "fixed": "2.0.0"}]).status == 200
    r = f4.plan(7, 2)
    assert r.status == 201, r
    ups = {(u["deployment_id"], u["package"], u["version"]) for u in r.json["plan"]["upgrades"]}
    assert ("d1", "libq", "2.0.0") in ups and ups <= {("d1", "libq", "2.0.0"), ("d1", "libz", "2.0.0")}, r


def test_plan_uses_what_runs_now_after_a_late_scan(f4):
    plan_base(f4)
    assert f4.scan("d1", [("libq", "2.0.0"), ("libz", "2.0.0")], day=2).status == 200
    tick(f4, 5)
    assert f4.scan("d1", [("libq", "1.0.0"), ("libz", "1.0.0")], day=1).status == 200
    # the day-2 scan is still the latest: nothing runs a covered version now
    assert f4.all_exposures() == []
    r = f4.plan(7, 3)
    assert r.status == 201 and r.json["plan"]["upgrades"] == [], r


# --- Whole records (faultproxy survivors of stage 3) ------------------------------------------

def test_release_records_are_whole(f4):
    r = f4.release("app", "1.0.0", requires=[])
    assert r.status == 201 and r.json == {"release": {"ecosystem": "plain", "package": "app", "version": "1.0.0",
                                                      "day": 0, "requires": []}}, r
    r = f4.release("app", "1.0.0", eco="heron", day=2)
    assert r.status == 201 and r.json == {"release": {"ecosystem": "heron", "package": "app", "version": "1.0.0",
                                                      "day": 2, "requires": []}}, r
    r = f4.release("api", "2.0.0", eco="wren", day=3, requires=[R("libz", "1.1.0", None)])
    assert r.status == 201 and r.json == {"release": {"ecosystem": "wren", "package": "api", "version": "2.0.0",
                                                      "day": 3, "requires": [R("libz", "1.1.0", None)]}}, r


def test_via_records_are_whole(f4):
    assert f4.release("libz", "1.0.0", eco="wren").status == 201
    assert f4.release("mid", "1.0.0", eco="wren", requires=[R("libz")]).status == 201
    assert f4.release("top", "1.0.0", eco="wren", requires=[R("mid")]).status == 201
    assert f4.scan("d2", [("wren", "libz", "1.0.0"), ("wren", "mid", "1.0.0"), ("wren", "top", "1.0.0")],
                   day=1).status == 200
    assert f4.advisory("A1", "libz", OPEN, severity=70, eco="wren", day=2).status == 201
    assert f4.exploited("A1", 3).status == 200
    r = f4.exposures()
    assert r.status == 200 and r.json == {"exposures": [X("d2", "A1", "1.0.0", 2, 70, exploited=True, via=["top"],
                                                          eco="wren")], "has_more": False}, r
    r = f4.deployment("d2")
    assert r.status == 200 and r.json == {"deployment": {
        "deployment_id": "d2", "team_id": "t1", "criticality": 1, "windows": [1],
        "packages": [{"ecosystem": "wren", "package": p, "version": "1.0.0"} for p in ("libz", "mid", "top")],
        "last_scan_day": 1}}, r


# --- Stage-3 export ---------------------------------------------------------------------------

S3 = os.environ.get("EXPOSURE_S3_BASE")


def R(pkg, introduced=None, fixed=None):
    return {"package": pkg, "range": {"introduced": introduced, "fixed": fixed}}


@pytest.mark.skipif(not S3, reason="needs a stage-3 service (EXPOSURE_S3_BASE)")
def test_upgrade_import_stage3_export(api4):
    s3 = Api(S3, carried=False)
    try:
        s3.reset(std_doc())
        k_rel = new_key()
        r_rel = s3.release("libz", "1.0.0", eco="wren", key=k_rel)
        assert r_rel.status == 201, r_rel
        assert s3.release("libz", "1.1.0", eco="wren", day=1).status == 201
        assert s3.release("app", "1.0.0", eco="wren", day=1, requires=[R("libz", None, "2.0.0")]).status == 201
        assert s3.release("base", "1.0.0", day=1).status == 201
        assert s3.advisory("A1", "libz", [{"introduced": None, "fixed": "1.1.0"}], eco="wren", severity=95,
                           day=2).status == 201
        assert s3.advisory("A2", "base", OPEN, severity=45, day=2).status == 201
        k_scan = new_key()
        r_scan = s3.scan("d1", [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0"), ("plain", "base", "1.0.0")],
                         day=3, key=k_scan)
        assert r_scan.status == 200, r_scan
        assert s3.scan("d3", [("wren", "libz", "1.0.0")], day=3).status == 200
        k_x = new_key()
        r_x = s3.exploited("A2", 4, key=k_x)
        assert r_x.status == 200, r_x
        k_plan = new_key()
        r_plan = s3.plan(5, 1, key=k_plan)
        assert r_plan.status == 201, r_plan
        tick(s3, 6)
        e3 = s3.all_exposures()
        e3_past = s3.all_exposures(as_of=6)
        sm3 = s3.summary().json
        deps = {d: s3.deployment(d).json for d in ("d1", "d2", "d3")}
        advs = {a: adv_get(s3, a) for a in ("A1", "A2")}
        exp = s3.get("/_test/export")
        assert exp.status == 200, exp
        doc = exp.json
    finally:
        s3.close()
    api = api4
    assert api.post("/_test/import", doc).status == 204
    assert {d: api.deployment(d).json for d in ("d1", "d2", "d3")} == deps
    assert api.all_exposures() == [{**e, "accepted_until": None} for e in e3]
    assert api.all_exposures(as_of=6) == [{**e, "accepted_until": None} for e in e3_past]
    assert api.summary().json == sm3
    for a, rec in advs.items():
        assert adv_get(api, a) == {"advisory": {**rec["advisory"], "amended_day": None, "withdrawn_day": None}}, a
    # completed responses are repeated exactly as they were
    for k, (st, text), call in (
            (k_rel, (r_rel.status, r_rel.text), lambda k: api.release("libz", "1.0.0", eco="wren", key=k)),
            (k_scan, (r_scan.status, r_scan.text),
             lambda k: api.scan("d1", [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0"), ("plain", "base", "1.0.0")],
                                day=3, key=k)),
            (k_x, (r_x.status, r_x.text), lambda k: api.exploited("A2", 4, key=k)),
            (k_plan, (r_plan.status, r_plan.text), lambda k: api.plan(5, 1, key=k))):
        again = call(k)
        assert (again.status, again.text) == (st, text), (text, again.text)
    # a scan dated before the document's highest day is stale; known starts there (a stage-3 document
    # carries its history, so as_of has no floor: R4-10)
    err(api.scan("d2", [("plain", "base", "1.0.0")], day=5), 409, "stale_time")
    for a, kn in ((5, 5), (3, 4)):
        err(api.exposures(as_of=a, known=kn), 422, "validation_failed")
        err(api.summary(as_of=a, known=kn), 422, "validation_failed")
    assert api.all_exposures(as_of=5, known=6) == api.all_exposures(as_of=5)
    assert api.all_exposures(as_of=6, known=6) == api.all_exposures(as_of=6)
    assert api.summary(as_of=6, known=6).json == sm3
    # the quarter continues with stage-4 requests
    assert api.scan("d2", [("plain", "base", "1.0.0")], day=6).status == 200
    tick(api, 10)
    assert api.amend("A2", 10, severity=95).status == 200
    assert api.accept("d1", "A2", 20, 10).status == 201
    ex = {(e["deployment_id"], e["advisory_id"]): e for e in api.all_exposures()}
    assert ex[("d1", "A2")]["accepted_until"] == 20 and ex[("d1", "A2")]["overdue"] is False, ex
    assert ex[("d2", "A2")]["opened_day"] == 6 and ex[("d2", "A2")]["fix_by"] == 13, ex
    assert api.scan("d2", [], day=6).status == 200          # within 14 of day 10 and not before the import


# --- v3: rulings R4-1, R4-3, R4-6, R4-7, R4-13 --------------------------------------------------

def test_r4_1_amend_order_404_before_body_and_body_before_key_and_stale(f4):
    assert f4.advisory("A1", "libz", OPEN, day=1).status == 201
    err(f4.post("/advisories/nope/amendments", {"bad": 1}, token=FEED), 404, "not_found")
    err(f4.post("/advisories/nope/withdrawal", {"bad": 1}, token=FEED), 404, "not_found")
    tick(f4, 10)
    err(f4.post("/advisories/A1/amendments", {"day": 3}, token=FEED), 422, "validation_failed")
    err(f4.post("/advisories/A1/withdrawal", {"day": 3, "x": 1}, token=FEED), 422, "validation_failed")
    k = new_key()
    assert f4.amend("A1", 10, severity=70, key=k).status == 200
    err(f4.amend("A1", 9, severity=71, key=k), 409, "idempotency_key_reuse")


def test_r4_1_amendment_repeating_current_values_sets_amended_day(f4):
    rg = [{"introduced": None, "fixed": "2.0.0"}]
    assert f4.advisory("A1", "libz", rg, severity=40, day=1).status == 201
    r = f4.amend("A1", 3, ranges=rg, severity=40)
    assert r.status == 200 and r.json == {"advisory": ADV("A1", rg, 40, 1, amended=3)}, r


def test_r4_3_withdrawn_before_already_exploited_before_before_publication(f4):
    assert f4.advisory("A1", "libz", OPEN, day=5).status == 201
    assert f4.exploited("A1", 6).status == 200
    err(f4.exploited("A1", 7, since=4), 409, "already_exploited")
    assert f4.withdraw("A1", 8).status == 200
    err(f4.exploited("A1", 9), 409, "withdrawn")
    err(f4.exploited("A1", 9, since=4), 409, "withdrawn")
    assert adv_get(f4, "A1")["advisory"] == ADV("A1", OPEN, 50, 5, expl=6, withdrawn=8)


def test_r4_6_known_is_ignored_on_deployments(f4):
    assert f4.release("libz", "1.0.0", day=0).status == 201
    assert f4.scan("d1", [("libz", "1.0.0")], day=2).status == 200
    tick(f4, 6)
    want = f4.deployment("d1", as_of=3).json
    for k in ("x", "1", "99", ""):
        r = f4.get("/deployments/d1", token=OPS, params={"as_of": 3, "known": k})
        assert r.status == 200 and r.json == want, (k, r)
    r = f4.get("/deployments/d1", token=OPS, params={"known": "4"})
    assert r.status == 200 and r.json == f4.deployment("d1").json, r


def test_r4_7_acceptance_order(f4):
    accept_base(f4)
    tick(f4, 10)
    bad = {"deployment_id": "d3", "advisory_id": "A1", "until": 5, "day": 10}
    err(f4.post("/acceptances", bad, token=FEED), 403, "forbidden")
    err(f4.post("/acceptances", bad, token=T1), 422, "validation_failed")         # 422 before the 404
    err(f4.accept("nope", "A1", 40, 9), 409, "stale_time")                       # stale before 404
    err(f4.accept("d3", "A1", 40, 9, token=T1), 409, "stale_time")
    err(f4.accept("d2", "A1", 40, 9), 409, "stale_time")                         # stale before not_exposed
    err(f4.accept("nope", "nope", 40, 10), 404, "not_found")                     # 404 before not_exposed
    err(f4.accept("d3", "nope", 40, 10, token=T1), 404, "not_found")
    k = new_key()
    assert f4.accept("d1", "A1", 40, 10, key=k).status == 201
    err(f4.accept("d1", "A1", 40, 9, key=k), 409, "idempotency_key_reuse")       # key before stale
    err(f4.post("/acceptances", {"deployment_id": "d1", "advisory_id": "A1", "until": 1234567890, "day": 10},
                token=OPS), 422, "validation_failed")
    err(f4.post("/acceptances", {"deployment_id": "d 1", "advisory_id": "A1", "until": 40, "day": 10},
                token=OPS), 422, "validation_failed")


def test_r4_7_accepted_exposures_still_count_open_and_exploited(f4):
    accept_base(f4)
    assert f4.exploited("A1", 1).status == 200
    assert f4.accept("d1", "A1", 40, 1).status == 201
    assert f4.summary().json == SUM(1, 2, 0, 2, 5 * 50 * 10)


def test_r4_7_late_scans_never_rewrite_acceptances(f4):
    accept_base(f4)
    assert f4.accept("d1", "A1", 40, 12).status == 201
    tick(f4, 20)
    assert f4.scan("d1", [("libz", "2.0.0")], day=8).status == 200      # closes the exposure from day 8
    assert f4.all_exposures(deployment_id="d1") == []
    assert f4.scan("d1", [("libz", "1.0.0")], day=10).status == 200     # holds again from day 10
    assert f4.all_exposures(deployment_id="d1") == [X("d1", "A1", "1.0.0", 10, 50, accepted=40)]


def test_r4_13_late_scan_answers_the_deployment_now(f4):
    base_libz(f4)
    assert f4.scan("d1", [("libz", "2.0.0")], day=10).status == 200
    assert f4.change("d1", 12, criticality=5, windows=[2]).status == 200
    tick(f4, 20)
    r = f4.scan("d1", [("libz", "1.0.0")], day=7)
    g = f4.deployment("d1")
    assert r.status == 200 and r.json == g.json == {"deployment": {
        "deployment_id": "d1", "team_id": "t1", "criticality": 5, "windows": [2],
        "packages": [{"ecosystem": "plain", "package": "libz", "version": "2.0.0"}], "last_scan_day": 10}}, (r, g)
    r = f4.scan("d1", [("libz", "1.0.0")], day=15)
    g = f4.deployment("d1")
    assert r.status == 200 and r.json == g.json and g.json["deployment"]["last_scan_day"] == 15 and \
        g.json["deployment"]["packages"][0]["version"] == "1.0.0", (r, g)
