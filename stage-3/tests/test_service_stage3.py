"""Focused tests of the stage-3 core: requirements on releases, `via`, rules 3 and 4 over a
deployment's upgrades together, reads of the past (`as_of`), and the stage-2 upgrade (in
process, no HTTP)."""
from __future__ import annotations

import json
import shutil

import pytest

from test_service import RESET, Client, code  # pylint: disable=import-error
from test_service_stage2 import FIXTURES, WINDOWS_ALL, advisory, scan  # pylint: disable=import-error


@pytest.fixture
def c(tmp_path):
    client = Client(tmp_path)
    client.service.planner = None            # the guard alone: the starting policy
    reset = {**RESET, "deployments": [
        {"deployment_id": d, "team_id": "t1", "criticality": 3, "windows": WINDOWS_ALL}
        for d in ("d1", "d2")]}
    assert client.call("POST", "/_test/reset", body=reset) == (204, None)
    return client


def release(c, package, version, day=0, requires=None, ecosystem="wren"):
    body = {"ecosystem": ecosystem, "package": package, "version": version, "day": day}
    if requires is not None:
        body["requires"] = [{"package": p, "range": {"introduced": low, "fixed": high}}
                            for p, low, high in requires]
    return c.post("/releases", "F", body)


def spec_example(c, ecosystem="plain"):
    """Stage 3, "Plans": libz, api and worker at 1.0.0; both clients require libz below 1.1.0;
    an advisory covers libz below 1.1.0; api 2.0.0 needs libz 1.1.0 or newer, worker 2.0.0
    needs libz from 1.1.0 below 2.0.0."""
    for name in ("libz", "api", "worker"):
        release(c, name, "1.0.0", requires=None if name == "libz" else [("libz", None, "1.1.0")],
                ecosystem=ecosystem)
    release(c, "libz", "1.1.0", ecosystem=ecosystem)
    release(c, "libz", "2.0.0", ecosystem=ecosystem)
    release(c, "api", "2.0.0", requires=[("libz", "1.1.0", None)], ecosystem=ecosystem)
    release(c, "worker", "2.0.0", requires=[("libz", "1.1.0", "2.0.0")], ecosystem=ecosystem)
    scan(c, "d1", [(ecosystem, n, "1.0.0") for n in ("api", "libz", "worker")])
    advisory(c, "A1", ecosystem, "libz", None, "1.1.0")


def upgrades(c, day, slots):
    status, body = c.post("/plans", "O", {"day": day, "slots": slots})
    assert status == 201, body
    return sorted((u["deployment_id"], u["package"], u["version"])
                  for u in body["plan"]["upgrades"])


def test_release_shows_requires(c):
    assert release(c, "app", "2.1.0", 3, [("libz", "1.2.0", "2.0.0")]) == (201, {"release": {
        "ecosystem": "wren", "package": "app", "version": "2.1.0", "day": 3,
        "requires": [{"package": "libz", "range": {"introduced": "1.2.0", "fixed": "2.0.0"}}]}})
    assert release(c, "libz", "1.0.0", 3)[1]["release"]["requires"] == []
    c.restart()
    assert c.service.state.requires_of(("wren", "app"), "2.1.0") == \
        [{"package": "libz", "range": {"introduced": "1.2.0", "fixed": "2.0.0"}}]


def test_via_names_top_level_packages(c):
    spec_example(c)
    rows = c.get("/exposures", "O")[1]["exposures"]
    assert [(r["package"], r["via"]) for r in rows] == [("libz", ["api", "worker"])]
    # a scan that drops the worker: only the api brings libz in
    scan(c, "d1", [("plain", "api", "1.0.0"), ("plain", "libz", "1.0.0")], day=3)
    assert c.get("/exposures", "O")[1]["exposures"][0]["via"] == ["api"]


def test_rule4_set_from_the_spec_example(c):
    spec_example(c)
    assert upgrades(c, 3, 2) == []                 # no set fits in two slots
    assert upgrades(c, 4, 3) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0"),
                                 ("d1", "worker", "2.0.0")]


def test_guard_drops_a_planner_set_that_breaks_a_requirement(c):
    spec_example(c)
    seen = []

    def planner(day, slots, **kwargs):
        seen.append(kwargs["requires"])
        return [{"deployment_id": "d1", "ecosystem": "plain", "package": p, "version": v}
                for p, v in (("api", "2.0.0"), ("libz", "2.0.0"), ("worker", "2.0.0"))]
    c.service.planner = planner
    # libz 2.0.0 breaks worker 2.0.0: the planner's set goes, the guard's own set comes in
    assert upgrades(c, 3, 3) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0"),
                                 ("d1", "worker", "2.0.0")]
    assert list(seen[0][("plain", "api")].values()) == [            # R3-10
        [(("plain", "libz"), {"introduced": None, "fixed": "1.1.0"})],
        [(("plain", "libz"), {"introduced": "1.1.0", "fixed": None})]]


def test_guard_keeps_a_planner_set_that_holds(c):
    spec_example(c, "wren")
    scan(c, "d2", [("wren", n, "1.0.0") for n in ("api", "libz", "worker")], day=2)

    def planner(day, slots, **kwargs):
        return [{"deployment_id": d, "ecosystem": "wren", "package": p, "version": v}
                for d in ("d1", "d2")
                for p, v in (("api", "2.0.0"), ("libz", "1.1.0"), ("worker", "2.0.0"))]
    c.service.planner = planner
    # wren upgrades to one version share a slot: both deployments in three slots
    assert len(upgrades(c, 3, 3)) == 6


def test_single_upgrade_that_breaks_a_requirement_is_not_added(c):
    release(c, "libz", "1.0.0")
    release(c, "libz", "1.1.0")
    release(c, "app", "1.0.0", requires=[("libz", None, "1.1.0")])
    scan(c, "d1", [("wren", "app", "1.0.0"), ("wren", "libz", "1.0.0")])
    advisory(c, "A1", "wren", "libz", None, "1.1.0")
    assert upgrades(c, 3, 5) == []                 # app has no newer release to mend it


def test_as_of_reads_of_the_past(c):
    release(c, "libz", "1.0.0")
    release(c, "libz", "1.1.0")
    release(c, "libz", "2.0.0")
    scan(c, "d1", [("wren", "libz", "1.0.0")], day=1)
    advisory(c, "A1", "wren", "libz", None, "2.0.0", day=2, severity=80)
    c.post("/deployments/d1/changes", "O", {"day": 4, "criticality": 5, "windows": [1]})
    scan(c, "d1", [("wren", "libz", "1.1.0")], day=5)
    scan(c, "d1", [("wren", "libz", "2.0.0")], day=7)
    assert c.get("/exposures", "O")[1]["exposures"] == []
    past = c.get("/exposures", "O", "as_of=5")[1]["exposures"]
    assert [(r["version"], r["opened_day"]) for r in past] == [("1.1.0", 2)]
    assert c.get("/exposures", "O", "as_of=4")[1]["exposures"][0]["version"] == "1.0.0"
    assert c.get("/exposures", "O", "as_of=1")[1]["exposures"] == []
    assert c.get("/summary", "O", "as_of=3")[1]["day"] == 3
    assert c.get("/summary", "O", "as_of=3")[1]["open_exposures"] == 1
    assert c.get("/summary", "O", "as_of=7")[1] == c.get("/summary", "O")[1]
    d1 = c.get("/deployments/d1", "O", "as_of=3")[1]["deployment"]
    assert (d1["criticality"], d1["windows"], d1["last_scan_day"]) == (3, WINDOWS_ALL, 1)
    assert d1["packages"] == [{"ecosystem": "wren", "package": "libz", "version": "1.0.0"}]
    assert c.get("/deployments/d1", "O", "as_of=0")[1]["deployment"]["last_scan_day"] is None
    assert c.get("/deployments/d1", "O", "as_of=6")[1]["deployment"]["criticality"] == 5
    for bad in ("as_of=8", "as_of=-1", "as_of=x", "as_of=1&as_of=2"):
        assert code(c.get("/exposures", "O", bad)) == (422, "validation_failed"), bad
        assert code(c.get("/summary", "O", bad)) == (422, "validation_failed"), bad
    # the past survives a restart and an export and import
    reads = [c.get(path, "O", f"as_of={d}")[1] for d in range(8)
             for path in ("/exposures", "/summary", "/deployments/d1")]
    c.restart()
    assert [c.get(path, "O", f"as_of={d}")[1] for d in range(8)
            for path in ("/exposures", "/summary", "/deployments/d1")] == reads
    doc = c.call("GET", "/_test/export")[1]
    assert c.call("POST", "/_test/import", raw=doc) == (204, None)
    assert [c.get(path, "O", f"as_of={d}")[1] for d in range(8)
            for path in ("/exposures", "/summary", "/deployments/d1")] == reads


def test_reset_starts_the_quarter_over_with_history(c):
    """R3-7: a reset after an import with a floor starts history at day 0 again."""
    assert c.call("POST", "/_test/import",
                  raw=(FIXTURES / "stage2-export.json").read_bytes()) == (204, None)
    assert code(c.get("/summary", "O", "as_of=0")) == (422, "validation_failed")
    assert c.call("POST", "/_test/reset", body=RESET) == (204, None)
    assert c.service.state.history_from == 0 and not c.service.state.day_summaries
    assert c.get("/summary", "O", "as_of=0")[1]["day"] == 0


def test_as_of_checked_after_limit_and_after(c):
    assert code(c.get("/exposures", "O", "limit=0&as_of=99")) == (422, "validation_failed")
    assert code(c.get("/exposures", "O", "as_of=0&deployment_id=nope"))[0] == 404


def _replay_stage2_answers(client: Client) -> None:
    """Every completed stage-2 response, success or refusal, comes back as the very bytes the
    accepted stage-2 build sent (stage 3, "Upgrades")."""
    for a in json.loads((FIXTURES / "stage2-answers.json").read_text()):
        token = "T1b" if a["token"] == "T1" else a["token"]
        status, _ = client.post(a["path"], token, a["body"], key=a["key"])
        assert (status, client.sent) == (a["status"], a["sent"].encode("utf-8")), a["key"]


def _past_and_present(client: Client) -> list:
    return [client.get(path, "O", query)[1]
            for path in ("/exposures", "/summary", "/deployments/d1", "/deployments/d2")
            for query in ("", "as_of=8")]


def test_import_of_a_stage2_export(tmp_path):
    raw = (FIXTURES / "stage2-export.json").read_bytes()
    assert json.loads(raw)["version"] == 2
    client = Client(tmp_path / "a")
    assert client.call("POST", "/_test/import", raw=raw) == (204, None)
    _replay_stage2_answers(client)
    rows = client.get("/exposures", "O")[1]["exposures"]
    assert [(r["deployment_id"], r["package"], r["version"], r["via"]) for r in rows] == \
        [("d1", "libz", "1.1.0", ["libz"]), ("d2", "libz", "1.0.0", ["libz"])]
    # the past starts at the document's highest day
    assert client.service.state.history_from == 8
    assert code(client.get("/exposures", "O", "as_of=7")) == (422, "validation_failed")
    assert code(client.get("/summary", "O", "as_of=7")) == (422, "validation_failed")
    assert code(client.get("/deployments/d1", "O", "as_of=7")) == (422, "validation_failed")
    seen = _past_and_present(client)
    assert seen[0] == seen[1] and seen[2] == seen[3]
    # the quarter goes on in stage-3 shapes, and the past keeps the history_from bound
    assert release(client, "libz", "2.1.0", 9, [("zz", None, None)])[1]["release"]["requires"] \
        == [{"package": "zz", "range": {"introduced": None, "fixed": None}}]
    again = Client(tmp_path / "b")
    assert again.call("POST", "/_test/import",
                      raw=client.call("GET", "/_test/export")[1]) == (204, None)
    assert again.service.state.history_from == 8
    assert _past_and_present(again) == _past_and_present(client)
    _replay_stage2_answers(again)


def test_start_on_a_stage2_data_directory(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(FIXTURES / "stage2-data", data)
    client = Client(data)
    _replay_stage2_answers(client)
    imported = Client(tmp_path / "imported")
    imported.call("POST", "/_test/import", raw=(FIXTURES / "stage2-export.json").read_bytes())
    assert client.call("GET", "/_test/export")[1] == imported.call("GET", "/_test/export")[1]
    assert json.loads((data / "snapshot.json").read_bytes())["version"] == 3
    assert client.service.state.history_from == 8


def test_start_on_an_earlier_data_directory_starts_history(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(FIXTURES / "stage1-data", data)
    client = Client(data)
    state = client.service.state
    assert state.history_from == state.highest_day and not state.day_summaries


def _brute_force(state, running, moved):
    """Rule 3 as the spec states it: every requirement of or on a moved package holds."""
    from app.requires import holds, needs_of  # pylint: disable=import-outside-toplevel
    for holder, version in running.items():
        for required, pair in needs_of(state.needs, holder, version):
            if (holder in moved or required in moved) and not holds(running, required, pair):
                return True
    return False


def test_breaks_agrees_with_the_rule_on_random_sets(c):
    import random  # pylint: disable=import-outside-toplevel
    from app.planning import Plan  # pylint: disable=import-outside-toplevel
    rng = random.Random(3)
    names = [f"p{i}" for i in range(6)]
    versions = ["1.0.0", "1.1.0", "2.0.0", "3.0.0"]
    for name in names:
        for version in versions:
            others = rng.sample([n for n in names if n != name], rng.randint(0, 3))
            release(c, name, version, requires=[
                (o, rng.choice([None, "1.0.0", "1.1.0"]), rng.choice([None, "2.0.0", "3.0.0"]))
                for o in others])
    scan(c, "d1", [("wren", n, "1.0.0") for n in names[:5]])
    state = c.service.state
    for _ in range(1500):
        plan = Plan(state, 3, 100)
        plan.moves["d1"] = {("wren", n): rng.choice(versions[1:])
                            for n in rng.sample(names[:5], rng.randint(0, 2))}
        chosen = [(("wren", n), rng.choice(list(state.released[("wren", n)])))
                  for n in rng.sample([n for n in names[:5] if ("wren", n) not in
                                       plan.moves["d1"]], rng.randint(1, 2))]
        before = {**state.deployments["d1"]["packages"], **plan.moves["d1"]}
        if _brute_force(state, before, set(plan.moves["d1"])):
            continue                  # a plan never holds moves that break rule 3 already
        running = {**before, **{p: state.released[p][k] for p, k in chosen}}
        moved = set(plan.moves["d1"]) | {p for p, _ in chosen}
        assert (plan.breaks("d1", chosen) is not None) == _brute_force(state, running, moved)


def test_a_plan_is_durable_when_its_answer_is_ready(c):
    """The plan's commit is written and synced before the answer, without queueing behind
    reads for a group flush; a restart keeps it."""
    import asyncio  # pylint: disable=import-outside-toplevel
    spec_example(c)
    journal = c.service.journal
    status, _ = asyncio.run(c.service.handle_async(
        "POST", "/plans", "", {"authorization": "Bearer O", "idempotency-key": "p1"},
        json.dumps({"day": 3, "slots": 3}).encode()))
    assert status == 201 and not journal.pending and journal.durable == journal.appended
    c.restart()
    assert c.service.state.plans[3]["slots"] == 3
