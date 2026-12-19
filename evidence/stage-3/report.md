[CLOSE] stage=3 sha=85431cc014f40cb5a6c2fb086daaf633c6c9c5d8

# Stage 3 report

Machine-readable twin: `evidence/stage-3/report.json`.

## Outcome
- Outcome: passed
- Closing SHA: 85431cc014f40cb5a6c2fb086daaf633c6c9c5d8 (verdict: `evidence/stage-3/verdicts/`)
- Blockers: none
- Wall time: 19:08Z (stage 3 kickoff, [CARRY] 7a2d197) to 19:20:58Z (PASS verdict)

## Requirements
- Ledger rows: 9 (added from the jury map: 0; R3.6 acceptance widened with the jury's seeds and burst shapes)
- Rulings: 1 (`evidence/stage-3/rulings.md`: R-8 single lock + transport hardening, no behaviour change); process ruling to the Optimizer on host-port use (TIME_WAIT exhaustion)

## Work
- Work items: 3 (Engineer: audit found the carried code already atomic, tests only; Optimizer: burst harness, 218 bursts 0 failures; Designer: RUN.md + browser-under-burst check)
- Candidates: 2
- Failed verdicts:
  - e5c9ffe: 0 product findings, changed work: no. Seal-order artefact: a seat merged main (with the [CARRY]) before the seal existed; gate v2 proves the merge equals the carry tree. Process fix for stage 4: no seat merges main between [CARRY] and the seal announcement.
- Environment hazard found: host ephemeral ports exhausted by fresh-connection load (WinError 10048); mitigated by in-network load and draining TIME_WAIT before gate runs.

## Jury
- Sealed suite: 19 tests in 1 sealed version (bursts of 20/50 from host and Docker network); fault calibration: a read-sleep-write reference failed 17 of 19 (caught); stage-1 (28) and stage-2 (19) regression on the stage-3 image
- External acceptance: claimed stage 3 (8/8, 4/4, 2/2); escapes: none
- Objective: none
