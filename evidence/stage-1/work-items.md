# Work items: stage 1

Base: `main` (seal pending). Ledger: `evidence/stage-1/ledger.md`. Rulings: `evidence/stage-1/rulings.md`.

| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-1 | Engineer | ADR: architecture, storage, durability, concurrency, planner interface | R1.9–R1.17, R1.51–R1.53 | `evidence/adr/0001-stage-1-architecture.md` | done 993184c |
| WI-2 | Engineer | Service core: server, store, auth, all endpoints, exposures, summary, idempotency, durability, export/import, Dockerfile, RUN.md | R1.1–R1.3, R1.6–R1.22, R1.28–R1.48, R1.50–R1.53 | `stage-1/` except Designer/Optimizer files | done, merged aabcd78; open: in-network burst + 180-day restart timing |
| WI-3 | Designer | Versions, ranges, names, strict request validation | R1.23–R1.27, R1.29, R1.31 (body), R1.18, R1.25, R1.35–R1.41, R1.44, R1.45, R1.50 (shape) | `stage-1/app/versions.py`, `stage-1/app/validate.py`, `stage-1/tests/test_versions.py`, `stage-1/tests/test_validate.py` | done, merged 5d3d470 (165 tests) |
| WI-4 | Optimizer | Planner: §14 reference policy + candidate policy, rules 3/4, PLANNER switch, practice bench vs world_1 | R1.4, R1.5, R1.22, R1.46, R1.47, R1.49 | `stage-1/app/planner.py`, `stage-1/tests/test_planner.py`, `evidence/optimizer/stage-1/` | assigned (after seal) |
| WI-6 | Designer | Black-box contract probe (error order, auth matrix, tokens, idempotency, lifecycle, pagination, summary oracle, export/import) | R1.30–R1.35, R1.42–R1.44, R1.48, R1.51, R1.53 | `evidence/designer/stage-1/contract.py` | assigned |
| WI-5 | Designer | In-network contract & load smoke client (50 in flight, kill -9 restart, latency) as evidence | R1.13–R1.17, R1.52 | `evidence/designer/stage-1/` | assigned (after WI-3) |

## Blocked-on
- (cleared) Seal b7a7a49 merged at 0d76048; product commits released.
- First [CANDIDATE]: WI-4 planner (Optimizer). Held so stage 1 closes with the candidate policy, not the §14 fallback.
- WI-5/WI-6 runs on aabcd78: Designer (in progress).
- (cleared) WI-2 validation: WI-3 merged 5d3d470.
- WI-5/WI-6 runs: first Engineer build / first integrated SHA.

## Rework budget
(none used)
