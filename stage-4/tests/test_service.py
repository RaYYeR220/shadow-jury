"""Focused tests of the service core, in process (no HTTP)."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.journal import Journal  # noqa: E402
from app.planning import load_planner  # noqa: E402
from app.jsonio import response  # noqa: E402
from app.service import Page, Service  # noqa: E402

RESET = {
    "teams": [{"team_id": "t1", "token": "T1"}, {"team_id": "t2", "token": "T2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [1]},
    ],
    "feed_token": "F", "scanner_token": "S", "ops_token": "O",
}


class Client:
    def __init__(self, directory: Path, policy: str = "reference"):
        self.directory, self.policy = directory, policy
        self.service = Service(Journal(directory), load_planner(), policy)
        self.keys = 0
        self.sent: bytes | None = None     # the bytes the HTTP layer would send for the last call

    def restart(self) -> None:
        self.service.journal.close()
        self.service = Service(Journal(self.directory), load_planner(), self.policy)

    def call(self, method, path, token=None, body=None, key=None, query="", raw=None):
        headers = {}
        if token is not None:
            headers["authorization"] = f"Bearer {token}"
        if method == "POST" and not path.startswith("/_test") and key is not False:
            if key is None:
                self.keys += 1
                key = f"k{self.keys}"
            headers["idempotency-key"] = key
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        status, payload = asyncio.run(self.service.handle_async(method, path, query, headers,
                                                                data))
        self.acknowledge()
        if isinstance(payload, bytes) and path != "/_test/export":      # a replayed answer
            self.sent = payload
            return status, json.loads(payload)
        self.sent = None if payload is None or isinstance(payload, (bytes, Page)) \
            else response(payload)
        return status, payload

    def acknowledge(self) -> None:
        """What the HTTP layer does before answering: put every queued mutation on disk."""
        journal = self.service.journal
        journal._write(journal.pending, journal.generation)  # pylint: disable=protected-access
        journal.pending = []

    def post(self, path, token, body, key=None):
        return self.call("POST", path, token, body, key)

    def get(self, path, token, query=""):
        return self.call("GET", path, token, query=query)


@pytest.fixture
def c(tmp_path):
    client = Client(tmp_path)
    assert client.call("POST", "/_test/reset", body=RESET) == (204, None)
    return client


def code(result):
    return result[0], (result[1] or {}).get("error", {}).get("code")


def seed(c):
    for ver in ("1.0.0", "1.1.0", "1.2.0", "2.0.0"):
        assert c.post("/releases", "F", {"package": "libz", "version": ver, "day": 0})[0] == 201
    assert c.post("/deployments/d1/scans", "S", {"day": 0, "packages": [
        {"package": "libz", "version": "1.0.0"}]})[0] == 200
    assert c.post("/advisories", "F", {"advisory_id": "A1", "package": "libz", "ranges": [
        {"introduced": "1.0.0", "fixed": "1.2.0"}], "severity": 75, "likelihood": 120,
        "day": 3})[0] == 201


def test_versions_and_ranges(c):
    for bad in ("1.0", "01.0.0", "1.0.0-rc1", "1234567890.0.0", " 1.0.0", 1):
        assert code(c.post("/releases", "F", {"package": "libz", "version": bad, "day": 0})) \
            == (422, "validation_failed")
    assert c.post("/advisories", "F", {"advisory_id": "A", "package": "libz", "ranges": [
        {"introduced": "1.2.0", "fixed": "1.2.0"}], "severity": 1, "likelihood": 1,
        "day": 0})[0] == 422


def test_auth_order(c):
    assert code(c.get("/summary", None)) == (401, "unauthenticated")
    assert code(c.get("/summary", "nope")) == (401, "unauthenticated")
    assert code(c.get("/summary", "F")) == (403, "forbidden")
    assert code(c.get("/deployments/d2", "T1")) == (404, "not_found")
    assert code(c.get("/deployments/zz", "F")) == (403, "forbidden")
    # permission before path, path before body
    assert code(c.post("/deployments/zz/scans", "O", {})) == (403, "forbidden")
    assert code(c.post("/deployments/zz/scans", "S", {})) == (404, "not_found")
    assert code(c.post("/deployments/d1/scans", "S", {"day": 0})) == (422, "validation_failed")
    assert code(c.post("/releases", "F", {"package": "libz", "version": "1.0.0", "day": 0},
                       key=False)) == (422, "validation_failed")


def test_exposure_lifecycle(c):
    seed(c)
    status, body = c.get("/exposures", "O")
    assert status == 200 and body["has_more"] is False
    assert body["exposures"] == [{"deployment_id": "d1", "advisory_id": "A1",
                                  "ecosystem": "plain", "package": "libz",
                                  "version": "1.0.0", "via": ["libz"], "opened_day": 3,
                                  "fix_by": 33, "exploited": False, "overdue": False,
                                  "accepted_until": None}]
    # still inside the range: same exposure, new version
    c.post("/deployments/d1/scans", "S", {"day": 5, "packages": [
        {"package": "libz", "version": "1.1.0"}]})
    e = c.get("/exposures", "O")[1]["exposures"][0]
    assert (e["version"], e["opened_day"], e["fix_by"]) == ("1.1.0", 3, 33)
    assert c.get("/exposures", "T2")[1]["exposures"] == []
    assert code(c.get("/exposures", "T2", "deployment_id=d1")) == (404, "not_found")
    c.post("/advisories/A1/exploited", "F", {"day": 6})
    assert c.get("/summary", "O")[1] == {"day": 6, "open_exposures": 1, "overdue": 0,
                                         "exploited_open": 1, "risk": 3 * 75 * 10}
    c.post("/releases", "F", {"package": "zz", "version": "0.0.1", "day": 34})
    assert c.get("/summary", "O")[1]["risk"] == 3 * 75 * 10 * 5
    c.post("/deployments/d1/scans", "S", {"day": 40, "packages": [
        {"package": "libz", "version": "1.2.0"}]})
    assert c.get("/exposures", "O")[1]["exposures"] == []
    c.post("/deployments/d1/scans", "S", {"day": 41, "packages": [
        {"package": "libz", "version": "1.0.0"}]})
    assert c.get("/exposures", "O")[1]["exposures"][0]["opened_day"] == 41


def test_paging(c):
    seed(c)
    for i in range(3):
        c.post("/advisories", "F", {"advisory_id": f"B{i}", "package": "libz", "ranges": [
            {"introduced": None, "fixed": None}], "severity": 10, "likelihood": 0, "day": 3})
    first = c.get("/exposures", "O", "limit=2")[1]
    assert [e["advisory_id"] for e in first["exposures"]] == ["A1", "B0"] and first["has_more"]
    rest = c.get("/exposures", "O", "limit=2&after=d1/B0")[1]
    assert [e["advisory_id"] for e in rest["exposures"]] == ["B1", "B2"]
    assert rest["has_more"] is False
    for bad in ("limit=0", "limit=501", "limit=x", "after=d1", "after=a/b/c"):
        assert code(c.get("/exposures", "O", bad)) == (422, "validation_failed")


def test_idempotency_and_stale(c):
    body = {"package": "libz", "version": "1.0.0", "day": 5}
    first = c.post("/releases", "F", body, key="k")
    assert first[0] == 201
    assert c.post("/releases", "F", body, key="k") == first
    assert code(c.post("/releases", "F", {**body, "version": "1.0.1"}, key="k")) == \
        (409, "idempotency_key_reuse")
    assert code(c.post("/releases", "F", {**body, "day": 4})) == (409, "stale_time")
    refused = c.post("/releases", "F", body, key="r")
    assert code(refused) == (409, "already_released")
    # a recorded refusal is replayed, even after the day moved on and across a restart
    c.post("/releases", "F", {**body, "version": "9.0.0", "day": 9})
    c.restart()
    assert c.post("/releases", "F", body, key="r") == refused
    assert c.post("/releases", "F", body, key="k") == first
    # keys belong to the caller, not its token
    c.post("/tokens", "O", {"role": "feed", "token": "F2", "day": 9})
    assert code(c.get("/summary", "F")) == (401, "unauthenticated")
    assert c.post("/releases", "F2", body, key="k") == first


def test_tokens(c):
    assert c.post("/tokens", "O", {"team_id": "t1", "token": "N1", "day": 1}) == \
        (200, {"token": {"team_id": "t1", "day": 1}})
    assert code(c.post("/tokens", "O", {"team_id": "t1", "token": "T1", "day": 1})) == \
        (409, "token_taken")
    assert code(c.post("/tokens", "O", {"team_id": "t9", "token": "X", "day": 1})) == \
        (404, "not_found")
    for bad in ({"role": "ops", "token": "X", "day": 1},
                {"role": "feed", "team_id": "t1", "token": "X", "day": 1},
                {"token": "X", "day": 1}):
        assert code(c.post("/tokens", "O", bad)) == (422, "validation_failed")
    assert c.get("/deployments/d1", "N1")[0] == 200


def test_plan_reference_and_rules(c):
    seed(c)
    assert c.post("/advisories", "F", {"advisory_id": "A2", "package": "libz", "ranges": [
        {"introduced": "1.0.0", "fixed": "2.0.0"}], "severity": 95, "likelihood": 0,
        "day": 3})[0] == 201
    status, body = c.post("/plans", "O", {"day": 7, "slots": 5})   # 7 mod 7 = 0: d1 in window
    assert status == 201
    # A2 weighs most; one upgrade per deployment and package, to the oldest closer of A2
    assert body["plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain",
                                         "package": "libz", "version": "2.0.0"}]
    assert code(c.post("/plans", "O", {"day": 7, "slots": 5})) == (409, "already_planned")
    assert c.post("/plans", "O", {"day": 8, "slots": 5})[1]["plan"]["upgrades"] == []


def test_crash_durability_and_export(c, tmp_path):
    seed(c)
    c.post("/plans", "O", {"day": 7, "slots": 1})
    before = c.call("GET", "/_test/export")[1]
    c.restart()
    assert c.call("GET", "/_test/export")[1] == before
    other = Client(tmp_path / "other")
    assert other.call("POST", "/_test/import", raw=before) == (204, None)
    assert other.call("GET", "/_test/export")[1] == before
    tampered = json.loads(before)
    tampered["state"]["highest_day"] = 99
    assert code(other.call("POST", "/_test/import", body=tampered)) == (422, "validation_failed")
    assert code(other.call("POST", "/_test/import", body={"x": 1})) == (422, "validation_failed")
    assert other.call("GET", "/_test/export")[1] == before


def test_torn_journal_tail(c):
    seed(c)
    log = c.directory / f"journal-{c.service.journal.generation}.log"
    with open(log, "ab") as f:
        f.write(b"deadbeef {\"t\":\"rel")
    c.restart()
    assert c.get("/summary", "O")[1]["open_exposures"] == 1


def test_bodies(c):
    assert code(c.post("/releases", "F", {"package": "libz", "version": "1.0.0", "day": True})) \
        == (422, "validation_failed")
    assert code(c.post("/releases", "F", {"package": "libz", "version": "1.0.0", "day": 1.0})) \
        == (422, "validation_failed")
    assert code(c.post("/releases", "F", {"package": "libz", "version": "1.0.0", "day": 0,
                                          "x": 1})) == (422, "validation_failed")
    assert code(c.call("POST", "/releases", "F", raw=b"{not json")) == (422, "validation_failed")
    assert code(c.post("/deployments/d1/changes", "O", {"day": 0})) == (422, "validation_failed")
    assert code(c.post("/deployments/d1/scans", "S", {"day": 0, "packages": [
        {"package": "a", "version": "1.0.0"}, {"package": "a", "version": "1.0.0"}]})) == \
        (422, "validation_failed")
    assert code(c.post("/deployments/d1/scans", "S", {"day": 0, "packages": [
        {"package": "a", "version": "1.0.0"}]})) == (409, "unknown_release")
    assert code(c.call("POST", "/_test/reset", body={**RESET, "ops_token": "F"})) == \
        (422, "validation_failed")
    assert code(c.get("/nowhere", "O")) == (404, "not_found")


def test_exposures_query_order(c):
    # R-7: query syntax (422) before the deployment lookup (404)
    assert code(c.get("/exposures", "O", "deployment_id=zz&limit=0")) == (422, "validation_failed")
    assert code(c.get("/exposures", "O", "bogus=1")) == (422, "validation_failed")
    assert code(c.get("/exposures", "O", "deployment_id=zz")) == (404, "not_found")
    assert code(c.get("/exposures", "O", "deployment_id=a%20b")) == (404, "not_found")


def test_non_json_constants(c):
    for raw in (b'{"package":"libz","version":"1.0.0","day":NaN}', b"[1,", b"\xff"):
        assert code(c.call("POST", "/releases", "F", raw=raw)) == (422, "validation_failed")


def test_guard_drops_rule3_breaks_and_tops_up(c):
    seed(c)
    calls = []

    def planner(day, slots, **kwargs):
        calls.append((day, slots, kwargs["policy"], len(kwargs["open_exposures"]["d1"])))
        libz = {"ecosystem": "plain", "package": "libz"}
        return [{"deployment_id": "d2", **libz, "version": "2.0.0"},   # not run there
                {"deployment_id": "d1", **libz, "version": "1.0.0"},   # not newer
                {"deployment_id": "d1", **libz, "version": "9.9.9"},   # not released
                {"deployment_id": "d1", "package": "libz", "version": "2.0.0"},   # no ecosystem
                {"deployment_id": "d1", **libz, "version": "1.2"},     # not a plain version
                "junk"]
    c.service.planner = planner
    status, body = c.post("/plans", "O", {"day": 7, "slots": 3})
    assert status == 201 and calls == [(7, 3, "reference", 1)]
    assert body["plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain",
                                         "package": "libz", "version": "1.2.0"}]


def test_planner_env(monkeypatch):
    from app.planning import policy_from_env  # pylint: disable=import-outside-toplevel
    monkeypatch.delenv("PLANNER", raising=False)
    assert policy_from_env() == "candidate"
    monkeypatch.setenv("PLANNER", "reference")
    assert policy_from_env() == "reference"
    monkeypatch.setenv("PLANNER", "bogus")
    with pytest.raises(ValueError):
        policy_from_env()


def test_export_import_transport_and_big_integers(c, tmp_path):
    seed(c)
    huge = 2 ** 70                       # beyond 64 bits: stays exact through export/import
    assert c.post("/releases", "F", {"package": "big", "version": "1.0.0", "day": huge})[0] == 201
    status, raw = c.call("GET", "/_test/export")
    assert status == 200 and isinstance(raw, bytes)
    assert c.call("GET", "/_test/export")[1] is raw            # unchanged state: same bytes
    other = Client(tmp_path / "other")
    # re-serialised in transit (other key order, whitespace): still this service's document
    resent = json.dumps(dict(reversed(list(json.loads(raw).items()))), indent=1).encode()
    assert other.call("POST", "/_test/import", raw=resent) == (204, None)
    assert other.call("GET", "/_test/export")[1] == raw
    assert other.get("/summary", "O")[1]["day"] == huge
    bumped = raw.replace(b'"highest_day":%d' % huge, b'"highest_day":%d' % (huge + 1), 1)
    assert bumped != raw
    assert code(other.call("POST", "/_test/import", raw=bumped)) == (422, "validation_failed")
    assert other.call("GET", "/_test/export")[1] == raw


def test_planner_reads_live_state_without_changing_it(c):
    seed(c)
    before = c.call("GET", "/_test/export")[1]
    seen = []

    def planner(day, slots, **kwargs):
        seen.append(kwargs)
        return []
    c.service.planner = planner
    c.post("/plans", "O", {"day": 7, "slots": 2})
    inputs = seen[0]
    assert inputs["releases"] == {("plain", "libz"): ["1.0.0", "1.1.0", "1.2.0", "2.0.0"]}
    assert inputs["deployments"]["d1"]["packages"] == {("plain", "libz"): "1.0.0"}
    assert inputs["frozen"] == set()
    assert inputs["open_exposures"]["d1"]["A1"]["deployment_id"] == "d1"
    after = json.loads(c.call("GET", "/_test/export")[1])["state"]
    for name in ("deployments", "advisories", "releases", "yanks", "freezes", "exposures"):
        assert after[name] == json.loads(before)["state"][name]


def test_plan_runs_off_the_loop_reads_pass_writes_wait(c, monkeypatch):
    import threading  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr("app.service.READ_WAIT", 0.01)    # a read gives up waiting at once
    seed(c)
    release = threading.Event()
    order = []

    def planner(day, slots, **kwargs):
        release.wait(5)
        order.append("planned")
        return []
    c.service.planner = planner

    async def scenario():
        svc = c.service
        ops = {"authorization": "Bearer O", "idempotency-key": "p"}
        plan = asyncio.create_task(svc.handle_async("POST", "/plans", "", ops,
                                                    b'{"day": 7, "slots": 1}'))
        await asyncio.sleep(0.05)
        status, _ = await svc.handle_async("GET", "/summary", "", {"authorization": "Bearer O"}, b"")
        order.append(f"read {status}")
        write = asyncio.create_task(svc.handle_async(
            "POST", "/plans", "", {**ops, "idempotency-key": "q"}, b'{"day": 7, "slots": 1}'))
        await asyncio.sleep(0.05)
        assert not write.done()                    # a write waits for the plan
        release.set()
        first, second = await plan, await write
        order.append("done")
        return first, second

    first, second = asyncio.run(scenario())
    assert order == ["read 200", "planned", "done"]
    assert first[0] == 201 and first[1]["plan"]["upgrades"]          # topped up by the guard
    assert code(second) == (409, "already_planned")


@pytest.mark.parametrize("policy", ["reference", "candidate"])
def test_real_planner_runs_through_the_core(tmp_path, caplog, policy):
    """The real app.planner.make_plan, fed by planning.planner_input, must run without an
    exception under both PLANNER values: the guard's fallback would otherwise hide it."""
    planner = load_planner()
    assert planner is not None
    returned = []

    def real(*args, **kwargs):
        upgrades = planner(*args, **kwargs)          # an exception here fails the test below
        returned.append(upgrades)
        return upgrades
    client = Client(tmp_path, policy)
    assert client.call("POST", "/_test/reset", body=RESET) == (204, None)
    seed(client)
    client.post("/advisories", "F", {"advisory_id": "A2", "package": "libz", "ranges": [
        {"introduced": None, "fixed": "2.0.0"}], "severity": 95, "likelihood": 500, "day": 3})
    client.service.planner = real
    with caplog.at_level("WARNING", logger="exposure.planning"):
        for day, slots in ((7, 1), (10, 5), (14, 1000)):
            status, body = client.post("/plans", "O", {"day": day, "slots": slots})
            assert status == 201, body
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")], caplog.text
    assert not [r for r in caplog.records if "dropped upgrade" in r.getMessage()], caplog.text
    assert len(returned) == 3 and returned[0], returned
