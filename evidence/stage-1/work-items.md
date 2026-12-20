# Work items: stage 1

Base: `main` (seal pending). Ledger: `evidence/stage-1/ledger.md`. Rulings: `evidence/stage-1/rulings.md`.

| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-1 | Engineer | ADR: architecture, storage, durability, concurrency, planner interface | R1.9–R1.17, R1.51–R1.53 | `evidence/adr/0001-stage-1-architecture.md` | done 993184c |
| WI-2 | Engineer | Service core: server, store, auth, all endpoints, exposures, summary, idempotency, durability, export/import, Dockerfile, RUN.md | R1.1–R1.3, R1.6–R1.22, R1.28–R1.48, R1.50–R1.53 | `stage-1/` except Designer/Optimizer files | done, merged aabcd78; open: in-network burst + 180-day restart timing |
| WI-3 | Designer | Versions, ranges, names, strict request validation | R1.23–R1.27, R1.29, R1.31 (body), R1.18, R1.25, R1.35–R1.41, R1.44, R1.45, R1.50 (shape) | `stage-1/app/versions.py`, `stage-1/app/validate.py`, `stage-1/tests/test_versions.py`, `stage-1/tests/test_validate.py` | done, merged 5d3d470 (165 tests) |
| WI-4 | Optimizer | Planner: §14 reference policy + candidate policy, rules 3/4, PLANNER switch, practice bench vs world_1 | R1.4, R1.5, R1.22, R1.46, R1.47, R1.49 | `stage-1/app/planner.py`, `stage-1/tests/test_planner.py`, `evidence/optimizer/stage-1/` | done, merged ca6a446 (bench n=10 gain 48.45, 0 broken) |
| WI-6 | Designer | Black-box contract probe (error order, auth matrix, tokens, idempotency, lifecycle, pagination, summary oracle, export/import) | R1.30–R1.35, R1.42–R1.44, R1.48, R1.51, R1.53 | `evidence/designer/stage-1/contract.py` | assigned |
| WI-5 | Designer | In-network contract & load smoke client (50 in flight, kill -9 restart, latency) as evidence | R1.13–R1.17, R1.52 | `evidence/designer/stage-1/` | assigned (after WI-3) |

## Blocked-on
- (cleared) Seal b7a7a49 merged at 0d76048; product commits released.
- Candidate 1 ca6a446f6c0a53edc459077b6f491c4f18fd029b sent to Examiner: awaiting [VERDICT].
- WI-5/WI-6 re-run on ca6a446: Designer. Latency 0.36 s investigation: Optimizer.
- (cleared) WI-2 validation: WI-3 merged 5d3d470.
- WI-5/WI-6 runs: first Engineer build / first integrated SHA.

## Rework budget
(none used)

## Candidates
- C1 ca6a446f6c0a53edc459077b6f491c4f18fd029b: FAIL x2 (verdict-1, verdict-2) — gate defects only (integrity merges → R-13; external step folder + claimed_stage type → seal v4). Product: suite 434/434, objective 0 broken gain 41.98, external 8/8 by hand.
- C2 fb7bb5b2ac84cd48067a3551ea5983ffd0318fad (same stage-1/ as C1, seal v4): sent.

## Carry-forward notes
- Latency margin (Optimizer WI-4 follow-up, d46036a): worst answer 0.14 s; GC full passes up to 55 ms and a deep copy of state per plan. Candidate items for stage 2: gc.freeze() after reset/recover/import, no deep copy into the planner.

## Rework (from seal v5, finding F1-1)
| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-7 | Engineer | Export ≤0.5 s, import ≤3 s at full volume (F1-1); rework round 1/2 | R1.16, R1.53 | Engineer's core files | assigned |
| WI-8 | Optimizer | Planner gain on small/wide families; 0 broken | R1.49, R1.4, R1.5 | `stage-1/app/planner.py`, tests | assigned |
| WI-9 | Designer | In-network full-volume timing probe for export/reset/import | R1.16 | `evidence/designer/stage-1/` | assigned |
- Seal v5 merged at 5284bef. C2 fb7bb5b superseded (carries seal v4).
- Blocked-on: next candidate ← WI-7 (+ WI-8 if it lands in time).
- WI-7 merged at 3c93faf (export 0.18 s, import 0.35 s in-network).
- C3 3c93faf4f945174c90ab30fc5432f996baa58bef (seal v6 + WI-7): sent. Designer re-verifying F-V1 on it.
- C3 3c93faf: FAIL (verdict-3) — F3-1 R1.16: POST /plans 1.04 s at ~42.4k open exposures after kill-restart. All other steps pass (suite 434/434, objective 0 broken gain 41.98, external claims 1).
| WI-10 | Engineer | Core plan path: no deep copy, GC off request path, plans after restart ≤0.3 s (F3-1); core rework round 2/2 | R1.16 | core files | assigned |
| WI-11 | Optimizer | make_plan ≤50 ms at ~42k exposures, decisions unchanged (F3-1) | R1.16, R1.49 | `stage-1/app/planner.py` | assigned |
| WI-12 | Designer | volcheck at ~42k exposures + kill-restart + 180 plans | R1.16 | `evidence/designer/stage-1/` | assigned |
- Blocked-on: candidate 4 ← WI-10 + WI-11.
- WI-8 merged 16d1554; WI-10 merged 9bf6aa2/a8239d3/e7d6cab/223cbf3; WI-11 merged cfb68b5; WI-12 evidence: plans max 0.226 s at 53k open.
- C4 223cbf343829c7cacf6edf7b6fb10cd8f0808e7c (seal v7 + WI-8/10/11): sent.
