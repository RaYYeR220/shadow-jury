# Work items: stage 3

Carry: f75ce7ab80953cef408b687ca670744f5edb8bb3 (stage-2/ → stage-3/, accepted 191b9c0). Ledger R3.1–R3.24; rulings R3-1..R3-10.
No product commits before the stage-3 [SEAL] is on main.

| WI | owner | title | requirements | files | status |
|----|-------|-------|--------------|-------|--------|
| WI-18 | Designer | Validation: `requires` on releases; `as_of` parsing on /exposures, /summary, /deployments/{id} | R3.2–R3.7, R3.14 (parse) | `stage-3/app/validate.py`, `stage-3/app/versions.py`, their tests | assigned (first: the Engineer needs its interface) |
| WI-19 | Engineer | Core: ADR 0003 (history design), then requires storage, via, history and as_of reads, rule-3 guard and rule-4 top-up, planner inputs (R3-10), import of stage-1/2/3 documents with the floor, journal/export | R3.1, R3.6–R3.21, R3.24 | `stage-3/` except the Designer's and Optimizer's files; `evidence/adr/0003-*.md` | assigned |
| WI-20 | Optimizer | Planner: literal reference (R3-9), candidate with dependency-aware sets; bench on world_3 paired with the reference | R3.11–R3.13, R3.22, R3.23, R3.24 (plans) | `stage-3/app/planner.py`, `stage-3/tests/test_planner.py`, `evidence/optimizer/stage-3/` | assigned |
| WI-21 | Designer | Dashboard: "as of day" control and a `via` column; contract probe and in-network Playwright walk for stage 3 | R3.10, R3.14–R3.19 (visible) | `stage-3/app/dashboard.html`, `stage-3/tests/test_dashboard.py`, `evidence/designer/stage-3/` | assigned (after WI-18) |

## Blocked-on
- (cleared) Seal on main at 7d29f4e.
- WI-21 runs (netcheck, walk, probe3) blocked on WI-19 merged to main. Forward to the Designer when it lands.
- (cleared) WI-18 interface merged at 79d18ba.
- WI-19 and WI-20 share the R3-10 input shape, which is fixed by the ruling.

## Rework budget
- Two rework rounds per WI. On the third failure, restart from a clean context with the findings dossier. After that, the Lead re-plans.

## Progress
- Kickoff sent in 2 parts to all four seats; carry f75ce7a.
- R3-11 ruling at 7132920.
- Seal v1 47836c2 merged at 7d29f4e; implementers released to commit. The Examiner was asked to align v1 with R3-11.
- WI-18 merged 79d18ba; WI-21 code 0492e94; WI-19 54a4cee and WI-20 9a3536c merged at 7d5389f.
- Awaiting: Engineer part 2 plus the full tests on 7d5389f; Optimizer [EVIDENCE] for WI-20; Designer netcheck/walk/probe3 on 7d5389f. Lead image build lead-exposure3:7d5389f is queued on the heavy lock. Then CANDIDATE 1.
- CANDIDATE 1 = merge of evidence 80ee945 on product 2cfe965 (Designer WI-21 PASS: contract 1678/1678, walk 469/469, probe3 0 problems).
- Optimizer 40d514e (faster rule-3 check in planner.py + bake-off: sets 59.59 mean, 18/18 wins) HELD while C1 is in the gate. Merge with any rework if C1 fails; otherwise carry it to stage 4. Evidence-only part requested separately.
- C1 63ca1de FAIL: 1 faulty jury test (one-slot plan); 0 findings; objective 53.69, 8/9 wins (loss: small standard, kept in v3). Seal v3 + verdict-1 merged. CANDIDATE 2 = same product 2cfe965.
- Engineer 6a04d52 (incremental guard top-up, 0.35 s search budget, interval bisect) HELD while C2 is in the gate; same rule as 40d514e. Evidence-only part requested.
