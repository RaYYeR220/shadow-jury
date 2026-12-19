# Work items: stage 3

Base revision: main 7a2d197 ([CARRY]). Rulings R-1..R-8 bind.
File ownership this round is disjoint:
- Engineer: `stage-3/app/*.py`; tests in `evidence/engineer/stage-3/`.
- Optimizer: `stage-3/Dockerfile`, `stage-3/.dockerignore`; burst harness in `evidence/optimizer/stage-3/`.
- Designer: `stage-3/RUN.md`, `stage-3/app/static/**` (no new elements; only if a check shows the page miscounts under concurrency); checks in `evidence/design/stage-3/`.

| WI | owner | title | requirements | status |
|----|-------|-------|--------------|--------|
| WI-8 | Engineer | Concurrency audit + transport hardening per R-8 (backlog >= 128, daemon threads, reuse addr, lock covers read-add-store only, no I/O under lock); unit stress test: 50 bursts x 20 simultaneous raw-socket clients from seeds 0 and 7, permutation check, 0 errors | R3.1, R3.2, R3.5, R3.7, R3.8, R3.9 | done 5c67ad3: audit found no change needed; tests 29 OK, container bursts 0 failures |
| WI-9 | Optimizer | Burst harness on the image under --cpus 2 --memory 3g: 20 barrier-released clients, separate fresh connections, 3 bursts from 0 and 3 from a nonzero seed, repeated >= 30 rounds, both from the host (port forwarding) and from a sibling container on the Docker network; report errors, permutation result, latency max/p99; also 100-client margin burst; stage-1 load_check rerun on stage-3 | R3.2–R3.9 | harness 2d277a3: 90 bursts 0 failed on carry app; app unchanged by WI-8, so it stands |
| WI-10 | Designer | Page under concurrency: 3 browser pages clicking while an API client bursts 20 increments; every page's final display after reload equals the server; each click's displayed value is a value the server returned; stage-2 shoot.py rerun on the stage-3 image; RUN.md mentions stage 3 and concurrency guarantee | R3.1, R3.2, R3.8 | done b576d02; concurrency check PASS on carry app; app unchanged by WI-8, so it stands |

## Blocked-on
- Seal on main 7a8b282 (cleared); gate a4f1517 merged at 1d966a3.

## Rework / retry budget
(none yet)
- Candidate 1: sent after WI-8 merge.
- Candidate 1 e5c9ffe: FAIL on seal order only (Optimizer's merge of main b3ae8d4 brought the carried stage-3/ tree before the seal; gate counted it as product). No product findings; no rework charged. Gate v2 (e6d2e93) uses b3ae8d4 as proven carry stand-in.
- Process fix for stage 4: seats must not merge main into their branches between [CARRY] and the seal announcement.
- Candidate 2: after gate v2 merge.
