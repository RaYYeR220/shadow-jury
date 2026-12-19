[CLOSE] stage=1 sha=f199d6580340f44d3e5e992ed4beb226ed18ba0e

# Stage 1 report

Machine-readable twin: `evidence/stage-1/report.json`, valid against `factory/templates/stage-report.schema.json`.

## Outcome
- Outcome: passed
- Closing SHA: f199d6580340f44d3e5e992ed4beb226ed18ba0e (verdict: `evidence/stage-1/verdicts/verdict-2.json`)
- Blockers: none
- Wall time: 2026-12-19 18:19:12Z (job received) to 18:51:59Z (PASS verdict)

## Requirements
- Ledger rows: 23 (added from the jury map: 0; R1.4 acceptance widened to restarts after the cross-check)
- Rulings: 4 (`evidence/stage-1/rulings.md`): R-1 stack, R-2 bodies, R-3 concurrency/errors, R-4 seat checks live in `evidence/<seat>/`

## Work
- Work items: 4 (Engineer 2: ADR + server; Optimizer 1: Dockerfile + load check 11/11; Designer 1: RUN.md + contract check 31/31)
- Candidates: 3 (bf687ef superseded by seal v2 before a verdict; b3eeb08 FAIL; f199d65 PASS)
- Failed verdicts:
  - b3eeb08: 0 product findings, changed work: no (gate faults only: external `--out` pre-created; author-only integrity vs merges; fixed in gate v2, `evidence/stage-1/gate-notes.md`)

## Jury
- Sealed suite: 28 tests in 2 sealed versions; fault calibration: v1 killed 10 of 11 applied faults, v2 killed the survivor (11 of 11) (`evidence/stage-1/faultproxy.md`); lifecycle negative control failed exactly the 3 expected tests
- External acceptance: claimed stage 1, 8/8; escapes: none
- Objective: none (stage 1 is unscored)
