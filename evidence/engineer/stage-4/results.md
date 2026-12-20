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

`python -m pytest -q stage-4/tests` on b180daa (main ad07ece merged): exit 0, 1092 passed.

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

## Import margin and plans under saturating reads (0f1ddcf, WI-23 follow-up, R4.26)

Changes in the core:
- **Import as exported.** A body laid out byte for byte as `export` writes it is imported
  without re-encoding its state: the signature is checked on those bytes. The HMAC and the
  durable write of the staged snapshot (`Journal.stage`) run in worker threads while the
  event-loop thread parses. Anything else (another layout, older versions, integers beyond 64
  bits) goes the old way through `_verified`.
- **Replies kept as bytes** (`app/replies.py`). The completed responses are 28 of the 44 MB.
  They stay as the document's bytes until a request first looks one up, and an export before
  then writes the same bytes back.
- **GC.** A state read in is frozen before cyclic GC resumes. Before, the first collection
  scanned every new object (0.08 s on the host).
- **Old state freed after the reply.** The replaced state is freed on the loop's next turn.
- **Reads wait briefly for a plan.** A read that arrives while a plan computes waits for it, up
  to `READ_WAIT` = 0.25 s, then runs alongside it. Before, 50 looping readers halved the plan
  thread's share of the GIL and queued its request in and out.

In process (`impfast.py`, 44 MB export of seed 61 interrupted, imported over a state of the
same size; old state freed synchronously in this harness):

| | before (b180daa) | 0f1ddcf |
|---|---|---|
| host | 0.36–0.40 s | 0.16–0.22 s |
| container, 2 vCPU / 3 GiB | 0.48–0.62 s | 0.18–0.27 s |

In-network (`innet4.sh <image> <out> 61 candidate <profile>`; logs `runs/run-0f1ddcf-*.txt`):

| | b180daa standard | b180daa interrupted | 0f1ddcf standard | 0f1ddcf interrupted |
|---|---|---|---|---|
| audit, SIGKILL + start export identical | yes | yes | yes | yes |
| import (40 / 44 MB), re-export identical | 0.837 s | 0.821 s | **0.417 s**, yes | **0.413 s**, yes |
| POST /plans slots 40, 50 looping readers | 0.783 s | 0.549 s | **0.375 s** | **0.310 s** |
| slowest of those reads | — | 0.271 s | 0.283 s | 0.265 s |
| POST /plans slots 40, burst of 49 reads | 0.234 s | 0.222 s | 0.142 s | 0.150 s |
| GET /summary as_of+known, 50 uncached | 0.251 s | 0.324 s | 0.221 s | 0.319 s |
| export (3×) | ≤ 0.108 s | ≤ 0.099 s | ≤ 0.096 s | ≤ 0.098 s |
| POST /plans slots 1000 (F4-E1, planner) | 1.006 s | 8.744 s | 1.062 s | 8.518 s |
| reads during those 1000-slot plans | — | 0.490 s | 0.480 s | 0.777 s |
| errors / dropped / gave up in log | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

Of an in-network import, 0.13–0.30 s is moving the body: a junk body of the same size (40 MB),
refused at its first byte, takes that long (`posttime.py`). A larger uvicorn high-water mark
(1 MB, 4 MB) did not change it.

Reads during a plan that takes seconds (the 1000-slot planner of F4-E1) now wait 0.25 s first,
so the slowest of them went from 0.49 to 0.78 s. Once plans take under a second this becomes at
most 0.25 s plus the read's own time.

`python -m pytest -q stage-4/tests` on 0f1ddcf: exit 0, 1100 passed. New tests:
`test_replies.py` (4), and in `test_service_stage4.py`:
- an import as sent replays the first bytes and survives a restart;
- an edited export is refused and changes nothing;
- integers beyond 64 bits take the exact path;
- a read waits for a short plan.

## Candidate 1 (3c7f2b7): plans at 40/400/1000 slots and rule 4, in-network

Image built from main 3c7f2b7: core 05fe380 plus the F4-E1 planner fix 1b8cc84. Setup:
`innet4.sh`, 2 vCPU / 3 GiB, PLANNER=candidate, seed 61, largest quarter. Logs:
`runs/run-3c7f2b7-*.txt`. In each profile:
- The world plays the quarter and passes `world_4.audit`. The play's output was cut with
  `tail -5` and lost the audit line (now `tail -8`). The audit did run: the next lines print
  only after `audit` returns.
- The world then makes 5 plans each at 40, 400 and 1000 slots with `World.plan`, which holds
  each plan to rules 3 and 4 itself (`closing` over every unaccepted open exposure with the
  slots left), with 49 reads in flight.
- Then come the timing steps, SIGKILL and start, and import. The guard's "gave up" lines are
  printed with their days.

| | interrupted | staggered | standard |
|---|---|---|---|
| World.plan slots 40 / 400 / 1000: rules 3+4 | 5/5, 5/5, 5/5 ok | 5/5, 5/5, 5/5 ok | 5/5, 5/5, 5/5 ok |
| World.plan slots 1000, plan HTTP time max | 0.442 s | 0.471 s | 0.416 s |
| POST /plans burst 49, slots 40 | 0.101 s | 0.101 s | 0.152 s |
| POST /plans burst 49, slots 400 | 0.448 s | 0.197 s | 0.187 s |
| POST /plans burst 49, slots 1000 | 0.474 s | 0.429 s | 0.427 s |
| reads during those bursts, max | 0.452 s | 0.501 s | 0.431 s |
| POST /plans slots 40, 50 looping readers | 0.279 s | 0.312 s | 0.323 s |
| SIGKILL + start, export identical | yes | yes | yes |
| import, re-export identical | 0.385 s | 0.450 s | 0.418 s |
| errors / dropped / planner failed | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| guard "gave up" lines (days) | 186, 192, 193, 194, 195, 207, 211, 213 | 191, 192, 195, 212, 213, 214 | none |

The world-checked plans are days 181–195. Of the "gave up" days, 186 and 192–195 (interrupted)
and 191, 192, 195 (staggered) are world-checked plans, and every one of them passed rule 4.
`World.plan` runs `closing` whenever a plan uses fewer slots than it has; a full plan meets
rule 4 as it is. I did not record how many slots each of these plans used.

The give-ups are rule-4 set searches stopped at their set cap ("after N sets"), not at the
time limit. They repeat on a few pairs: d028/d240/d171 lib001, d171/d215/d271 lib013,
d028 lib005. They are searches for sets that do not exist, and the guard stopped looking. No
closing set was left out.

The other give-up days (interrupted 207, 211, 213; staggered 212–214) come from the HTTP-only
burst steps that follow, which the world does not check. They are the same pairs.
