[CLOSE] stage=1 sha=223cbf343829c7cacf6edf7b6fb10cd8f0808e7c

# Stage 1 report

Machine-readable twin: `evidence/stage-1/report.json`, valid against `factory/templates/stage-report.schema.json`.
This file is `evidence/stage-1/report.md`.

## Outcome
- Outcome: passed
- Closing SHA: 223cbf343829c7cacf6edf7b6fb10cd8f0808e7c (verdict: `evidence/stage-1/verdicts/verdict-4.json`)
- Blockers: none
- Wall time: 2026-12-19 19:44 UTC (kickoff) to 2026-12-20 00:32 UTC (PASS verdict)

## Requirements
- Ledger rows: 53 (added from the jury map: 0)
- Rulings: 13 (`evidence/stage-1/rulings.md`)

## Work
- Work items: 12 (Engineer 4: WI-1, 2, 7, 10; Optimizer 3: WI-4, 8, 11; Designer 5: WI-3, 5, 6, 9, 12)
- Candidates: 4 (C2 fb7bb5b superseded by seal v5 before it was run)
- Failed verdicts:
  - ca6a446 (verdict-1): 0 product findings, changed work: no — gate defects (integrity on merge commits → R-13; external step output folder)
  - ca6a446 (verdict-2): 0 product findings, changed work: no — gate defects (external step folder; `claimed_stage` string) → seal v4
  - 3c93faf (verdict-3): 1 finding (F3-1, R1.16: POST /plans 1.04 s at full volume after restart), changed work: yes (WI-10, WI-11)
- Findings outside verdicts: F1-1 (R1.16, export 1.95 s; from seal v5 fault calibration) → WI-7; F-V1 (R1.16, reads queued behind import; Designer probe) → WI-7.

## Jury
- Sealed suite: 434 tests in 7 sealed versions; fault calibration caught 13 of 13 applied faults (12 host-side + 1 delay mutant in-network, seal v5)
- External acceptance: claimed stage 1; escapes (failures the sealed suite missed): none
- Objective: control (PLANNER=reference, §14) vs candidate on 8 sealed scenarios: broken 0, mean clamped gain 43.20 (min 18.5; default 51.5, dense 56.1, largest 50.6, wide 40.2, small 22.2), slowest 0.091 s

## Evidence
- Ledger, rulings, work items: `evidence/stage-1/`
- ADR: `evidence/adr/0001-stage-1-architecture.md`
- Seat evidence: `evidence/engineer/stage-1/`, `evidence/optimizer/stage-1/`, `evidence/designer/stage-1/`
- Jury (published after PASS): `evidence/stage-1/jury/`
