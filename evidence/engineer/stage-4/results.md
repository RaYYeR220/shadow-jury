# Engineer — stage 4 checks (WI-23)

## In-process world_4 (no HTTP): `python evidence/engineer/stage-4/inproc.py <seed> <profile>`

Largest quarter of each profile (300 deployments, 180 days); candidate planner; world_4.audit
(every record, the summary, reads of the past, then every `known` read the world kept); then a
restart from the data directory and a comparison of the export.

| profile     | calls  | slowest call | play | audit | known reads | restart export |
|-------------|--------|--------------|------|-------|-------------|----------------|
| standard    | 33 692 | 0.188 s      | 98 s | 11 s  | 76          | identical      |
| shared      | 33 765 | 0.125 s      | 92 s | 12 s  | 76          | identical      |
| staggered   | 34 156 | 0.141 s      | 109 s| 13 s  | 76          | identical      |
| interrupted | 34 127 | 0.157 s      | 139 s| 13 s  | 76          | identical      |

Seed 11, all exit 0. Slowest call includes the in-process plan (planner share ≤ 0.19 s).
The service's share of a play is about 60 % of its time, mostly per-call event-loop overhead
of the harness; the rest is the simulator.

## Unit tests

`python -m pytest -q stage-4/tests`: 1016 passed, 2 failed — the Designer's `test_validate`
cases that see the local validator stand-ins (`known` in the query results), which are not
part of any commit.

## In-network, full volume (2 vCPU / 3 GiB, PLANNER=candidate, seed 61, largest quarter)

`innet4.sh <image> <out> 61 candidate <profile>`, logs in `runs/`. Each run plays and audits
the quarter (all `known` reads included), times past reads in bursts of 50, plans with 50
reads in flight, SIGKILLs and restarts, compares the export, and times export and import.

| | 790e7c0 standard | 790e7c0 interrupted | 790e7c0 shared/staggered | b180daa standard | b180daa interrupted |
|---|---|---|---|---|---|
| audit | passed | passed | passed | passed | passed |
| slowest call while playing | 0.115 s | 0.187 s | ≤ 0.195 s | 0.133 s | 0.197 s |
| GET /exposures as_of (+known), 50 in flight | ≤ 0.062 s | ≤ 0.091 s | ≤ 0.075 s | ≤ 0.059 s | ≤ 0.063 s |
| GET /summary as_of, 50 uncached | 0.414 s | 0.477 s | ≤ 0.417 s | 0.178 s | 0.251 s |
| GET /summary as_of+known, 50 uncached | 0.492 s | 0.575 s | ≤ 0.573 s | 0.251 s | 0.324 s |
| POST /plans slots 40, 50 looping readers | 0.663 s | 0.612 s | ≤ 0.573 s | 0.783 s | 0.549 s |
| POST /plans slots 40, burst of 49 reads | 0.253 s | 0.246 s | ≤ 0.190 s | 0.234 s | 0.222 s |
| POST /plans slots 1000, burst of 49 reads | **1.014 s** | **8.776 s** | **7.871 s** (staggered) | **1.006 s** | **8.744 s** |
| SIGKILL + start: export identical | yes | yes | yes | yes | yes |
| export (3×) | ≤ 0.095 s, 40 MB | ≤ 0.094 s, 44 MB | ≤ 0.113 s, 47 MB | ≤ 0.108 s | ≤ 0.099 s |
| import, re-export identical | 0.866 s, yes | 0.974 s, yes | 0.995 s, yes | 0.837 s, yes | 0.821 s, yes |
| errors / dropped / gave up in log | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

Plans with 1000 slots: the candidate planner alone takes 5.0 s on the interrupted state of day
180 (reference policy 2.8 s, guard alone 0.35 s; `planprof4.py`), reported as F4-E1 for WI-24.
