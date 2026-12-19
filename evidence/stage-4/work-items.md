# Work items: stage 4

Base revision: main 89c4612 ([CARRY]). Rulings R-1, R-3..R-9 bind. NO seat merges main before the seal announcement.
File ownership this round is disjoint:
- Engineer: `stage-4/app/*.py`; tests in `evidence/engineer/stage-4/`.
- Optimizer: `stage-4/Dockerfile`, `.dockerignore` (expected unchanged); harness in `evidence/optimizer/stage-4/`.
- Designer: `stage-4/RUN.md`; `stage-4/app/static/**` must stay unchanged (R4.8); checks in `evidence/design/stage-4/`.

| WI | owner | title | requirements | status |
|----|-------|-------|--------------|--------|
| WI-11 | Engineer | `by` parsing/validation per R-9 before the lock; `Counter.increment(by)` adds inside the lock; 400 JSON for every invalid case; stage 1-3 tests stay green | R4.1-R4.7, R4.9, R4.10 | done b0dae96 (merged f4297fe); 43 OK, container bursts 0 failures |
| WI-12 | Optimizer | Amount-burst harness: 20 barrier-released clients sending by 1..20 (and random amounts, and 50 clients), seeds 0/7/1,000,000; serializability check (sorted by value, v_i - by_i == v_(i-1)); invalid requests interleaved in bursts never move the value; in-network volume, host capped (port rule); stage-3 burst rerun | R4.1, R4.5, R4.6, R4.9, R4.10 | done f7bdede; 133+21 amount bursts exact, stage-3 regression 218 exact |
| WI-13 | Designer | RUN.md documents `by` with the validation table; `by` contract check covering the R-9 table (0, -1, "5", 1.5, 2.0, true, null, [], {}, junk, extra keys, big int) plus "next request works normally"; page unchanged check (stage-2 shoot.py + stage-3 concurrency_check on the stage-4 image) | R4.1-R4.8 | done 6625c9b; by_check 100/100, stage 1-3 checks PASS on stage-4 image |

## Blocked-on
- Product WIs: Examiner [SEAL] stage 4 on main (Examiner holds the open item). WI-11, WI-12, WI-13 all built uncommitted, waiting on it; WI-12 runs also wait on WI-11 merged.

## Rework / retry budget
(none yet)
- Candidate 1: after seal v2 + gate merge.
