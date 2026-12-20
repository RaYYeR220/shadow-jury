"""Tests of the plan's decisions (app/planner.py), stages 2 and 3: the starting policy and the candidate
policy, with packages in ecosystems, shared slots, yanked releases (left out of `releases` by the
core) and frozen deployments.

The tests give the planner their own version order (`order` below), so they test decisions,
not the version parser: `plain` is MAJOR.MINOR.PATCH; the other ecosystems here use only
dot-separated numbers, compared with trailing zeros dropped (as `heron` does), so `2.0` and
`2.0.0` are the same version.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import planner  # noqa: E402
from app.planner import make_plan  # noqa: E402
from app.rules import fix_by, weight  # noqa: E402

POLICIES = ("reference", "candidate")


def order(eco, text):
    numbers = tuple(int(n) for n in text.split("."))
    if eco == "plain":
        assert len(numbers) == 3
        return numbers
    while numbers and numbers[-1] == 0:
        numbers = numbers[:-1]
    return numbers


@pytest.fixture(autouse=True)
def _order():
    planner.set_order(order)
    yield
    planner.set_order(None)


def P(name):
    """`libz` is plain libz; `heron:libz` is libz in heron."""
    return tuple(name.split(":")) if ":" in name else ("plain", name)


def N(pk):
    return pk[1] if pk[0] == "plain" else f"{pk[0]}:{pk[1]}"


def deps(**rows):
    """deps(d1=(criticality, windows, {name: version}), ...)"""
    return {d: {"criticality": c, "windows": list(w), "packages": {P(n): v for n, v in p.items()}}
            for d, (c, w, p) in rows.items()}


def rels(**named):
    return {P(n.replace("__", ":")): sorted(vs, key=lambda t, n=n: order(P(n.replace("__", ":"))[0], t))
            for n, vs in named.items()}


def rng(introduced, fixed):
    return {"introduced": introduced, "fixed": fixed}


def adv(package, ranges, severity=50, exploited_day=None, likelihood=10):
    eco, name = P(package)
    return {"ecosystem": eco, "package": name, "ranges": ranges, "severity": severity,
            "likelihood": likelihood, "published_day": 0, "exploited_day": exploited_day}


def inside(eco, v, ranges):
    at = order(eco, v)
    return any((r["introduced"] is None or at >= order(eco, r["introduced"]))
               and (r["fixed"] is None or at < order(eco, r["fixed"])) for r in ranges)


def exposures_of(deployments, advisories, day=0):
    """Every open exposure, as the core would list them (opened on `day`)."""
    out = []
    for d in sorted(deployments):
        for a in sorted(advisories):
            row = advisories[a]
            pk = (row["ecosystem"], row["package"])
            running = deployments[d]["packages"].get(pk)
            if running is not None and inside(pk[0], running, row["ranges"]):
                out.append({"deployment_id": d, "advisory_id": a, "ecosystem": pk[0],
                            "package": pk[1], "version": running, "opened_day": day,
                            "fix_by": fix_by(day, row["severity"])})
    return out


def plan(policy, day, slots, deployments, releases, advisories, exposures=None, frozen=()):
    if exposures is None:
        exposures = exposures_of(deployments, advisories)
    return make_plan(day, slots, policy=policy, deployments=deployments, releases=releases,
                     advisories=advisories, exposures=exposures, frozen=frozen)


def ups(result):
    return [(u["deployment_id"], N((u["ecosystem"], u["package"])), u["version"]) for u in result]


def cost(result):
    shared = {(u["ecosystem"], u["package"], order(u["ecosystem"], u["version"]))
              for u in result if u["ecosystem"] != "plain"}
    return len(shared) + sum(u["ecosystem"] == "plain" for u in result)


# --- reference (stage 2, "A starting policy") -------------------------------------------------

def test_reference_takes_oldest_closer_by_weight_order():
    deployments = deps(d1=(1, [0], {"libz": "1.0.0"}), d2=(5, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "1.2.0", "2.0.0"])
    advisories = {"A1": adv("libz", [rng("1.0.0", "1.2.0")])}
    assert ups(plan("reference", 7, 1, deployments, releases, advisories)) == [
        ("d2", "libz", "1.2.0")]
    assert ups(plan("reference", 7, 5, deployments, releases, advisories)) == [
        ("d2", "libz", "1.2.0"), ("d1", "libz", "1.2.0")]


def test_reference_one_upgrade_per_pair_and_ties_by_ids():
    deployments = deps(d2=(1, [0], {"libz": "1.0.0"}), d1=(1, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "1.2.0"])
    advisories = {"B": adv("libz", [rng(None, "1.2.0")]), "A": adv("libz", [rng(None, "1.1.0")])}
    assert ups(plan("reference", 0, 10, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0"), ("d2", "libz", "1.1.0")]


def test_reference_skips_out_of_window_frozen_and_unclosable():
    deployments = deps(d1=(3, [1], {"libz": "1.0.0"}), d2=(3, [0], {"liby": "1.0.0"}),
                       d3=(3, [1], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], liby=["1.0.0", "1.5.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")]), "B": adv("liby", [rng(None, None)])}
    assert plan("reference", 0, 10, deployments, releases, advisories) == []
    assert ups(plan("reference", 1, 10, deployments, releases, advisories, frozen={"d3"})) == [
        ("d1", "libz", "2.0.0")]


def test_reference_shares_a_slot_once_full_and_walks_to_the_end():
    # One slot. d1 (highest weight) takes heron libz 2.0. d2 is plain: no slot left, passed
    # over. d3's oldest closer is 1.5, but 2.0 is on the plan and also closes it: it joins.
    # d4's advisory also covers 2.0: no version on the plan closes it, passed over.
    deployments = deps(d1=(5, [0], {"heron:libz": "1.0"}), d2=(4, [0], {"liby": "1.0.0"}),
                       d3=(3, [0], {"heron:libz": "1.0"}), d4=(1, [0], {"heron:libz": "1.0"}))
    releases = rels(heron__libz=["1.0", "1.5", "2.0"], liby=["1.0.0", "2.0.0"])
    advisories = {"A": adv("heron:libz", [rng(None, "1.5")], severity=90),
                  "B": adv("liby", [rng(None, "2.0.0")], severity=90),
                  "C": adv("heron:libz", [rng(None, "1.5")], severity=10),
                  "D": adv("heron:libz", [rng(None, None)], severity=5)}
    exposures = [e for e in exposures_of(deployments, advisories)
                 if (e["deployment_id"], e["advisory_id"]) in
                 {("d1", "A"), ("d2", "B"), ("d3", "C"), ("d4", "D")}]
    advisories["A"]["ranges"] = [rng(None, "2.0")]       # d1's only closer is 2.0
    result = plan("reference", 0, 1, deployments, releases, advisories, exposures)
    assert ups(result) == [("d1", "heron:libz", "2.0"), ("d3", "heron:libz", "2.0")]
    assert cost(result) == 1


def test_reference_counts_the_same_version_written_another_way_once():
    deployments = deps(d1=(5, [0], {"heron:libz": "1.0"}), d2=(1, [0], {"heron:libz": "1.0.0"}))
    releases = rels(heron__libz=["1.0", "2.0"])
    advisories = {"A": adv("heron:libz", [rng(None, "2.0")])}
    result = plan("reference", 0, 1, deployments, releases, advisories)
    assert ups(result) == [("d1", "heron:libz", "2.0"), ("d2", "heron:libz", "2.0")]
    # the running version 2.0.0 is the released 2.0: nothing newer to move to
    deployments["d2"]["packages"][P("heron:libz")] = "2.0.0"
    assert ups(plan("reference", 0, 1, deployments, releases, advisories)) == [
        ("d1", "heron:libz", "2.0")]


def test_plain_upgrades_take_a_slot_each_and_ecosystems_are_apart():
    deployments = deps(d1=(5, [0], {"libz": "1.0.0", "crane:libz": "1.0"}),
                       d2=(5, [0], {"libz": "1.0.0", "heron:libz": "1.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], crane__libz=["1.0", "2.0"],
                    heron__libz=["1.0", "2.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")], severity=90),
                  "B": adv("crane:libz", [rng(None, "2.0")], severity=50),
                  "C": adv("heron:libz", [rng(None, "2.0")], severity=50)}
    for policy in POLICIES:
        result = plan(policy, 0, 2, deployments, releases, advisories)
        assert cost(result) == 2
        assert sorted(ups(result)) == [("d1", "libz", "2.0.0"), ("d2", "libz", "2.0.0")]
        assert cost(plan(policy, 0, 4, deployments, releases, advisories)) == 4


# --- candidate ----------------------------------------------------------------------------------

def test_candidate_moves_every_deployment_to_a_shared_version_in_one_slot():
    deployments = deps(**{f"d{i}": (1, [0], {"wren:libz": "1.0"}) for i in range(6)},
                       e1=(5, [0], {"liby": "1.0.0"}))
    releases = rels(wren__libz=["1.0", "1.1", "2.0"], liby=["1.0.0", "2.0.0"])
    advisories = {"A": adv("wren:libz", [rng(None, "1.1")], severity=50),
                  "B": adv("liby", [rng(None, "2.0.0")], severity=50)}
    # six deployments of criticality 1 together outweigh one of criticality 5
    result = plan("candidate", 0, 1, deployments, releases, advisories)
    assert sorted(ups(result)) == [(f"d{i}", "wren:libz", "2.0") for i in range(6)]
    assert cost(result) == 1
    result = plan("candidate", 0, 2, deployments, releases, advisories)
    assert cost(result) == 2 and len(result) == 7


def test_candidate_closes_every_advisory_of_the_package_at_once():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "1.2.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")], severity=95),
                  "B": adv("libz", [rng(None, "1.2.0")], severity=50)}
    assert ups(plan("reference", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0")]
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.2.0")]


def test_candidate_avoids_opening_a_new_exposure():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "2.0.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")], severity=40),
                  "B": adv("libz", [rng("2.0.0", None)], severity=95)}
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0")]


def test_candidate_prefers_the_newest_of_equal_targets():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "1.10.0", "1.9.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.10.0")]


def test_candidate_ranks_by_weight_removed():
    deployments = deps(d1=(1, [0], {"liba": "1.0.0"}), d2=(2, [0], {"liba": "1.0.0", "libb": "1.0.0"}))
    releases = rels(liba=["1.0.0", "2.0.0"], libb=["1.0.0", "2.0.0"])
    advisories = {"A": adv("liba", [rng(None, "2.0.0")], severity=50),
                  "B": adv("libb", [rng(None, "2.0.0")], severity=60, exploited_day=0)}
    assert ups(plan("candidate", 0, 2, deployments, releases, advisories)) == [
        ("d2", "libb", "2.0.0"), ("d2", "liba", "2.0.0")]


def test_candidate_counts_an_exposure_about_to_be_overdue():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}), d2=(3, [0], {"liby": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], liby=["1.0.0", "2.0.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")], severity=50),
                  "B": adv("liby", [rng(None, "2.0.0")], severity=50)}
    exposures = exposures_of(deployments, advisories)
    exposures[0]["fix_by"] = 7
    assert ups(plan("candidate", 7, 1, deployments, releases, advisories, exposures)) == [
        ("d1", "libz", "2.0.0")]


def test_candidate_never_moves_a_frozen_deployment():
    deployments = deps(d1=(5, [0], {"heron:libz": "1.0"}), d2=(1, [0], {"heron:libz": "1.0"}))
    releases = rels(heron__libz=["1.0", "2.0"])
    advisories = {"A": adv("heron:libz", [rng(None, "2.0")])}
    for policy in POLICIES:
        assert ups(plan(policy, 0, 3, deployments, releases, advisories, frozen={"d1"})) == [
            ("d2", "heron:libz", "2.0")]


@pytest.mark.parametrize("policy", POLICIES)
def test_zero_slots_and_empty_state(policy):
    assert plan(policy, 0, 0, {}, {}, {}, []) == []
    assert plan(policy, 0, 5, {}, {}, {}, []) == []


def test_weight_matches_rules():
    assert weight(2, 50, 3, 10, 11) == 2 * 50 * 10 * 5


# --- candidate: spare slots ---------------------------------------------------------------------

def test_candidate_spare_slots_move_to_newest_clean_release():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "liby": "1.0.0"}), d2=(3, [1], {"liby": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "2.0.0"], liby=["1.0.0", "1.5.0", "1.6.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")]), "B": adv("liby", [rng("1.6.0", None)])}
    assert ups(plan("candidate", 0, 5, deployments, releases, advisories)) == [
        ("d1", "libz", "2.0.0"), ("d1", "liby", "1.5.0")]


def test_candidate_spare_slots_never_displace_closing_upgrades():
    deployments = deps(**{f"d{i}": (1, [0], {"libz": "1.0.0", "liby": "1.0.0"}) for i in range(3)})
    releases = rels(libz=["1.0.0", "2.0.0"], liby=["1.0.0", "2.0.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")])}
    assert ups(plan("candidate", 0, 3, deployments, releases, advisories)) == [
        ("d0", "libz", "2.0.0"), ("d1", "libz", "2.0.0"), ("d2", "libz", "2.0.0")]
    assert len(plan("candidate", 0, 4, deployments, releases, advisories)) == 4


# --- rules 3 and 4 on random states -------------------------------------------------------------

ECOS = ("plain", "wren", "heron", "crane")


def random_state(r: random.Random):
    packages = [(ECOS[i % 4], f"p{i // 2}") for i in range(8)]
    releases = {}
    for pk in packages:
        if pk[0] == "plain":
            vs = {f"{r.randint(0, 2)}.{r.randint(0, 12)}.{r.randint(0, 3)}" for _ in range(8)}
        else:
            vs = {f"{r.randint(0, 2)}.{r.randint(0, 12)}" for _ in range(8)}
        releases[pk] = sorted(vs, key=lambda t, e=pk[0]: order(e, t))
    deployments = {}
    for i in range(14):
        chosen = r.sample(packages, r.randint(0, 6))
        running = {}
        for pk in chosen:
            v = r.choice(releases[pk])
            if pk[0] != "plain" and r.random() < 0.3:
                v += ".0"                              # the same version, written another way
            running[pk] = v
        deployments[f"d{i:02}"] = {"criticality": r.randint(1, 5),
                                   "windows": sorted(r.sample(range(7), r.randint(1, 7))),
                                   "packages": running}
    advisories = {}
    for i in range(18):
        pk = r.choice(packages)
        ranges = []
        for _ in range(r.randint(1, 3)):
            vs = releases[pk]
            a, b = sorted(r.sample(vs, 2), key=lambda t, e=pk[0]: order(e, t)) if len(vs) > 1 else (None, None)
            ranges.append(rng(r.choice([None, a]), r.choice([None, b]) if a != b else None))
        advisories[f"A{i:02}"] = {**adv("x", ranges, severity=r.randint(0, 100),
                                        exploited_day=r.choice([None, 0, 50])),
                                  "ecosystem": pk[0], "package": pk[1]}
    frozen = set(r.sample(sorted(deployments), r.randint(0, 3)))
    return deployments, releases, advisories, frozen


def check_rules(day, slots, deployments, releases, advisories, exposures, frozen, result):
    assert cost(result) <= slots
    seen = set()
    for u in result:
        dep = deployments[u["deployment_id"]]
        assert day % 7 in dep["windows"] and u["deployment_id"] not in frozen
        pk = (u["ecosystem"], u["package"])
        running = dep["packages"][pk]
        assert u["version"] in releases[pk]                    # named as released
        assert order(pk[0], u["version"]) > order(pk[0], running)
        assert (u["deployment_id"], pk) not in seen
        seen.add((u["deployment_id"], pk))
    if cost(result) < slots:   # rule 4: nothing left that would close an open exposure
        for e in exposures:
            dep = deployments[e["deployment_id"]]
            pk = (e["ecosystem"], e["package"])
            if day % 7 not in dep["windows"] or e["deployment_id"] in frozen \
                    or (e["deployment_id"], pk) in seen:
                continue
            ranges = advisories[e["advisory_id"]]["ranges"]
            running = dep["packages"][pk]
            assert not any(order(pk[0], v) > order(pk[0], running) and not inside(pk[0], v, ranges)
                           for v in releases[pk])


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(80))
def test_rules_3_and_4_hold(policy, seed):
    r = random.Random(seed)
    deployments, releases, advisories, frozen = random_state(r)
    day, slots = r.randint(0, 30), r.choice([0, 1, 2, 3, 5, 8, 12, 1000])
    exposures = exposures_of(deployments, advisories)
    result = plan(policy, day, slots, deployments, releases, advisories, exposures, frozen)
    check_rules(day, slots, deployments, releases, advisories, exposures, frozen, result)


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(40))
def test_open_exposures_mapping_plans_like_the_list(policy, seed):
    r = random.Random(1000 + seed)
    deployments, releases, advisories, frozen = random_state(r)
    day, slots = r.randint(0, 30), r.choice([1, 3, 12, 1000])
    exposures = exposures_of(deployments, advisories)
    mapping: dict = {}
    for e in exposures:
        mapping.setdefault(e["deployment_id"], {})[e["advisory_id"]] = dict(e)
    before = repr((mapping, deployments, releases, advisories))
    by_list = plan(policy, day, slots, deployments, releases, advisories, exposures, frozen)
    by_map = make_plan(day, slots, policy=policy, deployments=deployments, releases=releases,
                       advisories=advisories, open_exposures=mapping, frozen=frozen)
    assert by_map == by_list
    assert repr((mapping, deployments, releases, advisories)) == before          # read-only


def test_the_product_version_order_is_used_by_default():
    """With no order set, the planner orders versions by app.versions.key (R2-9): crane
    `1.0~rc1-1` is older than `1.0-1`, and `0:1.0-1` is the same version as `1.0-1`."""
    planner.set_order(None)
    deployments = deps(d1=(3, [0], {"crane:libz": "1.0~rc1-1"}), d2=(1, [0], {"crane:libz": "0:1.0-1"}))
    releases = {("crane", "libz"): ["1.0~rc1-1", "1.0-1", "1.1-1"]}
    advisories = {"A": adv("crane:libz", [rng(None, "1.0-1")])}
    exposures = [{"deployment_id": "d1", "advisory_id": "A", "ecosystem": "crane",
                  "package": "libz", "version": "1.0~rc1-1", "opened_day": 0, "fix_by": 90}]
    assert ups(plan("reference", 0, 1, deployments, releases, advisories, exposures)) == [
        ("d1", "crane:libz", "1.0-1")]
    result = plan("candidate", 0, 1, deployments, releases, advisories, exposures)
    assert ("d1", "crane:libz", "1.1-1") in ups(result)
    assert all(u["deployment_id"] != "d2" or u["version"] == "1.1-1" for u in result)


# --- stage 3: requirements ----------------------------------------------------------------------

def reqs(**named):
    """reqs(api={"2.0.0": {"libz": rng("1.1.0", None)}}) -> the planner's `requires` input."""
    out: dict = {}
    for n, per in named.items():
        pk = P(n.replace("__", ":"))
        for v, wanted in per.items():
            out.setdefault(pk, {})[order(pk[0], v)] = tuple(
                ((pk[0], q), r) for q, r in wanted.items())
    return out


def plan3(policy, day, slots, deployments, releases, advisories, requires, exposures=None, frozen=()):
    if exposures is None:
        exposures = exposures_of(deployments, advisories)
    return make_plan(day, slots, policy=policy, deployments=deployments, releases=releases,
                     advisories=advisories, exposures=exposures, frozen=frozen, requires=requires)


def libz_example():
    """Stage 3, "Plans": libz, api and worker at 1.0.0; both clients require libz below 1.1.0."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "api": "1.0.0", "worker": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "2.0.0"], api=["1.0.0", "2.0.0"],
                    worker=["1.0.0", "2.0.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    requires = reqs(api={"1.0.0": {"libz": rng(None, "1.1.0")}, "2.0.0": {"libz": rng("1.1.0", None)}},
                    worker={"1.0.0": {"libz": rng(None, "1.1.0")},
                            "2.0.0": {"libz": rng("1.1.0", "2.0.0")}})
    return deployments, releases, advisories, requires


@pytest.mark.parametrize("policy", POLICIES)
def test_the_spec_example_moves_both_clients_and_libz_together(policy):
    deployments, releases, advisories, requires = libz_example()
    result = plan3(policy, 0, 3, deployments, releases, advisories, requires)
    assert sorted(ups(result)) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0"),
                                   ("d1", "worker", "2.0.0")]


@pytest.mark.parametrize("policy", POLICIES)
def test_the_spec_example_with_two_slots_leaves_the_exposure_open(policy):
    deployments, releases, advisories, requires = libz_example()
    result = plan3(policy, 0, 2, deployments, releases, advisories, requires)
    assert not any(u["package"] == "libz" for u in result)
    check_rules3(0, 2, deployments, releases, advisories, requires,
                 exposures_of(deployments, advisories), (), result)


def test_reference_takes_the_oldest_closer_rule_3_allows():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "api": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], api=["1.0.0", "1.1.0", "1.2.0", "1.3.0"])
    advisories = {"A": adv("api", [rng(None, "1.1.0")])}
    requires = reqs(api={"1.1.0": {"libz": rng("2.0.0", None)}})
    assert ups(plan3("reference", 0, 5, deployments, releases, advisories, requires)) == [
        ("d1", "api", "1.2.0")]


def test_reference_walks_again_after_an_upgrade_is_added():
    """The heavier exposure on api needs libz at 1.1.0 first; the lighter one on libz moves it
    in the first walk, and the second walk then moves api alone."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "api": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0"], api=["1.0.0", "2.0.0"])
    advisories = {"A": adv("api", [rng(None, "2.0.0")], severity=90),
                  "B": adv("libz", [rng(None, "1.1.0")], severity=10)}
    requires = reqs(api={"2.0.0": {"libz": rng("1.1.0", None)}})
    assert ups(plan3("reference", 0, 2, deployments, releases, advisories, requires)) == [
        ("d1", "libz", "1.1.0"), ("d1", "api", "2.0.0")]


def test_reference_adds_the_set_with_the_fewest_upgrades():
    """Neither of api's closers moves alone: 2.0.0 needs libz at 1.1.0 (one more upgrade),
    3.0.0 needs libz at 1.2.0, which the running worker forbids (two more). The set with the
    fewest upgrades is api 2.0.0 with libz 1.1.0."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "api": "1.0.0", "worker": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0", "1.2.0"], api=["1.0.0", "2.0.0", "3.0.0"],
                    worker=["1.0.0", "2.0.0"])
    advisories = {"A": adv("api", [rng(None, "2.0.0")])}
    requires = reqs(api={"2.0.0": {"libz": rng("1.1.0", None)},
                         "3.0.0": {"libz": rng("1.2.0", None)}},
                    worker={"1.0.0": {"libz": rng(None, "1.2.0")}})
    result = plan3("reference", 0, 5, deployments, releases, advisories, requires)
    assert sorted(ups(result)) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0")]


@pytest.mark.parametrize("policy", POLICIES)
def test_a_shared_version_moves_only_deployments_rule_3_allows(policy):
    """wren libz 2.0 would break d2's api; d1 moves, d2 stays (one slot, no second one)."""
    deployments = deps(d1=(3, [0], {"wren:libz": "1.0", "wren:api": "2.0"}),
                       d2=(3, [0], {"wren:libz": "1.0", "wren:api": "1.0"}))
    releases = rels(wren__libz=["1.0", "2.0"], wren__api=["1.0", "2.0"])
    advisories = {"A": adv("wren:libz", [rng(None, "2.0")])}
    requires = reqs(wren__api={"1.0": {"libz": rng(None, "2.0")}})
    result = plan3(policy, 0, 1, deployments, releases, advisories, requires)
    assert ups(result) == [("d1", "wren:libz", "2.0")]


@pytest.mark.parametrize("policy", POLICIES)
def test_a_planned_upgrade_binds_a_package_nothing_else_requires(policy):
    """api 2.0.0, once planned, requires libz below 2.0.0: libz may not then move to 2.0.0,
    although no release of libz and nothing the deployment runs requires anything of it."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0", "api": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], api=["1.0.0", "2.0.0"])
    advisories = {"A": adv("api", [rng(None, "2.0.0")], severity=90),
                  "B": adv("libz", [rng(None, "2.0.0")], severity=10)}
    requires = reqs(api={"2.0.0": {"libz": rng("1.0.0", "2.0.0")}})
    result = plan3(policy, 0, 5, deployments, releases, advisories, requires)
    assert ups(result) == [("d1", "api", "2.0.0")]


def needs_of(requires, pk, v):
    return requires.get(pk, {}).get(order(pk[0], v), ())


def broken3(running, moved, requires):
    """The first requirement of or on a moved package that fails, as (holder, required, range)."""
    for p, v in sorted(running.items()):
        for q, r in needs_of(requires, p, v):
            if (p in moved or q in moved) and (q not in running or not inside(q[0], running[q], [r])):
                return p, q, r
    return None


def closing_set(dep, planned, used, shared, slots, releases, requires, pk, targets):
    """An independent rule-4 search (depth first): a set of upgrades of one deployment that
    rule 3 lets join the plan and that moves `pk` to one of `targets`, or None."""
    running0 = dep["packages"]

    def newer(q):
        if q not in running0 or q in planned:
            return []
        return [v for v in releases.get(q, ()) if order(q[0], v) > order(q[0], running0[q])]

    seen = set()

    def go(chosen):
        mark = frozenset(chosen.items())
        if mark in seen:
            return None
        seen.add(mark)
        extra = sum(1 for q, v in chosen.items()
                    if q[0] == "plain" or (q, order(q[0], v)) not in shared)
        if used + extra > slots:
            return None
        running = {**running0, **planned, **chosen}
        problem = broken3(running, set(planned) | set(chosen), requires)
        if problem is None:
            return chosen
        holder, q, r = problem
        options = [(q, v) for v in newer(q) if q not in chosen and inside(q[0], v, [r])]
        options += [(holder, v) for v in newer(holder) if holder not in chosen]
        for p, v in options:
            found = go({**chosen, p: v})
            if found:
                return found
        return None

    for v in targets:
        found = go({pk: v})
        if found:
            return found
    return None


def check_rules3(day, slots, deployments, releases, advisories, requires, exposures, frozen, result):
    assert cost(result) <= slots
    planned: dict = {}
    for u in result:
        dep = deployments[u["deployment_id"]]
        assert day % 7 in dep["windows"] and u["deployment_id"] not in frozen
        pk = (u["ecosystem"], u["package"])
        assert u["version"] in releases[pk]
        assert order(pk[0], u["version"]) > order(pk[0], dep["packages"][pk])
        assert pk not in planned.setdefault(u["deployment_id"], {})
        planned[u["deployment_id"]][pk] = u["version"]
    for d, moved in planned.items():                                  # rule 3
        running = {**deployments[d]["packages"], **moved}
        assert broken3(running, set(moved), requires) is None, (d, moved)
    used = cost(result)
    if used < slots:                                                  # rule 4
        shared = {((u["ecosystem"], u["package"]), order(u["ecosystem"], u["version"]))
                  for u in result if u["ecosystem"] != "plain"}
        for e in exposures:
            d = e["deployment_id"]
            dep = deployments[d]
            pk = (e["ecosystem"], e["package"])
            mine = planned.get(d, {})
            if day % 7 not in dep["windows"] or d in frozen or pk in mine:
                continue
            ranges = advisories[e["advisory_id"]]["ranges"]
            targets = [v for v in releases[pk] if order(pk[0], v) > order(pk[0], dep["packages"][pk])
                       and not inside(pk[0], v, ranges)]
            assert closing_set(dep, mine, used, shared, slots, releases, requires, pk,
                               targets) is None, (d, e["advisory_id"])


def random_requires(r: random.Random, releases):
    out: dict = {}
    for pk, vs in releases.items():
        others = [q for q in releases if q[0] == pk[0] and q != pk]
        density = r.choice([0, 0, 0.3, 0.6])       # some packages require nothing at all
        for v in vs:
            if not others or r.random() >= density:
                continue
            wanted = []
            for q in r.sample(others, min(len(others), r.randint(1, 2))):
                qs = releases[q]
                lo, hi = r.choice(qs), r.choice(qs)
                if order(q[0], lo) > order(q[0], hi):
                    lo, hi = hi, lo
                wanted.append((q, rng(r.choice([None, lo]), r.choice([None, hi]) if lo != hi else None)))
            out.setdefault(pk, {})[order(pk[0], v)] = tuple(wanted)
    return out


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(120))
def test_rules_3_and_4_hold_with_requirements(policy, seed):
    r = random.Random(5000 + seed)
    deployments, releases, advisories, frozen = random_state(r)
    requires = random_requires(r, releases)
    day, slots = r.randint(0, 30), r.choice([0, 1, 2, 3, 5, 8, 12, 1000])
    exposures = exposures_of(deployments, advisories)
    result = plan3(policy, day, slots, deployments, releases, advisories, requires, exposures, frozen)
    check_rules3(day, slots, deployments, releases, advisories, requires, exposures, frozen, result)


def test_candidate_buys_a_set_worth_more_than_the_singles():
    """libz on d1 carries an exploited, critical exposure; closing it needs api too (two
    slots). Two light exposures elsewhere close alone. With two slots the set wins."""
    deployments = deps(d1=(5, [0], {"libz": "1.0.0", "api": "1.0.0"}),
                       d2=(1, [0], {"zlib": "1.0.0", "xml": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"], api=["1.0.0", "2.0.0"],
                    zlib=["1.0.0", "1.1.0"], xml=["1.0.0", "1.1.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")], severity=95, exploited_day=0),
                  "B": adv("zlib", [rng(None, "1.1.0")], severity=20),
                  "C": adv("xml", [rng(None, "1.1.0")], severity=20)}
    requires = reqs(api={"1.0.0": {"libz": rng("1.0.0", "2.0.0")}})
    result = plan3("candidate", 0, 2, deployments, releases, advisories, requires)
    assert sorted(ups(result)) == [("d1", "api", "2.0.0"), ("d1", "libz", "2.0.0")]
    # the reference walks the singles first and has no slot left for the set
    assert sorted(ups(plan3("reference", 0, 2, deployments, releases, advisories, requires))) == [
        ("d2", "xml", "1.1.0"), ("d2", "zlib", "1.1.0")]


# --- stage 4: accepted risk and withdrawn advisories ---------------------------------------------

def accepted(exposures, until, **which):
    """The exposure rows with `accepted_until` set on the rows matching `which`."""
    out = []
    for e in exposures:
        hit = all(e[k] == v for k, v in which.items())
        out.append({**e, "accepted_until": until if hit else None})
    return out


def test_an_accepted_exposure_is_off_the_list_and_off_rule_4():
    """The reference leaves an exposure accepted on the plan's day off its list; with slots
    to spare, rule 4 does not ask for it either."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")], severity=20)}
    rows = accepted(exposures_of(deployments, advisories), 10, advisory_id="A")
    assert plan("reference", 0, 3, deployments, releases, advisories, rows) == []


def test_acceptance_that_ended_counts_again():
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    rows = accepted(exposures_of(deployments, advisories), 6, advisory_id="A")   # until day 6
    assert ups(plan("reference", 7, 1, deployments, releases, advisories, rows)) == [
        ("d1", "libz", "1.1.0")]


def test_candidate_closes_the_unaccepted_exposure_first():
    """Two equal exposures and one slot: the one accepted for the next 20 days weighs nothing
    over the candidate's horizon, so the other deployment moves."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}), d2=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    rows = accepted(exposures_of(deployments, advisories), 20, deployment_id="d1")
    result = plan("candidate", 0, 1, deployments, releases, advisories, rows)
    assert ups(result)[0] == ("d2", "libz", "1.1.0")
    # without the acceptance the tie goes to d1
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories))[0] == (
        "d1", "libz", "1.1.0")


@pytest.mark.parametrize("policy", POLICIES)
def test_a_withdrawn_advisory_covers_nothing(policy):
    """libz 2.0.0 lies in a withdrawn advisory's range: it is a fine target."""
    deployments = deps(d1=(3, [0], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "2.0.0"])
    advisories = {"A": adv("libz", [rng(None, "2.0.0")]),
                  "W": {**adv("libz", [rng("2.0.0", None)]), "withdrawn_day": 0}}
    rows = [e for e in exposures_of(deployments, advisories) if e["advisory_id"] == "A"]
    assert ups(plan(policy, 0, 1, deployments, releases, advisories, rows)) == [
        ("d1", "libz", "2.0.0")]


def test_candidate_does_not_spend_a_slot_again_on_a_recent_upgrade_not_yet_seen():
    """d1's libz went on yesterday's plan and its scan has not come: the upgrade failed or its
    scan is late, so the one slot goes to d2 (R4-12 `planned`). The reference ignores it."""
    deployments = deps(d1=(5, [0, 6], {"libz": "1.0.0"}), d2=(1, [0, 6], {"libz": "1.0.0"}))
    releases = rels(libz=["1.0.0", "1.1.0"])
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    planned = {"d1": {("plain", "libz"): (6, "1.1.0")}}
    rows = exposures_of(deployments, advisories)
    kw = dict(deployments=deployments, releases=releases, advisories=advisories,
              exposures=rows, planned=planned)
    assert ups(make_plan(7, 1, policy="candidate", **kw)) == [("d2", "libz", "1.1.0")]
    assert ups(make_plan(7, 1, policy="reference", **kw)) == [("d1", "libz", "1.1.0")]
    # planned long ago, or not seen at all: d1 again
    old = {"d1": {("plain", "libz"): (7 - planner.RECENT_DAYS - 1, "1.1.0")}}
    assert ups(make_plan(7, 1, policy="candidate", **{**kw, "planned": old})) == [
        ("d1", "libz", "1.1.0")]
