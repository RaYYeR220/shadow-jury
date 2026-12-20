# Work items: stage 2

Base: `main` at CARRY 87f47a6 (seal pending). Ledger `evidence/stage-2/ledger.md`, rulings `evidence/stage-2/rulings.md`.

| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-13 | Designer | Versions for four ecosystems + validation of new fields/bodies | R2.3, R2.7–R2.18, R2.22, R2.24 (shape) | `stage-2/app/versions.py`, `stage-2/app/validate.py`, their tests | assigned (first) |
| WI-14 | Designer | Dashboard page | R2.27–R2.31 | `stage-2/app/dashboard.html`, `stage-2/tests/test_dashboard.py`, `evidence/designer/stage-2/` | assigned |
| WI-15 | Engineer | Core: ecosystems in records/order/filter, yanks, freezes, slot guard, planner input (R2-9), stage-1 import, export v2, /dashboard route | R2.1–R2.10, R2.19–R2.26, R2.27 (route) | `stage-2/` except Designer/Optimizer files | assigned |
| WI-16 | Optimizer | Planner stage 2: reference per R2.32, candidate with slot sharing, yanks, freezes; bench vs world_2 | R2.19–R2.21, R2.23, R2.25, R2.32, R2.33 | `stage-2/app/planner.py`, `stage-2/tests/test_planner.py`, `evidence/optimizer/stage-2/` | assigned |
| WI-17 | Designer | Contract probe stage 2 + Playwright dashboard walk (in-network) | R2.* | `evidence/designer/stage-2/` | assigned (after WI-13/14) |

## Blocked-on
- All product commits: Examiner [SEAL] stage 2 on `main`.
- WI-15/WI-16 use `versions.key(ecosystem, text)` from WI-13.

## Rework budget
(none used)
