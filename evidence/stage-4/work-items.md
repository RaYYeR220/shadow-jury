# Work items: stage 4

Carry: 5dd6bbe13897604cf82ecfd3b81cfe68e7a3e114 (stage-3/ → stage-4/, accepted 9132486). Ledger R4.1–R4.26; rulings R4-1..R4-11.
No product commits before the stage-4 [SEAL] is on main.

| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-22 | Designer | Validation: amendment, withdrawal, flag `since`, acceptance bodies; `known` parsing | R4.2–R4.7 (shape), R4.16 (parse), R4.18 (shape) | `stage-4/app/validate.py`, `stage-4/app/versions.py`, their tests | assigned (first: post the interface) |
| WI-23 | Engineer | Core: ADR 0004; revisions by moment, withdrawal, since, exposure periods rebuilt on late scans, acceptances, `known` reads over the log prefix, floors, imports v1–v4, journal/export, guard (accepted), planner inputs (R4-8); re-apply 6a04d52 | R4.1–R4.24, R4.26 | `stage-4/` except the Designer's and Optimizer's files; `evidence/adr/0004-*.md` | assigned |
| WI-24 | Optimizer | Planner: reference per R4-8; candidate aware of accepted exposures, amendments and failed upgrades; narrower spare/free-ride moves; re-apply 40d514e; bench on world_4 paired with the reference | R4.21, R4.24, R4.25, R4.26 (plans) | `stage-4/app/planner.py`, `stage-4/tests/test_planner.py`, `evidence/optimizer/stage-4/` | assigned |
| WI-25 | Designer | Dashboard: `accepted_until` shown per row, a "known on day" control with as-of, withdrawn/amended state; contract probe, in-network walk and world_4 play | R4.6, R4.16, R4.17, R4.20 (visible); R4.* via the probe | `stage-4/app/dashboard.html`, `stage-4/tests/test_dashboard.py`, `evidence/designer/stage-4/` | assigned (after WI-22) |

## Blocked-on
- All product commits: the stage-4 [SEAL] on main.
- WI-23 needs the WI-22 interface, which the Designer posts in the room.
- WI-25 runs against a real service need WI-23 merged.

## Rework budget
- Two rework rounds per WI. On the third failure, restart from a clean context with the findings dossier. After that, the Lead re-plans.

## Progress
- Stage 3 closed on 9132486 (252d7d9). Carry 5dd6bbe. Kickoff sent in 2 parts.
- Seal v1 6a2a26d merged; R4-12 and R4-13 issued; implementers released at 74ac8cc.
- WI-22 8d75e14, WI-25 code 619aeeb and tools 4c64da8 merged at edd6924.
- Blocked-on: Designer WI-25 runs wait for WI-23 (Engineer) on main. Forward the merge SHA when it lands.
- WI-24 11371ca merged (1077 tests; lab4 skip-3d 41.94; large 62.87; max 56 ms).
- WI-23 790e7c0 merged; all four WIs on main at 084fe1e. Awaiting Designer netcheck and Engineer part 2 on 084fe1e, then CANDIDATE 1.
- F4-E1 (Engineer, in-network on 790e7c0): POST /plans slots=1000 at full volume takes up to 8.8 s (interrupted) and 7.9 s (staggered). Cause: planner.py (candidate 5.03 s, reference 2.83 s in-process). Routed to the Optimizer as WI-24 rework round 1 of 2. Candidate 1 is held until it is fixed.
- WI-23 e36a2d0 merged at c82da1e (in-network: audit pass, restart and export identical; plans slots 40 ≤ 0.234 s with burst). Engineer asked to raise import margin (0.83 s → ≤ 0.5 s) and flat-out-reader plans (0.78 s) while F4-E1 is fixed. Blocked-on: Optimizer F4-E1, Engineer import margin.
- F4-E1 fix 1b8cc84 merged at 894fb22 (in-process slots=1000: candidate 0.142 s, reference 0.123 s; decisions identical; paired 53.71, 24/24). Waiting on the Engineer's in-network re-time and import margin, then CANDIDATE 1.
- WI-23 05fe380 merged (import 0.41 s, 40-slot plan with 50 looping readers 0.31-0.38 s). CANDIDATE 1 = next commit. In-network slots-1000 re-time on the combined head requested from the Engineer in parallel.
- C1 3c7f2b7 FAIL: jury error (stage-4 record check applied to stage-1/2 services in the import tests); 0 findings. Objective 49.32, 6/6 wins. Seal v4 merged; CANDIDATE 2 = same product.
