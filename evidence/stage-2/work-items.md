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

## Progress
- Merged: WI-13 be7d78e, WI-15 0ed3eed/6887df5/eb3cc77 (rework 1: byte-exact replays), WI-14 6f79dab, WI-17 tools a7815db (1277/1277, walk 303/303), WI-16 0beef3e.
- C1 0beef3e8858af1061d0561778be3eaf2c9205da2: sent. Designer paired netcheck + Engineer both-PLANNER full-volume running.
- C1 0beef3e: FAIL (verdict-1) — 4 sealed-test errors only (heron epoch range; unauthenticated code), fixed in seal v4. Product: suite 636/640 (the 4), stage-1 regression 434/434, walk 17/17, objective 8/8 wins gain 55.74, external pass.
- C2 191b9c001e44345865cb3ab7ae086701a5968695 (same product, seal v4): sent.
