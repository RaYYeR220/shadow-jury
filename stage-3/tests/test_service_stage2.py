"""Focused tests of the stage-2 core: ecosystems, the same version, yanks, freezes, slots, the
stage-1 import and the dashboard route (in process, no HTTP)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from test_service import RESET, Client, code  # pylint: disable=import-error

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WINDOWS_ALL = list(range(7))


@pytest.fixture
def c(tmp_path):
    client = Client(tmp_path)
    client.service.planner = None            # the guard alone: the starting policy
    reset = {**RESET, "deployments": [
        {"deployment_id": d, "team_id": "t1" if d != "d4" else "t2", "criticality": 3,
         "windows": WINDOWS_ALL} for d in ("d1", "d2", "d3", "d4")]}
    assert client.call("POST", "/_test/reset", body=reset) == (204, None)
    return client


def release(c, ecosystem, package, version, day=0):
    body = {"package": package, "version": version, "day": day}
    if ecosystem is not None:
        body["ecosystem"] = ecosystem
    return c.post("/releases", "F", body)


def scan(c, deployment, packages, day=1):
    return c.post(f"/deployments/{deployment}/scans", "S", {"day": day, "packages": [
        {"ecosystem": e, "package": p, "version": v} for e, p, v in packages]})


def advisory(c, advisory_id, ecosystem, package, introduced, fixed, day=2, severity=50):
    return c.post("/advisories", "F", {
        "advisory_id": advisory_id, "ecosystem": ecosystem, "package": package,
        "ranges": [{"introduced": introduced, "fixed": fixed}], "severity": severity,
        "likelihood": 100, "day": day})


def test_a_package_is_its_ecosystem_and_name(c):
    assert release(c, None, "libz", "1.0.0") == \
        (201, {"release": {"ecosystem": "plain", "package": "libz", "version": "1.0.0", "day": 0,
                           "requires": []}})
    assert release(c, "crane", "libz", "1.0")[0] == 201
    assert release(c, "wren", "libz", "1.0.0")[0] == 201       # same text, another package
    status, body = scan(c, "d1", [("wren", "libz", "1.0.0"), ("crane", "libz", "1.0"),
                                  ("plain", "libz", "1.0.0")])
    assert status == 200
    # ordered by ecosystem name, then package name (R2.6)
    assert body["deployment"]["packages"] == [
        {"ecosystem": "crane", "package": "libz", "version": "1.0"},
        {"ecosystem": "plain", "package": "libz", "version": "1.0.0"},
        {"ecosystem": "wren", "package": "libz", "version": "1.0.0"}]
    assert code(scan(c, "d2", [("heron", "libz", "1.0")])) == (409, "unknown_release")
    advisory(c, "A1", "crane", "libz", None, "2.0")
    exposures = c.get("/exposures", "O")[1]["exposures"]
    assert [(e["advisory_id"], e["ecosystem"], e["package"]) for e in exposures] == \
        [("A1", "crane", "libz")]
    assert c.get("/advisories/A1", "O")[1]["advisory"]["ecosystem"] == "crane"


def test_exposures_by_ecosystem(c):
    for e, v in (("plain", "1.0.0"), ("wren", "1.0.0"), ("heron", "1.0")):
        release(c, e, "libz", v)
    for d in ("d1", "d2", "d3"):
        scan(c, d, [("plain", "libz", "1.0.0"), ("wren", "libz", "1.0.0")])
    advisory(c, "AP", "plain", "libz", None, None)
    advisory(c, "AW", "wren", "libz", None, None)
    every = c.get("/exposures", "O")[1]["exposures"]
    assert len(every) == 6
    wren = c.get("/exposures", "O", "ecosystem=wren")[1]
    assert [(e["deployment_id"], e["advisory_id"]) for e in wren["exposures"]] == \
        [("d1", "AW"), ("d2", "AW"), ("d3", "AW")]
    page = c.get("/exposures", "O", "ecosystem=wren&limit=1&after=d1/AW")[1]
    assert [e["deployment_id"] for e in page["exposures"]] == ["d2"] and page["has_more"]
    assert c.get("/exposures", "O", "ecosystem=heron")[1] == {"exposures": [], "has_more": False}
    assert c.get("/exposures", "T1", "ecosystem=plain&deployment_id=d2")[1]["exposures"][0][
        "advisory_id"] == "AP"
    for bad in ("ecosystem=", "ecosystem=npm", "ecosystem=wren&ecosystem=plain"):
        assert code(c.get("/exposures", "O", bad)) == (422, "validation_failed")
    # closing one ecosystem's exposure leaves the other's index right
    scan(c, "d1", [("wren", "libz", "1.0.0")], day=3)
    assert [e["advisory_id"] for e in c.get("/exposures", "O", "ecosystem=plain")[1][
        "exposures"]] == ["AP", "AP"]


def test_the_same_version_however_written(c):
    assert release(c, "heron", "libz", "2.0")[0] == 201
    assert code(release(c, "heron", "libz", "2.0.0")) == (409, "already_released")
    assert release(c, "wren", "libz", "1.0.0+b1")[0] == 201
    assert code(release(c, "wren", "libz", "1.0.0+b2")) == (409, "already_released")
    assert release(c, "crane", "libz", "1.2")[0] == 201
    assert code(release(c, "crane", "libz", "1.2-0")) == (409, "already_released")
    # a scan may write a released version another way; records keep its text
    status, body = scan(c, "d1", [("heron", "libz", "2.0.0"), ("crane", "libz", "01.2-0")])
    assert status == 200
    assert [p["version"] for p in body["deployment"]["packages"]] == ["01.2-0", "2.0.0"]
    advisory(c, "A1", "heron", "libz", "2.0", "2.1")
    assert c.get("/exposures", "O")[1]["exposures"][0]["version"] == "2.0.0"


def test_yanks(c):
    release(c, "heron", "libz", "2.0")
    body = {"ecosystem": "heron", "package": "libz", "version": "2.0.0", "day": 9}
    first = c.post("/yanks", "F", body, key="y")
    assert first == (200, {"yank": {"ecosystem": "heron", "package": "libz", "version": "2.0",
                                    "day": 9}})
    assert c.post("/yanks", "F", body, key="y") == first                  # a retry
    assert code(c.post("/yanks", "F", body)) == (409, "already_yanked")
    assert code(c.post("/yanks", "F", {**body, "version": "2.1"})) == (409, "unknown_release")
    assert code(c.post("/yanks", "F", {**body, "ecosystem": "crane"})) == (409, "unknown_release")
    assert code(c.post("/yanks", "F", {**body, "day": 8})) == (409, "stale_time")
    assert code(c.post("/yanks", "F", {**body, "version": "2.0-1"})) == (422, "validation_failed")
    assert code(c.post("/yanks", "O", body)) == (403, "forbidden")
    assert code(c.post("/yanks", "F", body, key=False)) == (422, "validation_failed")
    # a plain yank without an ecosystem
    release(c, None, "zz", "1.0.0", day=9)
    assert c.post("/yanks", "F", {"package": "zz", "version": "1.0.0", "day": 9})[1] == \
        {"yank": {"ecosystem": "plain", "package": "zz", "version": "1.0.0", "day": 9}}
    # a scan may still report a yanked release
    assert scan(c, "d1", [("heron", "libz", "2.0")], day=9)[0] == 200


def test_no_plan_upgrades_to_a_yanked_release(c):
    for v in ("1.0", "1.1", "1.2"):
        release(c, "heron", "libz", v)
    scan(c, "d1", [("heron", "libz", "1.0")])
    advisory(c, "A1", "heron", "libz", None, "1.1")
    c.post("/yanks", "F", {"ecosystem": "heron", "package": "libz", "version": "1.1", "day": 3})
    upgrades = c.post("/plans", "O", {"day": 3, "slots": 5})[1]["plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", "ecosystem": "heron", "package": "libz",
                         "version": "1.2"}]


def test_freezes(c):
    body = {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}
    first = c.post("/freezes", "T1", body, key="f")
    assert first == (201, {"freeze": body})
    assert c.post("/freezes", "T1", body, key="f") == first
    assert c.post("/freezes", "O", {**body, "deployment_id": "d4"})[0] == 201
    # another team's deployment, or an unknown one: 404, a state check kept for retries (R2-6)
    refused = c.post("/freezes", "T1", {**body, "deployment_id": "d4"}, key="g")
    assert code(refused) == (404, "not_found")
    assert c.post("/freezes", "T1", {**body, "deployment_id": "d4"}, key="g") == refused
    assert code(c.post("/freezes", "O", {**body, "deployment_id": "nope"})) == (404, "not_found")
    for bad in ({**body, "from": 9}, {**body, "until": 11}, {**body, "extra": 1},
                {**body, "deployment_id": ""}, {**body, "from": True}):
        assert code(c.post("/freezes", "O", bad)) == (422, "validation_failed")
    assert code(c.post("/freezes", "F", body)) == (403, "forbidden")
    assert code(c.post("/freezes", "O", {**body, "day": 9, "from": 9})) == (409, "stale_time")
    # 422 comes before the lookup: a bad body for an unknown deployment
    assert code(c.post("/freezes", "O", {**body, "deployment_id": "nope", "from": 1})) == \
        (422, "validation_failed")


def test_a_frozen_deployment_gets_no_upgrade(c):
    release(c, "plain", "libz", "1.0.0")
    release(c, "plain", "libz", "2.0.0")
    scan(c, "d1", [("plain", "libz", "1.0.0")])
    scan(c, "d2", [("plain", "libz", "1.0.0")])
    advisory(c, "A1", "plain", "libz", None, "2.0.0")
    c.post("/freezes", "O", {"deployment_id": "d1", "from": 4, "until": 5, "day": 3})

    def planned(day):
        return [u["deployment_id"] for u in
                c.post("/plans", "O", {"day": day, "slots": 5})[1]["plan"]["upgrades"]]
    assert planned(4) == ["d2"]
    assert planned(5) == ["d2"]
    assert planned(6) == ["d1", "d2"]
    c.restart()                               # freezes are durable
    assert c.service.state.frozen_on(5) == {"d1"}


def test_slots_are_shared_by_one_package_and_version(c):
    for e, v in (("heron", "1.0"), ("heron", "2.0"), ("heron", "2.1"), ("crane", "1.0"),
                 ("crane", "2.0"), ("plain", "1.0.0"), ("plain", "2.0.0")):
        release(c, e, "libz", v)
    for d in ("d1", "d2", "d3", "d4"):
        scan(c, d, [("heron", "libz", "1.0"), ("crane", "libz", "1.0"),
                    ("plain", "libz", "1.0.0")])
    advisory(c, "AH", "heron", "libz", None, "2.0", severity=90)
    advisory(c, "AC", "crane", "libz", None, "2.0", severity=70)
    advisory(c, "AP", "plain", "libz", None, "2.0.0", severity=10)
    upgrades = c.post("/plans", "O", {"day": 3, "slots": 2})[1]["plan"]["upgrades"]
    # heron libz 2.0 on four deployments: one slot; crane libz 2.0: a second; plain: none left
    assert sorted((u["ecosystem"], u["deployment_id"]) for u in upgrades) == \
        [("crane", d) for d in ("d1", "d2", "d3", "d4")] + \
        [("heron", d) for d in ("d1", "d2", "d3", "d4")]
    plain = c.post("/plans", "O", {"day": 4, "slots": 1})[1]["plan"]["upgrades"]
    assert len(plain) == 4 and {u["ecosystem"] for u in plain} == {"heron"}


def test_guard_joins_shared_slots_when_full(c):
    """R2-5: the planner fills the only slot with heron libz 2.0 on d1; the guard adds the same
    upgrade wherever it closes an exposure, at no slot cost, and drops what breaks rule 3."""
    for v in ("1.0", "2.0", "3.0"):
        release(c, "heron", "libz", v)
    for d in ("d1", "d2", "d3"):
        scan(c, d, [("heron", "libz", "1.0")])
    advisory(c, "A1", "heron", "libz", None, "2.0")
    c.post("/yanks", "F", {"ecosystem": "heron", "package": "libz", "version": "3.0", "day": 3})
    c.post("/freezes", "O", {"deployment_id": "d3", "from": 3, "until": 3, "day": 3})
    libz = {"ecosystem": "heron", "package": "libz"}
    c.service.planner = lambda day, slots, **kw: [
        {"deployment_id": "d2", **libz, "version": "3.0"},        # yanked
        {"deployment_id": "d3", **libz, "version": "2.0"},        # frozen
        {"deployment_id": "d1", **libz, "version": "2.0.0"},      # kept, written as released
        {"deployment_id": "d1", **libz, "version": "2.0"}]        # a second upgrade of d1 libz
    upgrades = c.post("/plans", "O", {"day": 3, "slots": 1})[1]["plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", **libz, "version": "2.0"},
                        {"deployment_id": "d2", **libz, "version": "2.0"}]


def test_plain_upgrades_take_a_slot_each(c):
    release(c, "plain", "libz", "1.0.0")
    release(c, "plain", "libz", "2.0.0")
    for d in ("d1", "d2", "d3"):
        scan(c, d, [("plain", "libz", "1.0.0")])
    advisory(c, "A1", "plain", "libz", None, "2.0.0")
    upgrades = c.post("/plans", "O", {"day": 3, "slots": 2})[1]["plan"]["upgrades"]
    assert [u["deployment_id"] for u in upgrades] == ["d1", "d2"]


def test_export_import_round_trip_with_stage2_records(c, tmp_path):
    release(c, "wren", "libz", "1.0.0-rc.1")
    release(c, "wren", "libz", "1.0.0")
    scan(c, "d1", [("wren", "libz", "1.0.0-rc.1")])
    advisory(c, "A1", "wren", "libz", None, "1.0.0")
    c.post("/yanks", "F", {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 3})
    c.post("/freezes", "O", {"deployment_id": "d2", "from": 4, "until": 9, "day": 3})
    c.post("/plans", "O", {"day": 3, "slots": 1})
    status, raw = c.call("GET", "/_test/export")
    doc = json.loads(raw)
    assert status == 200 and doc["version"] == 3 and doc["format"] == "exposure-state"
    other = Client(tmp_path / "other")
    assert other.call("POST", "/_test/import", raw=raw) == (204, None)
    assert other.call("GET", "/_test/export")[1] == raw
    assert other.service.state.frozen_on(5) == {"d2"}
    assert code(other.post("/yanks", "F", {"ecosystem": "wren", "package": "libz",
                                           "version": "1.0.0+x", "day": 3}, key="new")) == \
        (409, "already_yanked")
    c.restart()
    assert c.call("GET", "/_test/export")[1] == raw


NEW_TOKENS = {"T1": "T1b", "S": "S2"}       # tokens the fixture's quarter replaced


def _replay_stage1_answers(client: Client) -> None:
    """Every completed stage-1 response, success or refusal, of every recorded endpoint, comes
    back as the very bytes stage 1 sent (R2.26, R2-7)."""
    answers = json.loads((FIXTURES / "stage1-answers.json").read_text())
    assert {a["path"].split("/")[1] for a in answers} == {
        "releases", "advisories", "deployments", "tokens", "plans"}
    for a in answers:
        status, _ = client.post(a["path"], NEW_TOKENS.get(a["token"], a["token"]), a["body"],
                                key=a["key"])
        assert (status, client.sent) == (a["status"], a["sent"].encode("utf-8")), a["key"]


def test_import_of_a_stage1_export(tmp_path):
    """R2-7: a document the accepted stage-1 build exported imports; every package is plain;
    responses completed before the export replay exactly as stage 1 wrote them."""
    raw = (FIXTURES / "stage1-export.json").read_bytes()
    client = Client(tmp_path)
    assert client.call("POST", "/_test/import", raw=raw) == (204, None)
    _replay_stage1_answers(client)
    state = client.service.state
    assert state.deployments["d1"]["packages"] == {("plain", "libz"): "1.0.0",
                                                   ("plain", "zlib"): "0.9.0"}
    assert client.get("/exposures", "O")[1]["exposures"][0]["ecosystem"] == "plain"
    assert client.get("/summary", "O")[1]["day"] == 8
    # and again after a stage-2 export and import of that state
    again = Client(tmp_path / "again")
    assert again.call("POST", "/_test/import",
                      raw=client.call("GET", "/_test/export")[1]) == (204, None)
    _replay_stage1_answers(again)
    again.restart()
    _replay_stage1_answers(again)
    # the quarter goes on, in stage-2 shapes
    assert release_plain(client, "libz", "2.1.0", 8)[1] == \
        {"release": {"ecosystem": "plain", "package": "libz", "version": "2.1.0", "day": 8,
                     "requires": []}}
    assert client.sent == b'{"release":{"ecosystem":"plain","package":"libz","version":"2.1.0",' \
        b'"day":8,"requires":[]}}'
    exported = json.loads(client.call("GET", "/_test/export")[1])
    assert exported["version"] == 3
    # tampering with the stage-1 document is refused, and changes nothing
    before = client.call("GET", "/_test/export")[1]
    tampered = json.loads(raw)
    tampered["state"]["highest_day"] = 99
    assert code(client.call("POST", "/_test/import", body=tampered)) == (422, "validation_failed")
    wrong_version = {**json.loads(raw), "version": 4}
    assert code(client.call("POST", "/_test/import", body=wrong_version)) == \
        (422, "validation_failed")
    assert client.call("GET", "/_test/export")[1] == before


def release_plain(client, package, version, day):
    return client.post("/releases", "F", {"package": package, "version": version, "day": day})


def test_start_on_a_stage1_data_directory(tmp_path):
    """A stage-2 service started on a stage-1 snapshot and journal continues from them."""
    data = tmp_path / "data"
    shutil.copytree(FIXTURES / "stage1-data", data)
    client = Client(data)
    _replay_stage1_answers(client)
    imported = Client(tmp_path / "imported")
    imported.call("POST", "/_test/import", raw=(FIXTURES / "stage1-export.json").read_bytes())
    assert client.call("GET", "/_test/export")[1] == imported.call("GET", "/_test/export")[1]
    snapshot = json.loads((data / "snapshot.json").read_bytes())
    assert snapshot["version"] == 3                 # rewritten at start-up


def test_dashboard_route(c, tmp_path, monkeypatch):
    from app import service as service_module  # pylint: disable=import-outside-toplevel
    page = tmp_path / "dashboard.html"
    page.write_bytes(b"<!doctype html><title>ops</title>")
    monkeypatch.setattr(service_module, "DASHBOARD_FILE", page)
    c.restart()
    status, payload = c.get("/dashboard", None)
    assert status == 200 and payload.body == page.read_bytes()
    headers = dict(payload.headers)
    assert headers[b"content-type"] == b"text/html; charset=utf-8"
    assert b"connect-src 'self'" in headers[b"content-security-policy"]
    assert code(c.call("POST", "/dashboard", "O", body={})) == (405, "method_not_allowed")
