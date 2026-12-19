# Optimizer evidence, stage 1 (WI-4)

Policy code: `stage-1/app/planner.py` (both arms; `PLANNER=reference|candidate`, R-2).
Unit tests: `stage-1/tests/test_planner.py` (incl. rules 3/4 on 60 random states per policy).

## The objective (spec §11) and what moves it
Loss = Σ over days of the weights of exposures that hold after the day's plan.
weight = criticality × severity × 10 (exploited) × 5 (past fix-by). The only lever is the plan:
which (deployment, package) pairs get a slot and to which version. A probe of the lab
(`bench/probe2.py`) shows plans are capacity-bound: ~300-400 windowed closable pairs vs 36/12
slots, and most loss sits on closable exposures waiting for a window or a slot. So the value
of one slot is what decides.

## Candidate policy (winner)
Per windowed (deployment, package) with an open, closable exposure:
* target = released version newer than the running one that removes the most weight over the
  next 30 days: Σ closed exposures minus Σ exposures it would open (a version inside another
  advisory's range opens a new exposure with a fresh fix-by). Ties → newest.
* rank = weight that upgrade removes over the next 7 days (counts an imminent 5x overdue step)
  × (days to the deployment's next window)^0.2.
* take the top `slots`. Every ranked pair closes ≥1 open exposure, so rule 4 holds.

Why it wins over §14: §14 spends a slot per *exposure* and picks the oldest version that fixes
only that advisory, so a package with several advisories costs several days of slots and its
other exposures keep weighing; the candidate closes them all with one slot. Where it loses
least/gains least: small quarters (fewer advisories per package, less to group), ~22-31%.

## Bake-off (lab, in-process; world_1.World enforces rules 3/4 and the exposure list)
`bench/lab.py` seeds 101-110 / 201-208 (mean clamped gain vs control, %):

| policy | idea | gain |
|---|---|---:|
| g1 | grouped per pair, best target today, rank by today's weight | 45.8 |
| gap | grouped, rank by weight × days to next window (deferral cost) | 41.6 (newest) / 36.7 |
| h7 | grouped, rank by 7-day weight, oldest best target | 47.7 |
| h7new | grouped, 7-day rank, newest best target | 50.1 / 52.0 |
| h7new_g2 | h7new × gap^0.2 | **52.7** (s201-208) |
| h7new_hz | h7new + exploit likelihood hazard | 52.3 |
| h7newfill | h7new + spare slots to newest clean version | 50.2 |

Full deferral-cost ranking (`gap`) loses: under a persistent backlog a skipped every-day
deployment does not get done tomorrow either, so the window gap is a weak signal; a mild power
(0.2) helps a little. Paired bake-off on fresh seeds 301-310: `bench/bakeoff.md`.

## HTTP bench (the real image, 2 vCPU / 3 GiB per arm, through world_1.Http, audited)
`bench/bench.py`; rows in `bench/rows/`, summary `bench/summary-http.json`.
Seeds: default 1001-1006, large 2001-2002 (300 deployments, 180 days, 600 advisories), small
3001-3002.

## Decision time at the largest volume
`bench/timing.py 2001` (in process, largest quarter, 180 plans, input conversion included):
reference median 12.9 ms / max 39.1 ms; candidate median 16.8 ms / p95 31.6 ms / max 38.1 ms.
Over HTTP the slowest single response of the candidate in any bench quarter was 0.36 s
(default seed 1005; large quarters 0.172 s).

## Latency follow-up (Lead request after candidate 1, main ca6a446)
Question: which request was the 0.36 s slowest answer (default seed 1005), and can its cause
grow on a slower host?
* Replayed seed 1005 over HTTP 3x on the candidate image (`bench/slowest.py`, rows
  `bench/runs/slowest.jsonl`): slowest 0.047 / 0.032 / 0.063 s, same loss 36,611,057 each
  time. The 0.36 s did not reproduce; it was a one-off host stall (other seats' jobs share the
  machine; Windows timer resolution is ~16 ms).
* Largest quarter (seed 2001) over HTTP, per route (`bench/runs/slowest-large.jsonl`): slowest
  0.141 s = a scan; plans max 0.125 s / mean 0.030 s; advisories 0.110 s; changes 0.109 s.
  Slow answers spread over every write route, so the shared cause is outside the planner.
* In process (`bench/inproc_profile.py`, `bench/gcprobe.py`, real Service + journal fsync):
  plans mean 25 ms at full volume; Python gen-2 GC pauses up to 55 ms hit whichever request is
  running (GET /exposures normally 1 ms, seen at 50-112 ms). One in-process plan took 417 ms
  while the Examiner's gate ran on the same host: CPU contention scales every number.
* What can grow on a slower host: GC pauses (heap size grows with the 180-day state) and the
  core's per-plan deep copy of the whole state (`planning.planner_input`), which also feeds GC.
  The planner itself is ~17 ms median / 38 ms max at full volume.
