[CLOSE] stage=<n> sha=<closing sha>

# Stage <n> report

Machine-readable twin: `evidence/stage-<n>/report.json`, valid against `factory/templates/stage-report.schema.json`.
This file is `evidence/stage-<n>/report.md`.

## Outcome
- Outcome: <passed | blocked>
- Closing SHA: <sha, or "none">
- Blockers: <each blocker with its evidence path, or "none">
- Wall time: <kickoff UTC> to <PASS verdict UTC>

## Requirements
- Ledger rows: <n> (added from the jury map: <n>)
- Rulings: <n> (`evidence/stage-<n>/rulings.md`)

## Work
- Work items: <n> (Engineer <n>, Optimizer <n>, Designer <n>)
- Candidates: <n>
- Failed verdicts:
  - <sha>: <n> findings, changed work: <yes|no>

## Jury
- Sealed suite: <n> tests in <v> sealed versions; fault calibration caught <n> of <n> applied faults
- External acceptance: claimed stage <n>; escapes (failures the sealed suite missed): <ids, or "none">
- Objective: control vs candidate on <n> sealed scenarios: broken <n>, mean clamped gain <x>, slowest <s> s

## report.json skeleton
```json
{
  "stage": 0,
  "outcome": "passed",
  "closing_sha": "<sha or null>",
  "requirements": {"rows": 0, "added_from_jury_map": 0, "rulings": 0},
  "work_items": {"engineer": 0, "optimizer": 0, "designer": 0},
  "candidates": 0,
  "failed_verdicts": [{"sha": "<sha>", "findings": 0, "changed_work": true}],
  "jury": {"tests": 0, "seal_versions": 0, "faults_applied": 0, "faults_caught": 0},
  "external": {"claimed_stage": 0, "escapes": []},
  "objective": {"scenarios": 0, "broken": 0, "mean_clamped_gain": null, "slowest_s": null},
  "blockers": []
}
```
