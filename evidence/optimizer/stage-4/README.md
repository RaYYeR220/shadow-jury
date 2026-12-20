# Optimizer, stage 4: the planner with revisions, late scans, acceptances and failures (WI-24)

The product files are `stage-4/app/planner.py` and `stage-4/tests/test_planner.py`.

The interface is R4-12, an extension of R3-10:
- each row of `open_exposures` carries `accepted_until` as of the plan's day;
- `fix_by` follows the severity on the plan's day;
- `advisories[a]` carries the current `ranges`, `severity` and `exploited_day`, plus `withdrawn_day`;
- the optional `planned` is `{deployment: {(eco, pkg): (day, version)}}`, taken from the plans of the last 14 days.

## What stage 4 changes for the decisions

- **Accepted risk (R4.20, R4.21, R4.24).** On a day it is accepted, an exposure weighs 0.
  - The reference leaves it off its list, and rule 4 does not count it.
  - The candidate values closing it only over the days after its `until` (`_span`), within its 7-day rank and 30-day target horizons.
- **Amendments and withdrawals (R4.10, R4.12).**
  - The planner reads the current ranges and severity.
  - A withdrawn advisory covers nothing. `_Index` leaves it out, so a version inside its old ranges is a fine target and opens nothing.
- **Failed upgrades and late scans (R4.22, "Late scans").** After a plan, a pair whose running version is still older than the planned one has either failed or has a scan still to come.
  - A failed upgrade needs a slot again. A late scan means the slot would be wasted, because the World does not move a deployment to a version it already runs.
  - The candidate (`RECENT_DAYS = 3`) skips pairs planned in the last 3 days that it has not yet seen move, and spends the slot elsewhere.
  - Rule 4 still asks for such pairs when slots are left over.
  - This needs `planned`. Without it the candidate behaves as before.
- **The faster rule-3 check** of 40d514e is carried over. Its decisions are the same as before.

Everything else is as in stage 3: the slot greedy with sets of upgrades rule 3 needs together, free riders, spare slots, and rule-4 walks. See `evidence/optimizer/stage-3/README.md`.

## Bench

`bench/lab4.py` plays `world_4.World` quarters in-process against the product planner. It skips the World's read checks, since the lab measures plans and not reads. Its stand-in service keeps the state the planner reads: acceptances, amendments, withdrawals, `since` flags, late scans (an older scan changes nothing current), and the plan history for `planned`. Every arm is paired with the reference.

Seeds are my own. The families are:
- tiny: 20 deployments;
- small: 60 deployments;
- default, shared, staggered and interrupted: 200 deployments;
- large, large-shared and large-staggered: `largest()`.

### Ideas tried (`paired.py compare`, score_mean = mean clamped gain over the reference)

`rows/idea1/` covers tiny and small (seeds 811-830) and default, interrupted and shared (seeds 811-812):

| arm | idea | score_mean | losses |
|---|---|---:|---:|
| cand | stage-3 candidate with acceptances | 38.82 | 1 |
| recent3 | skip pairs planned within 3 days and not seen moved | **40.76** | 1 |
| recent7 | the same within 7 days | 39.54 | 3 |
| cap3 | at most 3 deployments per version for free rides and spare slots | 38.22 | 1 |

- `cap3` loses on every family. Narrowing the free-ride and spare moves trades away more gain than the rare loss it prevents; stage 3 showed the same when they were removed outright.
- `recent7` waits too long on failed upgrades in tiny fleets.

`rows/recent2/` uses fresh seeds: tiny and small 831-850; default, shared, staggered and interrupted 831-832.

| arm | score_mean |
|---|---:|
| cand (no skip) | 40.74 |
| 2 days | 41.73 |
| 3 days | 41.94 |
| 4 days | 42.00 |
| 5 days | 41.96 |

A window of 3 to 5 days is flat. I chose 3, the shortest window inside the plateau: it re-plans a failed upgrade soonest.

Per family, 3 days against no skip: default +2.55, interrupted +1.85, shared +1.85, small +2.17, staggered +1.85, tiny -0.1.

### Largest sizes (`rows/bake1/`, seed 851)

| family | reference loss | candidate loss | gain |
|---|---:|---:|---:|
| large | 1,342,565,425 | 443,264,968 | 67.0 |
| large-shared | 1,463,761,162 | 561,455,134 | 61.6 |
| large-staggered | 1,445,947,667 | 578,859,122 | 60.0 |

All three have 0 broken plans. The candidate's score_mean is 62.87 (`summary-candidate.json`).

## Decision time

Measured with `bench/time4.py --no-gc`, which times both policies on every plan's state during a play. Garbage collection is kept out of the timed call, since the service freezes its heap. Each run is seed 852, 180 plans.

| family | candidate median | candidate p95 | candidate max | reference max |
|---|---:|---:|---:|---:|
| large-shared | 15 ms | 38 ms | 56 ms | 41 ms |
| large-staggered | 20 ms | 31 ms | 48 ms | 26 ms |

`slowest_s` in the lab rows (up to 0.39 s) includes the lab process's own garbage-collection pauses.

## Commands

    python evidence/optimizer/stage-4/bench/lab4.py --seeds 831-850 --family small \
        --policies reference cand=app.planner:candidate:RECENT_DAYS=0 r3=app.planner:candidate:RECENT_DAYS=3 \
        --out evidence/optimizer/stage-4/bench/rows/recent2
    python factory/tools/paired.py compare --a .../summary-cand.json --b .../summary-r3.json
    python evidence/optimizer/stage-4/bench/time4.py --family large-shared --seed 852 --no-gc

## Large slot counts (F4-E1, R4.26)

At slots=1000 on the largest world_4 state (seed 61, interrupted, day 180), the reference took 2.8-3.1 s and the candidate 5.1 s. Four changes leave every decision exactly as it was:

- **Pruning in the set search.** Before queueing a mend, `_Plan.viable` checks three necessary conditions:
  - each of the release's own requirements can still be met;
  - the packages fixed so far allow the key;
  - each running holder either allows it or has a newer release that does.

  Pruned branches could never become a set rule 3 allows, so the order and the first set found are unchanged. The candidate's bounded searches (`limit` set) skip the pruning, which keeps their 400-node budget spending as before.
- **A memo of failed targets.** A search that runs out of queue records its targets against the deployment's `stamp`. Until the deployment changes, the same search is not repeated.
- **Incremental rule-4 walks.** `_walks` re-examines only rows of deployments that changed since their last check. The order is the same as a full rescan.
- **A rule-3 check on changed packages only.** `_Dep.broken` relies on the planned upgrades already holding. It checks:
  - the new packages' own requirements;
  - the requirements of planned upgrades on them, through a reverse map cached per `stamp`;
  - the requirements of running holders on them.

  `broken_full` keeps the old full check. A test hook asserted that both agree on every call: in all 517 planner tests and in 74,992 calls on the two large states.

In-process plan time, seed-61 states at day 180, with the same plans as 084fe1e at every slot count:

| state | policy | slots 40 | slots 400 | slots 1000 | 1000 on 084fe1e |
|---|---|---:|---:|---:|---:|
| interrupted | reference | 0.029 s | 0.123 s | 0.123 s | 2.960 s |
| interrupted | candidate | 0.059 s | 0.113 s | 0.142 s | 5.162 s |
| staggered | reference | 0.025 s | 0.057 s | 0.059 s | 0.293 s |
| staggered | candidate | 0.038 s | 0.092 s | 0.098 s | 0.297 s |

Paired check, `rows/f4e1/`, seeds 861-880 small and 861-862 interrupted and staggered:
- score_mean 53.71;
- 24 wins, 0 losses, 0 broken;
- small alone gives 53.85, the same as 084fe1e on those seeds.
