"""Tests of the plan's decisions (app/planner.py): §14 reference and the candidate policy."""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.planner import make_plan  # noqa: E402
from app.rules import fix_by, weight  # noqa: E402
from app.versions import inside, key  # noqa: E402

POLICIES = ("reference", "candidate")


def rng(introduced, fixed):
    return {"introduced": introduced, "fixed": fixed}


def adv(package, ranges, severity=50, exploited_day=None, likelihood=10):
    return {"package": package, "ranges": ranges, "severity": severity, "likelihood": likelihood,
            "published_day": 0, "exploited_day": exploited_day}


def exposures_of(deployments, advisories, day=0):
    """Every open exposure, as the core would list them (opened on `day`)."""
    out = []
    for d in sorted(deployments):
        for a in sorted(advisories):
            row = advisories[a]
            running = deployments[d]["packages"].get(row["package"])
            if running is not None and inside(running, row["ranges"]):
                out.append({"deployment_id": d, "advisory_id": a, "package": row["package"],
                            "version": running, "opened_day": day,
                            "fix_by": fix_by(day, row["severity"])})
    return out


def plan(policy, day, slots, deployments, releases, advisories, exposures=None):
    if exposures is None:
        exposures = exposures_of(deployments, advisories)
    return make_plan(day, slots, policy=policy, deployments=deployments, releases=releases,
                     advisories=advisories, exposures=exposures)


def ups(result):
    return [(u["deployment_id"], u["package"], u["version"]) for u in result]


# --- reference (§14) ----------------------------------------------------------------------

def test_reference_takes_oldest_closer_by_weight_order():
    deployments = {"d1": {"criticality": 1, "windows": [0], "packages": {"libz": "1.0.0"}},
                   "d2": {"criticality": 5, "windows": [0], "packages": {"libz": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "1.2.0", "2.0.0"]}
    advisories = {"A1": adv("libz", [rng("1.0.0", "1.2.0")])}
    assert ups(plan("reference", 7, 1, deployments, releases, advisories)) == [
        ("d2", "libz", "1.2.0")]
    assert ups(plan("reference", 7, 5, deployments, releases, advisories)) == [
        ("d2", "libz", "1.2.0"), ("d1", "libz", "1.2.0")]


def test_reference_one_upgrade_per_pair_and_ties_by_ids():
    deployments = {"d2": {"criticality": 1, "windows": [0], "packages": {"libz": "1.0.0"}},
                   "d1": {"criticality": 1, "windows": [0], "packages": {"libz": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "1.2.0"]}
    advisories = {"B": adv("libz", [rng(None, "1.2.0")]),
                  "A": adv("libz", [rng(None, "1.1.0")])}
    # d1/A first (tie on weight, lower deployment, lower advisory): oldest closer of A is 1.1.0
    assert ups(plan("reference", 0, 10, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0"), ("d2", "libz", "1.1.0")]


def test_reference_skips_out_of_window_and_unclosable():
    deployments = {"d1": {"criticality": 3, "windows": [1], "packages": {"libz": "1.0.0"}},
                   "d2": {"criticality": 3, "windows": [0], "packages": {"liby": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "2.0.0"], "liby": ["1.0.0", "1.5.0"]}
    advisories = {"A": adv("libz", [rng(None, "2.0.0")]), "B": adv("liby", [rng(None, None)])}
    assert plan("reference", 0, 10, deployments, releases, advisories) == []
    assert ups(plan("reference", 1, 10, deployments, releases, advisories)) == [
        ("d1", "libz", "2.0.0")]


# --- candidate ----------------------------------------------------------------------------

def test_candidate_closes_every_advisory_of_the_package_at_once():
    deployments = {"d1": {"criticality": 3, "windows": [0], "packages": {"libz": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "1.2.0"]}
    advisories = {"A": adv("libz", [rng(None, "1.1.0")], severity=95),
                  "B": adv("libz", [rng(None, "1.2.0")], severity=50)}
    assert ups(plan("reference", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0")]
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.2.0")]


def test_candidate_avoids_opening_a_new_exposure():
    deployments = {"d1": {"criticality": 3, "windows": [0], "packages": {"libz": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "2.0.0"]}
    advisories = {"A": adv("libz", [rng(None, "1.1.0")], severity=40),
                  "B": adv("libz", [rng("2.0.0", None)], severity=95)}
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.1.0")]


def test_candidate_prefers_the_newest_of_equal_targets():
    deployments = {"d1": {"criticality": 3, "windows": [0], "packages": {"libz": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "1.10.0", "1.9.0"]}  # unsorted text order on purpose
    releases["libz"].sort(key=key)
    advisories = {"A": adv("libz", [rng(None, "1.1.0")])}
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d1", "libz", "1.10.0")]


def test_candidate_ranks_pairs_by_weight_removed():
    deployments = {"d1": {"criticality": 1, "windows": [0], "packages": {"liba": "1.0.0"}},
                   "d2": {"criticality": 2, "windows": [0], "packages": {"liba": "1.0.0",
                                                                         "libb": "1.0.0"}}}
    releases = {"liba": ["1.0.0", "2.0.0"], "libb": ["1.0.0", "2.0.0"]}
    advisories = {"A": adv("liba", [rng(None, "2.0.0")], severity=50),
                  "B": adv("libb", [rng(None, "2.0.0")], severity=60, exploited_day=0)}
    assert ups(plan("candidate", 0, 2, deployments, releases, advisories)) == [
        ("d2", "libb", "2.0.0"), ("d2", "liba", "2.0.0")]


def test_candidate_counts_an_exposure_about_to_be_overdue():
    # same weight today; d1's exposure passes its fix-by day tomorrow, d2's in months
    deployments = {"d1": {"criticality": 3, "windows": [0], "packages": {"libz": "1.0.0"}},
                   "d2": {"criticality": 3, "windows": [0], "packages": {"liby": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "2.0.0"], "liby": ["1.0.0", "2.0.0"]}
    advisories = {"A": adv("libz", [rng(None, "2.0.0")], severity=50),
                  "B": adv("liby", [rng(None, "2.0.0")], severity=50)}
    exposures = exposures_of(deployments, advisories)
    exposures[0]["fix_by"] = 7
    assert ups(plan("candidate", 7, 1, deployments, releases, advisories, exposures)) == [
        ("d1", "libz", "2.0.0")]


@pytest.mark.parametrize("policy", POLICIES)
def test_zero_slots_and_empty_state(policy):
    assert plan(policy, 0, 0, {}, {}, {}, []) == []
    assert plan(policy, 0, 5, {}, {}, {}, []) == []


# --- rules 3 and 4 on random states -------------------------------------------------------

def random_state(r: random.Random):
    packages = [f"p{i}" for i in range(6)]
    releases = {}
    for p in packages:
        vs = {f"{r.randint(0, 2)}.{r.randint(0, 12)}.{r.randint(0, 3)}" for _ in range(8)}
        releases[p] = sorted(vs, key=key)
    deployments = {}
    for i in range(12):
        chosen = r.sample(packages, r.randint(0, 5))
        deployments[f"d{i:02}"] = {"criticality": r.randint(1, 5),
                                   "windows": sorted(r.sample(range(7), r.randint(1, 7))),
                                   "packages": {p: r.choice(releases[p]) for p in chosen}}
    advisories = {}
    for i in range(15):
        p = r.choice(packages)
        ranges = []
        for _ in range(r.randint(1, 3)):
            a, b = sorted(r.sample(releases[p], 2), key=key) if len(releases[p]) > 1 else (None, None)
            ranges.append(rng(r.choice([None, a]), r.choice([None, b]) if a != b else None))
        advisories[f"A{i:02}"] = adv(p, ranges, severity=r.randint(0, 100),
                                     exploited_day=r.choice([None, 0, 50]))
    return deployments, releases, advisories


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(60))
def test_rules_3_and_4_hold(policy, seed):
    r = random.Random(seed)
    deployments, releases, advisories = random_state(r)
    day, slots = r.randint(0, 30), r.randint(0, 12)
    exposures = exposures_of(deployments, advisories)
    result = plan(policy, day, slots, deployments, releases, advisories, exposures)
    assert len(result) <= slots
    seen = set()
    for u in result:
        dep = deployments[u["deployment_id"]]
        assert day % 7 in dep["windows"]
        running = dep["packages"][u["package"]]
        assert u["version"] in releases[u["package"]]
        assert key(u["version"]) > key(running)
        assert (u["deployment_id"], u["package"]) not in seen
        seen.add((u["deployment_id"], u["package"]))
    if len(result) < slots:   # rule 4: nothing left that would close an open exposure
        for e in exposures:
            dep = deployments[e["deployment_id"]]
            if day % 7 not in dep["windows"] or (e["deployment_id"], e["package"]) in seen:
                continue
            ranges = advisories[e["advisory_id"]]["ranges"]
            running = dep["packages"][e["package"]]
            assert not any(key(v) > key(running) and not inside(v, ranges)
                           for v in releases[e["package"]])


def test_weight_matches_rules():
    assert weight(2, 50, 3, 10, 11) == 2 * 50 * 10 * 5


# --- candidate: spare slots -----------------------------------------------------------------

def test_candidate_spare_slots_move_to_newest_clean_release():
    deployments = {"d1": {"criticality": 3, "windows": [0], "packages": {"libz": "1.0.0",
                                                                         "liby": "1.0.0"}},
                   "d2": {"criticality": 3, "windows": [1], "packages": {"liby": "1.0.0"}}}
    releases = {"libz": ["1.0.0", "1.1.0", "2.0.0"], "liby": ["1.0.0", "1.5.0", "1.6.0"]}
    advisories = {"A": adv("libz", [rng(None, "1.1.0")]),
                  "B": adv("liby", [rng("1.6.0", None)])}      # newest liby is covered
    result = ups(plan("candidate", 0, 5, deployments, releases, advisories))
    # the closing upgrade first, then spare slots: liby to the newest release outside B;
    # d2 is out of its window
    assert result == [("d1", "libz", "2.0.0"), ("d1", "liby", "1.5.0")]
    assert plan("reference", 0, 5, deployments, releases, advisories) == [
        {"deployment_id": "d1", "package": "libz", "version": "1.1.0"}]


def test_candidate_spare_slots_never_displace_closing_upgrades():
    deployments = {f"d{i}": {"criticality": 1, "windows": [0],
                             "packages": {"libz": "1.0.0", "liby": "1.0.0"}} for i in range(3)}
    releases = {"libz": ["1.0.0", "2.0.0"], "liby": ["1.0.0", "2.0.0"]}
    advisories = {"A": adv("libz", [rng(None, "2.0.0")])}
    assert ups(plan("candidate", 0, 3, deployments, releases, advisories)) == [
        ("d0", "libz", "2.0.0"), ("d1", "libz", "2.0.0"), ("d2", "libz", "2.0.0")]
    assert len(plan("candidate", 0, 4, deployments, releases, advisories)) == 4


def test_candidate_spare_slots_prefer_far_windows_and_advised_packages():
    deployments = {"d1": {"criticality": 2, "windows": list(range(7)),
                          "packages": {"liby": "1.0.0"}},
                   "d2": {"criticality": 2, "windows": [0], "packages": {"liby": "1.0.0"}},
                   "d3": {"criticality": 2, "windows": [0], "packages": {"libx": "1.0.0"}}}
    releases = {"liby": ["1.0.0", "2.0.0"], "libx": ["1.0.0", "2.0.0"]}
    advisories = {"B": adv("liby", [rng(None, "1.0.0")])}       # published, holds nothing
    assert ups(plan("candidate", 0, 1, deployments, releases, advisories)) == [
        ("d2", "liby", "2.0.0")]


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(40))
def test_open_exposures_mapping_plans_like_the_list(policy, seed):
    r = random.Random(1000 + seed)
    deployments, releases, advisories = random_state(r)
    day, slots = r.randint(0, 30), r.choice([1, 3, 12, 1000])
    exposures = exposures_of(deployments, advisories)
    mapping: dict = {}
    for e in exposures:
        mapping.setdefault(e["deployment_id"], {})[e["advisory_id"]] = {
            "package": e["package"], "version": e["version"], "opened_day": e["opened_day"],
            "fix_by": e["fix_by"]}
    frozen = repr(mapping)
    by_list = plan(policy, day, slots, deployments, releases, advisories, exposures)
    by_map = make_plan(day, slots, policy=policy, deployments=deployments, releases=releases,
                       advisories=advisories, open_exposures=mapping)
    assert by_map == by_list
    assert repr(mapping) == frozen          # read-only
