# Engineer stage-3 in-network evidence (WI-19, R3.24)

These runs measure the core of seat/engineer 6a04d52, not stage-3/ on main. The guard, the history and the
image are from e868008, and 2af7569 differs only in the plan commit's fsync path. The planner in these
images is the stage-2 one carried into stage 3, which ignores `requires`. That is why each quarter logs
10–16k `dropped` lines.

Tests on main's stage-3/ (2cfe965, with the WI-20 planner): `python -m pytest -q stage-3/tests` exited 0
with 1004 passed.

## innet3.sh: one largest world_3 quarter per profile (runs-e868008/)

Command: `innet3.sh engineer-exposure3:e868008 <out> 61 candidate <profile>`. Every run used
`--cpus 2 --memory 3g` and exited 0.

| Measurement | standard | shared | staggered |
|---|---|---|---|
| world_3.audit (rules 3 and 4, reads of the past) | pass | pass | pass |
| Slowest call during the quarter | 0.227 s | 0.150 s | 0.084 s |
| Slowest plan during the quarter | 0.084 s | 0.150 s | 0.078 s |
| 50 as_of reads at once | ≤ 0.050 s | ≤ 0.064 s | ≤ 0.059 s |
| Plans, 40 slots, a burst of 49 as_of reads during each, before and after SIGKILL | ≤ 0.160 s; reads ≤ 0.101 s | ≤ 0.229 s; reads ≤ 0.127 s | ≤ 0.232 s; reads ≤ 0.155 s |
| Plans, 1,000 slots, the same burst | ≤ 0.369 s | ≤ 0.369 s | ≤ 0.374 s |
| Plans, 40 slots, 50 readers looping (server saturated) | ≤ 0.745 s | ≤ 0.702 s | ≤ 0.754 s |
| Export identical after SIGKILL | yes | yes | yes |
| Export time | ≤ 0.096 s | ≤ 0.102 s | ≤ 0.091 s |
| Import time; re-export identical | 0.539 s; yes | 0.686 s; yes | 0.693 s; yes |

## loadprobe.sh: 50 readers looping on the staggered end state (2af7569)

| Load | Reads | Plans |
|---|---|---|
| Past (as_of) reads, with plans | 818–831 reads/s; p99 0.145 s; max 0.215 s | max 0.613 s (compute 0.12–0.18 s) |
| Current reads, with plans | 1040 reads/s; max 0.202 s | max 0.374 s |

Without the synchronous plan commit (e868008), the same past-read load gave plans up to 0.629 s. Before the
interval bisection, past pages cost up to 6 ms in process; after it, at most 1.4 ms.

What stage 3 reaches with 6a04d52 compared with 54a4cee:
- The rule-4 top-up runs as an incremental worklist with an exact failed-search memo. It gave identical
  plans on 32 states compared, and was 3–10x faster at 400 slots.
- The top-up stops searching 0.35 s after a plan starts (R3-10).
- Past pages bisect intervals by opening day.
- A plan's commit is synced without event-loop round trips.
