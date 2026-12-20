"""Focused tests of the stage-4 core: amendments and withdrawals, exploits found late, late
scans, reads of what was known (`known`), accepted risk, and the stage-3 upgrade (in process,
no HTTP)."""
from __future__ import annotations

import json
import shutil

import pytest

from test_service import RESET, Client, code  # pylint: disable=import-error
from test_service_stage2 import FIXTURES, WINDOWS_ALL, scan  # pylint: disable=import-error


@pytest.fixture
def c(tmp_path):
    client = Client(tmp_path)
    client.service.planner = None            # the guard alone: the starting policy
    reset = {**RESET, "deployments": [
        {"deployment_id": d, "team_id": team, "criticality": 3, "windows": WINDOWS_ALL}
        for d, team in (("d1", "t1"), ("d2", "t2"))]}
    assert client.call("POST", "/_test/reset", body=reset) == (204, None)
    for version in ("1.0.0", "1.1.0", "1.2.0", "2.0.0"):
        assert client.post("/releases", "F", {"ecosystem": "wren", "package": "libz",
                                               "version": version, "day": 0})[0] == 201
    return client


def libz(version):
    return [("wren", "libz", version)]


def publish(c, advisory_id="A1", fixed="1.2.0", day=2, severity=50):
    return c.post("/advisories", "F", {
        "advisory_id": advisory_id, "ecosystem": "wren", "package": "libz",
        "ranges": [{"introduced": "1.0.0", "fixed": fixed}], "severity": severity,
        "likelihood": 100, "day": day})


def amend(c, body, advisory_id="A1"):
    return c.post(f"/advisories/{advisory_id}/amendments", "F", body)


def rows(c, query=""):
    status, body = c.get("/exposures", "O", query)
    assert status == 200, body
    return [(r["deployment_id"], r["advisory_id"], r["version"], r["opened_day"], r["fix_by"])
            for r in body["exposures"]]


def summary(c, query=""):
    status, body = c.get("/summary", "O", query)
    assert status == 200, body
    return body


# --- amendments and withdrawals ----------------------------------------------------------

def test_an_amendment_changes_ranges_and_severity_from_its_day(c):
    scan(c, "d1", libz("1.2.0"), day=1)
    scan(c, "d2", libz("1.0.0"), day=1)
    assert publish(c)[1]["advisory"]["amended_day"] is None
    assert rows(c) == [("d2", "A1", "1.0.0", 2, 92)]
    status, body = amend(c, {"day": 5, "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}]})
    assert status == 200 and body["advisory"]["amended_day"] == 5 \
        and body["advisory"]["ranges"] == [{"introduced": "1.0.0", "fixed": "2.0.0"}] \
        and body["advisory"]["withdrawn_day"] is None
    assert rows(c) == [("d1", "A1", "1.2.0", 5, 95), ("d2", "A1", "1.0.0", 2, 92)]
    # a new severity moves every fix-by day, now and when read as of a day after it
    assert amend(c, {"day": 6, "severity": 95})[1]["advisory"]["severity"] == 95
    assert rows(c) == [("d1", "A1", "1.2.0", 5, 12), ("d2", "A1", "1.0.0", 2, 9)]
    assert rows(c, "as_of=5") == [("d1", "A1", "1.2.0", 5, 95), ("d2", "A1", "1.0.0", 2, 92)]
    assert rows(c, "as_of=4") == [("d2", "A1", "1.0.0", 2, 92)]
    scan(c, "d1", libz("1.2.0"), day=20)
    assert summary(c)["overdue"] == 2
    assert summary(c, "as_of=5")["overdue"] == 0
    c.restart()
    assert rows(c) == [("d1", "A1", "1.2.0", 5, 12), ("d2", "A1", "1.0.0", 2, 9)]


def test_amendment_checks(c):
    publish(c)
    assert code(amend(c, {"day": 3}, "A9")) == (404, "not_found")
    assert code(amend(c, {"day": 3})) == (422, "validation_failed")
    assert code(amend(c, {"day": 3, "severity": 101})) == (422, "validation_failed")
    assert code(amend(c, {"day": 1, "severity": 10})) == (409, "stale_time")
    assert c.post("/advisories/A1/withdrawal", "F", {"day": 4})[0] == 200
    assert code(amend(c, {"day": 4, "severity": 10})) == (409, "withdrawn")
    assert code(c.post("/advisories/A1/withdrawal", "F", {"day": 4})) == (409, "withdrawn")
    assert code(c.post("/advisories/A1/exploited", "F", {"day": 4})) == (409, "withdrawn")


def test_a_withdrawal_ends_every_exposure_and_keeps_the_past(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c)
    status, body = c.post("/advisories/A1/withdrawal", "F", {"day": 7})
    assert status == 200 and body["advisory"]["withdrawn_day"] == 7
    assert rows(c) == [] and summary(c)["open_exposures"] == 0
    assert rows(c, "as_of=6") == [("d1", "A1", "1.0.0", 2, 92)]
    # a withdrawn advisory exposes nothing, whatever runs later
    scan(c, "d2", libz("1.0.0"), day=8)
    assert rows(c) == []
    assert c.get("/advisories/A1", "O")[1]["advisory"]["withdrawn_day"] == 7


# --- exploits found late -----------------------------------------------------------------

def test_a_flag_may_say_since_when(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c, day=3)
    scan(c, "d1", libz("1.0.0"), day=10)
    assert code(c.post("/advisories/A1/exploited", "F", {"day": 10, "since": 11})) == \
        (422, "validation_failed")
    assert code(c.post("/advisories/A1/exploited", "F", {"day": 10, "since": -1})) == \
        (422, "validation_failed")
    assert code(c.post("/advisories/A1/exploited", "F", {"day": 10, "since": 2})) == \
        (409, "before_publication")
    assert summary(c, "as_of=6")["exploited_open"] == 0
    status, body = c.post("/advisories/A1/exploited", "F", {"day": 10, "since": 5})
    assert status == 200 and body["advisory"]["exploited_day"] == 5
    assert summary(c, "as_of=4")["exploited_open"] == 0
    assert summary(c, "as_of=6")["exploited_open"] == 1       # as known now
    assert summary(c, "as_of=6&known=9")["exploited_open"] == 0
    risk = summary(c, "as_of=6")["risk"]
    assert risk == 10 * summary(c, "as_of=6&known=9")["risk"]


# --- late scans --------------------------------------------------------------------------

def test_a_late_scan_changes_the_days_it_covers(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c)
    scan(c, "d1", libz("1.0.0"), day=20)
    assert code(scan(c, "d1", libz("1.2.0"), day=5)) == (409, "stale_time")      # 15 before
    status, body = scan(c, "d1", libz("1.2.0"), day=6)
    assert status == 200 and body["deployment"]["last_scan_day"] == 20
    assert [p["version"] for p in body["deployment"]["packages"]] == ["1.0.0"]   # day 20's
    # it ran 1.2.0 from day 6 until the scan of day 20
    assert rows(c, "as_of=5") == [("d1", "A1", "1.0.0", 2, 92)]
    assert rows(c, "as_of=6") == rows(c, "as_of=19") == []
    assert rows(c) == [("d1", "A1", "1.0.0", 20, 110)]
    assert c.get("/deployments/d1", "O", "as_of=7")[1]["deployment"]["packages"][0][
        "version"] == "1.2.0"
    # as known at the end of day 20 (before the late scan, all requests were day 20's): no
    assert rows(c, "as_of=10&known=20") == []     # known=20 is the highest day: known now
    c.post("/advisories", "F", {"advisory_id": "B1", "ecosystem": "wren", "package": "libz",
                                "ranges": [{"introduced": "2.0.0", "fixed": None}],
                                "severity": 10, "likelihood": 1, "day": 21})
    assert rows(c, "as_of=10&known=20") == []
    snapshot = c.call("GET", "/_test/export")[1]
    c.restart()
    assert c.call("GET", "/_test/export")[1] == snapshot


def test_known_shows_a_day_before_a_late_scan_arrived(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c)
    scan(c, "d1", libz("1.0.0"), day=9)
    c.post("/advisories", "F", {"advisory_id": "B1", "ecosystem": "wren", "package": "libz",
                                "ranges": [{"introduced": "2.0.0", "fixed": None}],
                                "severity": 10, "likelihood": 1, "day": 12})
    before = summary(c, "as_of=8")
    scan(c, "d1", libz("1.2.0"), day=4)           # received on day 12
    assert rows(c, "as_of=8") == []
    assert summary(c, "as_of=8")["open_exposures"] == 0
    for known in (8, 11):
        assert rows(c, f"as_of=8&known={known}") == [("d1", "A1", "1.0.0", 2, 92)]
        assert summary(c, f"as_of=8&known={known}") == before
    assert rows(c, "as_of=8&known=12") == []
    # reopened by the scan of day 9: a new exposure from that day
    assert rows(c, "as_of=9") == [("d1", "A1", "1.0.0", 9, 99)]
    assert rows(c, "as_of=9&known=10") == [("d1", "A1", "1.0.0", 2, 92)]
    raw = c.call("GET", "/_test/export")[1]
    c.call("POST", "/_test/import", raw=raw)
    assert rows(c, "as_of=8&known=11") == [("d1", "A1", "1.0.0", 2, 92)]
    assert c.call("GET", "/_test/export")[1] == raw


def test_known_is_checked_after_as_of(c):
    scan(c, "d1", libz("1.0.0"), day=6)
    for query in ("known=3", "as_of=4&known=3", "as_of=4&known=7", "as_of=4&known=x",
                  "as_of=7&known=7"):
        assert code(c.get("/summary", "O", query)) == (422, "validation_failed"), query
        assert code(c.get("/exposures", "O", query)) == (422, "validation_failed"), query
    assert summary(c, "as_of=4&known=6")["day"] == 4


# --- accepted risk -----------------------------------------------------------------------

def accept(c, token="O", deployment="d1", advisory_id="A1", until=40, day=12, key=None):
    return c.post("/acceptances", token, {"deployment_id": deployment,
                                          "advisory_id": advisory_id, "until": until,
                                          "day": day}, key)


def test_an_acceptance_covers_its_days(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    scan(c, "d2", libz("1.0.0"), day=1)
    publish(c, severity=95)                        # fix by day 9
    scan(c, "d1", libz("1.0.0"), day=12)
    before = summary(c)
    assert before["overdue"] == 2
    assert code(accept(c, until=11)) == (422, "validation_failed")
    assert code(accept(c, "T1", deployment="d2")) == (404, "not_found")
    assert code(accept(c, deployment="d9")) == (404, "not_found")
    assert code(accept(c, advisory_id="B1")) == (409, "not_exposed")
    assert code(accept(c, day=11)) == (409, "stale_time")
    assert accept(c, "T1", until=14, key="a1") == (201, {"acceptance": {
        "deployment_id": "d1", "advisory_id": "A1", "from": 12, "until": 14}})
    assert accept(c, "T1", until=14, key="a1")[0] == 201                     # the same answer
    got = c.get("/exposures", "O")[1]["exposures"]
    assert [(r["deployment_id"], r["overdue"], r["accepted_until"]) for r in got] == \
        [("d1", False, 14), ("d2", True, None)]
    after = summary(c)
    assert after["overdue"] == 1 and after["open_exposures"] == 2 \
        and after["risk"] == before["risk"] // 2
    assert accept(c, until=20, day=13)[0] == 201
    assert c.get("/exposures", "O")[1]["exposures"][0]["accepted_until"] == 20
    scan(c, "d1", libz("1.0.0"), day=21)
    assert summary(c)["overdue"] == 2
    assert rows(c, "as_of=13")[0][0] == "d1"
    got = c.get("/exposures", "O", "as_of=14")[1]["exposures"][0]
    assert (got["accepted_until"], got["overdue"]) == (20, False)
    assert summary(c, "as_of=11")["overdue"] == 2
    c.restart()
    assert summary(c, "as_of=14") == summary(c, "as_of=14")
    assert summary(c, "as_of=14")["overdue"] == 1


def test_rule4_leaves_accepted_exposures_alone(c):
    scan(c, "d1", libz("1.0.0"), day=1)
    scan(c, "d2", libz("1.0.0"), day=1)
    publish(c)
    accept(c, deployment="d1", day=3, until=3)
    status, body = c.post("/plans", "O", {"day": 3, "slots": 5})
    assert status == 201
    assert [u["deployment_id"] for u in body["plan"]["upgrades"]] == ["d2"]
    status, body = c.post("/plans", "O", {"day": 4, "slots": 5})
    assert [u["deployment_id"] for u in body["plan"]["upgrades"]] == ["d1", "d2"]


# --- the stage-3 upgrade ------------------------------------------------------------------

def test_an_upgraded_state_starts_late_scans_and_known_at_its_highest_day(c, tmp_path):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c)
    scan(c, "d1", libz("1.0.0"), day=9)
    doc = json.loads(c.call("GET", "/_test/export")[1])
    state = c.service.state
    state.known_from = 9                 # what an import of a stage-3 document leaves
    assert code(scan(c, "d1", libz("1.2.0"), day=8)) == (409, "stale_time")
    assert code(c.get("/summary", "O", "as_of=8&known=8")) == (422, "validation_failed")
    assert scan(c, "d1", libz("1.2.0"), day=9)[0] == 200
    assert doc["version"] == 4 and doc["state"]["known_from"] == 0


def stage3_client(tmp_path, how):
    client = Client(tmp_path / how)
    client.service.planner = None
    if how == "import":
        assert client.call("POST", "/_test/import",
                           raw=(FIXTURES / "stage3-export.json").read_bytes()) == (204, None)
    else:
        client.service.journal.close()
        shutil.rmtree(client.directory)
        shutil.copytree(FIXTURES / "stage3-data", client.directory)
        client.restart()
    return client


@pytest.mark.parametrize("how", ["import", "data"])
def test_a_stage3_state_reads_and_answers_as_stage3_did(tmp_path, how):
    client = stage3_client(tmp_path, how)
    for a in json.loads((FIXTURES / "stage3-answers.json").read_text()):
        token = {"T1": "T1b"}.get(a["token"], a["token"])          # t1's token was replaced
        status, _ = client.post(a["path"], token, a["body"], a["key"])
        assert (status, client.sent.decode()) == (a["status"], a["sent"]), a["key"]
    for read in json.loads((FIXTURES / "stage3-reads.json").read_text()):
        status, got = client.get(read["path"], "O", read["query"])
        want = json.loads(read["sent"])
        if read["path"] == "/exposures":
            assert all(row.pop("accepted_until") is None for row in got["exposures"])
        assert (status, got) == (200, want), read
    state = client.service.state
    assert state.known_from == state.highest_day == 9
    assert code(scan(client, "d1", libz("1.0.0"), day=8)) == (409, "stale_time")
    assert code(client.get("/summary", "O", "as_of=8&known=8")) == (422, "validation_failed")
    assert client.get("/summary", "O", "as_of=8&known=9")[0] == 200
    assert client.get("/advisories/A1", "O")[1]["advisory"] == {
        "advisory_id": "A1", "ecosystem": "wren", "package": "libz",
        "ranges": [{"introduced": "1.0.0", "fixed": "1.1.0"}], "severity": 75,
        "likelihood": 300, "published_day": 3, "exploited_day": 4, "amended_day": None,
        "withdrawn_day": None}


def test_a_stage3_data_directory_starts_as_its_import(tmp_path):
    imported, started = stage3_client(tmp_path, "import"), stage3_client(tmp_path, "data")
    assert imported.call("GET", "/_test/export")[1] == started.call("GET", "/_test/export")[1]
    assert json.loads((started.directory / "snapshot.json").read_bytes())["version"] == 4
    # the quarter goes on: a late scan rebuilds from the imported intervals
    for client in (imported, started):
        assert scan(client, "d2", libz("1.1.0"), day=12)[0] == 200
        assert scan(client, "d2", libz("1.0.0"), day=10)[0] == 200
        assert client.get("/exposures", "O", "as_of=11&known=11")[1]["exposures"][1][
            "version"] == "1.0.0"
        assert client.get("/exposures", "O", "as_of=11")[1]["exposures"][1][
            "version"] == "1.0.0"
    assert imported.call("GET", "/_test/export")[1] == started.call("GET", "/_test/export")[1]


def test_planner_input_carries_acceptances_and_recent_plans(c):
    from app.planning import planner_input  # pylint: disable=import-error,import-outside-toplevel
    scan(c, "d1", libz("1.0.0"), day=1)
    scan(c, "d2", libz("1.0.0"), day=1)
    publish(c)
    accept(c, deployment="d1", day=3, until=5)
    assert c.post("/plans", "O", {"day": 3, "slots": 5})[0] == 201
    given = planner_input(c.service.state, 4)
    assert given["open_exposures"]["d1"]["A1"]["accepted_until"] == 5
    assert given["open_exposures"]["d2"]["A1"]["accepted_until"] is None
    assert "accepted_until" not in c.service.state.open["d1"]["A1"]      # the live row
    assert given["planned"] == {"d2": {("wren", "libz"): (3, "1.2.0")}}
    assert planner_input(c.service.state, 18)["planned"] == {}
    assert planner_input(c.service.state, 6)["open_exposures"]["d1"]["A1"]["accepted_until"] \
        is None


# --- imports as exported, reads while a plan computes (R4.26) -----------------------------

def test_an_export_imported_as_sent_is_the_same_state_on_disk_too(c, tmp_path):
    scan(c, "d1", libz("1.0.0"), day=1)
    publish(c)
    first = c.post("/plans", "O", {"day": 3, "slots": 1}, key="plan-3")
    assert first[0] == 201
    sent = c.sent
    raw = c.call("GET", "/_test/export")[1]
    other = Client(tmp_path / "other")
    other.service.planner = None
    assert other.call("POST", "/_test/import", raw=raw) == (204, None)
    assert other.call("GET", "/_test/export")[1] == raw
    assert other.post("/plans", "O", {"slots": 1, "day": 3}, key="plan-3") == first
    assert other.sent == sent                          # the very bytes first sent
    assert other.call("GET", "/_test/export")[1] == raw
    assert other.call("POST", "/_test/import", raw=raw) == (204, None)
    assert not list((tmp_path / "other").glob("*.staged"))
    other.restart()                                    # the snapshot is the imported state
    assert other.call("GET", "/_test/export")[1] == raw
    assert rows(other) == rows(c)
    assert other.service._import_as_exported(raw)   # pylint: disable=protected-access


def test_an_edited_export_is_refused_and_changes_nothing(c, tmp_path):
    publish(c)
    raw = c.call("GET", "/_test/export")[1]
    other = Client(tmp_path / "other")
    before = other.call("GET", "/_test/export")[1]
    edited = raw.replace(b'"severity":50', b'"severity":51', 1)
    assert edited != raw
    assert code(other.call("POST", "/_test/import", raw=edited)) == (422, "validation_failed")
    assert other.call("GET", "/_test/export")[1] == before
    assert not list((tmp_path / "other").glob("*.staged"))
    other.restart()
    assert other.call("GET", "/_test/export")[1] == before


def test_an_export_with_integers_beyond_64_bits_imports_exactly(c, tmp_path):
    huge = 2 ** 70
    assert c.post("/freezes", "O", {"deployment_id": "d1", "from": huge - 1, "until": huge,
                                    "day": 3})[0] == 201
    raw = c.call("GET", "/_test/export")[1]
    other = Client(tmp_path / "other")
    assert not other.service._import_as_exported(raw)   # pylint: disable=protected-access
    assert other.call("POST", "/_test/import", raw=raw) == (204, None)
    assert other.call("GET", "/_test/export")[1] == raw
    assert c.post("/releases", "F", {"ecosystem": "wren", "package": "big", "version": "1.0.0",
                                     "day": huge})[0] == 201
    raw = c.call("GET", "/_test/export")[1]
    assert not other.service._import_as_exported(raw)   # pylint: disable=protected-access
    assert other.call("POST", "/_test/import", raw=raw) == (204, None)
    assert other.call("GET", "/_test/export")[1] == raw


def test_a_read_waits_for_a_short_plan(c):
    import asyncio  # pylint: disable=import-outside-toplevel
    import time  # pylint: disable=import-outside-toplevel
    order = []

    def planner(day, slots, **kwargs):
        time.sleep(0.1)
        order.append("planned")
        return []
    c.service.planner = planner

    async def scenario():
        svc = c.service
        plan = asyncio.create_task(svc.handle_async(
            "POST", "/plans", "", {"authorization": "Bearer O", "idempotency-key": "p"},
            b'{"day": 7, "slots": 1}'))
        await asyncio.sleep(0.02)
        status, _ = await svc.handle_async("GET", "/summary", "", {"authorization": "Bearer O"},
                                           b"")
        order.append(f"read {status}")
        return await plan
    assert asyncio.run(scenario())[0] == 201
    assert order == ["planned", "read 200"]
