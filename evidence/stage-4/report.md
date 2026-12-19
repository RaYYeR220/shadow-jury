[CLOSE] stage=4 sha=9f1d66e51e14999fc3440a67bbb30f715a9ad988

# Stage 4 report

Machine-readable twin: `evidence/stage-4/report.json`.

## Outcome
- Outcome: passed
- Closing SHA: 9f1d66e51e14999fc3440a67bbb30f715a9ad988 (verdict: `evidence/stage-4/verdicts/`)
- Blockers: none
- Wall time: 19:22Z (stage 4 kickoff, [CARRY] 89c4612) to 19:36:33Z (PASS verdict)

## Requirements
- Ledger rows: 10 (added from the jury map: 0)
- Rulings: 1 (`evidence/stage-4/rulings.md`: R-9 `by` parsing/validation; sealed by the Examiner in v2)

## Work
- Work items: 3 (Engineer: `by` atomic add + R-9 validation, 43 tests, removed Python's 4,300-digit int/str limit so no read can fail; Optimizer: amount-burst harness, 154 amount bursts + 218 stage-3 bursts exact, controls fail as expected; Designer: RUN.md + by_check 100/100, stage 1-3 checks on stage-4 image)
- Candidates: 1
- Failed verdicts: none
- Process: no seat merged main between [CARRY] and the seal (stage-3 lesson applied).

## Jury
- Sealed suite: 39 tests in 2 sealed versions (v2 added the R-9 cases); fault calibration: a reference without validation fails 12, a read-before-lock/write-after reference fails 12 (both caught); regression on the stage-4 image: stage 1 28/28, stage 2 19/19, stage 3 19/19
- External acceptance: claimed stage 4 (8/8, 4/4, 2/2, 10/10); escapes: none
- Objective: none
