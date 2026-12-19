# Work items: stage 1

Base revision: main (see git log). Rulings R-1..R-3 in `evidence/stage-1/rulings.md` bind all items.
File ownership this round is disjoint: Engineer `stage-1/app/**` + `evidence/adr/**`; Optimizer `stage-1/Dockerfile`, `stage-1/.dockerignore`, `evidence/optimizer/stage-1/load_check.py` (R-4); Designer `stage-1/RUN.md`, `evidence/design/stage-1/contract_check.py` (R-4).

| WI | owner | title | requirements | status |
|----|-------|-------|--------------|--------|
| WI-1 | Engineer | ADR 0001: stack and service shape (`evidence/adr/0001-stack.md`) | R1.3, R1.5, R1.6, R1.8, R1.19 | done acbb40b (merged c894d9e) |
| WI-2 | Engineer | Counter service `stage-1/app/__init__.py`, `stage-1/app/server.py` (`python -m app.server`) | R1.4, R1.5, R1.9–R1.23 | done db472b1 (merged 5cb3ee3) |
| WI-3 | Optimizer | `stage-1/Dockerfile` + `.dockerignore` (excludes `verify/`), `evidence/optimizer/stage-1/load_check.py` (R-4) (concurrency, latency, limits, offline start) | R1.1, R1.5, R1.6, R1.7, R1.8, R1.16, R1.19 | done; load check 11/11 PASS (cb5dc35) |
| WI-4 | Designer | `stage-1/RUN.md` (one command builds+starts), `evidence/design/stage-1/contract_check.py` (R-4) (endpoint contract) | R1.1, R1.2, R1.10–R1.22 | done 866304b; contract 31/31 PASS on ed3fc21 container |

Acceptance criteria per requirement: see the ledger column of the same name (quoted in full in each handoff).

## Blocked-on
- Seal: on main 600aa0e (cleared).
- WI-4 container run: unblocked, forwarded at bf687ef.
- Candidate 1: bf687ef superseded by seal v2.
- Candidate 2: b3eeb08 FAIL (gate faults only: external --out pre-created; author-only integrity vs merges). Product findings: none. No rework round charged.
- Candidate 3: after merging gate v2 (60940b7).

## Rework / retry budget
(none yet)
