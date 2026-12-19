[CLOSE] stage=2 sha=f7811186a7d249dd6769d8cc0d7fb66bbbf336c4

# Stage 2 report

Machine-readable twin: `evidence/stage-2/report.json`, valid against `factory/templates/stage-report.schema.json`.

## Outcome
- Outcome: passed
- Closing SHA: f7811186a7d249dd6769d8cc0d7fb66bbbf336c4 (verdict: `evidence/stage-2/verdicts/`)
- Blockers: none
- Wall time: 2026-12-19 18:52Z (stage 2 kickoff, [CARRY] 8d65339) to 19:07:11Z (PASS verdict)

## Requirements
- Ledger rows: 14 (added from the jury map: 0; acceptance of R2.4, R2.6, R2.7, R2.10 widened after the cross-check)
- Rulings: 4 (`evidence/stage-2/rulings.md`): R-5 page/asset serving, R-6 server-rendered value, R-7 click semantics, R-7a burst maximum

## Work
- Work items: 3 (Engineer 1: serve page; Designer 1: page + RUN.md, browser check PASS at 3 widths and dark mode; Optimizer 1: browser e2e/offline/regression checks; the Dockerfile carried from stage 1 needed no change; evidence still arriving at close)
- Candidates: 1
- Failed verdicts: none
- Internal finding: the Engineer's own template test counted testid strings (2 hits including a JS selector); fixed in evidence (ac907de), no product change

## Jury
- Sealed suite: 19 Chromium tests in 1 sealed version, plus the stage-1 sealed suite (28) as regression on the stage-2 image (28/28); fault calibration: 2 deliberately broken pages (local count + separators; CDN script + double POST) both caught (3 and 6 failing tests); reference page 19/19
- External acceptance: claimed stage 2 (stage 1 8/8, stage 2 4/4); escapes: none
- Objective: none
