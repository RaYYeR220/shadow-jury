# Optimizer, stage 2: the planner with ecosystems and shared slots (WI-16)

Product files: `stage-2/app/planner.py`, `stage-2/tests/test_planner.py`.
Interface: ruling R2-9 (`make_plan(day, slots, *, policy, deployments, releases, advisories,
open_exposures, frozen)`; package key `(ecosystem, package)`; yanked releases left out of
`releases` by the core; order by `versions.key(ecosystem, text)`).

## The objective, from the spec

- Loss (§11): the sum over days of the weights of the exposures that hold after each day's
  plan. A weight is criticality x severity, x10 once exploited, x5 after fix-by.
- Stage 2, "Plans": the upgrades of one `wren`, `heron` or `crane` package to one version
  take one slot together, on however many deployments. Each upgrade of a `plain` package
  takes a slot of its own. Rules 3 and 4 count slots, not upgrades.
- Yanked releases are never targets. Frozen deployments are never upgraded.

The decision that moves the loss is which slots to spend. In stage 2 a slot can fix one
package on many deployments at once.

## Control arm (PLANNER=reference)

This is the stage-2 starting policy exactly as written (R2.32):
- Rank every open exposure on a windowed, unfrozen deployment that some unyanked newer
  release closes. Order by weight, then deployment_id, then advisory_id.
- Walk the whole list. A pair not yet planned gets the oldest closing version that keeps the
  plan within `slots`.
- Once the slots are full, a non-plain exposure can still join a version already on the plan
  at no cost. Anything else is passed over.

## Candidate (PLANNER=candidate, the default)

- **Per deployment and package (as in stage 1):** each frontier version newer than the
  running one is valued in two ways:
  - Its *value* is the weight it removes over 7 days, × gap^0.2, where gap is the days to
    the deployment's next window.
  - Its *preference* is the weight it removes over 30 days, with ties going to the newest
    version.
- **Slots are chosen greedily by what they add to the plan.** For a shared version this is
  the sum over every deployment that would move to it. For a plain pair it is that pair's
  value. Selection stops when the slots are taken or nothing adds weight.
- **Free riders:** a chosen shared version also moves, at no cost, windowed deployments that
  run the package behind it with no open exposure of it, when no advisory of weight contains
  the version.
- **Rule 4 fill, then spare slots:**
  - While slots remain, every pair some version still closes for is planned. It joins a
    chosen version when one closes it.
  - Spare slots then move packages that are behind to the newest release outside every
    range. Groups go in order of criticality × (advisories + 1) × gap.
- **Speed, with decisions unchanged:**
  - A pair's 7-day rank sum is an exact upper bound on what it adds. A package's sum bounds
    its shared slots.
  - Packages and plain pairs are evaluated lazily, in order of that bound.

## Bake-off (lab: `bench/lab2.py`, world_2 quarters, product planner in process)

Seeds drawn by me: small 401-416, default 501-508, large (300/20/100/600/180) 601-603.
The rows are in `bench/rows/bake1/` (logs in `bench/runs/`) and the summaries in `bench/rows/bake1/summary-*.json`.

| arm | idea | small | default | large | score_mean (27) | broken |
|---|---|---:|---:|---:|---:|---:|
| pair | a slot is worth its best single pair (the stage-1 idea, sharing only as a side effect) | 27.83 | 51.21 | 60.88 | 38.42 | 0 |
| cand | a shared slot is worth the sum over the deployments it moves | 29.32 | 58.91 | 66.30 | 42.20 | 0 |
| **free** (landed) | cand + free riders | **29.42** | **59.34** | **67.13** | **42.47** | 0 |

**Why it wins:**
- Slots bind hard in stage 2. On default quarter 501, doubling the slots halves the
  candidate's loss: 22.8M → 10.6M with 2× slots → 7.2M with 4×.
- Valuing a shared slot by everything it fixes is therefore worth 4-7 points on the default
  and large families over valuing it by its best single pair.

**Where it gains least:** small quarters.
- Small 403 gains only 8.8%.
- With unlimited slots that quarter's loss is still 1.23M against our 1.31M. Most of its
  loss has no fix released yet, or waits for windows.

**Tuning, flat:** small 701-716 and default 801-806 (`bench/rows/tune1/`). No variant moves
the score by more than 0.7, so the stage-1 constants stay.
- RANK_DAYS 5 or 10, instead of 7.
- GAP_POWER 0 or 0.5, instead of 0.2.
- TARGET_DAYS 14 or 60, instead of 30.

## Rules

- `stage-2/tests/test_planner.py` has 259 tests. Among them:
  - the reference walk with shared slots once full;
  - the same version written two ways;
  - plain slots vs shared slots;
  - frozen deployments;
  - the product version order (crane `~` and epochs);
  - rules 3 and 4 with slot counting on 80 random states × 2 policies;
  - map vs list input with inputs left unchanged.
- The whole stage-2 suite passes: `python -m pytest stage-2/tests -q` gives 707 passed
  (system Python 3.11, which has orjson).
- Every lab and HTTP quarter has 0 broken. The world_2 instrument checks rules 3 and 4
  with slot cost, windows, freezes and yanks on every plan.

## Timing at the largest volume (`bench/vol2.py`, ~41.9k open exposures)

Build: 300 deployments × 30 packages, 100 packages (25 per ecosystem) × 30 releases, 600
advisories, 10 deployments frozen. Times are wall time, the best of 3, on the worst weekday,
on a shared host.

| policy | slots 6 | slots 18 | slots 1000 |
|---|---:|---:|---:|
| candidate | 14 ms | 22 ms | 63 ms |
| reference | 22 ms | 16 ms | 18 ms |
| candidate, every deployment in its window (stress) | 44 ms | 70 ms | 162 ms |
| reference, every deployment in its window (stress) | 84 ms | 51 ms | 56 ms |

## HTTP bench (`bench/bench2.py`, image built from stage-2/, 2 vCPU / 3 GiB, ports 18203/18204)

The HTTP losses equal the lab's to the unit for both arms on the same quarters. For example,
small 1101 is 2,179,847 / 1,352,632 in both. Rows are in `bench/rows/http/`.

| group | seeds | score_mean | broken | slowest response |
|---|---|---:|---:|---:|
| small | 1101-1104 | 35.70 | 0 | 0.032 s |
| default | 1201-1202 | 62.90 | 0 | 0.032 s |

Default 1201: control 72,784,052, candidate 27,989,939. Default 1202: control 53,903,490,
candidate 19,271,406. Summary: `bench/rows/http/summary.json`.
