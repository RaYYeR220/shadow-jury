# Work items: stage 2

Base revision: main 8d65339 ([CARRY]). Rulings R-1..R-4 (`evidence/stage-1/rulings.md`) and R-5..R-7 (`evidence/stage-2/rulings.md`) bind all items.
File ownership this round is disjoint:
- Engineer: `stage-2/app/*.py` (server, counter), tests in `evidence/engineer/stage-2/`.
- Designer: `stage-2/app/static/**` (index.html with `__COUNTER_VALUE__` token, JS, CSS), `stage-2/RUN.md`, checks in `evidence/design/stage-2/`.
- Optimizer: `stage-2/Dockerfile`, `stage-2/.dockerignore`, checks in `evidence/optimizer/stage-2/`.
Browser: Playwright 1.63 is in `C:/ws/kickoff/.venv` with Chromium installed under `%LOCALAPPDATA%/ms-playwright`.

| WI | owner | title | requirements | status |
|----|-------|-------|--------------|--------|
| WI-5 | Engineer | Serve the page and assets: `GET /` renders `static/index.html` with the live value substituted, `/static/<name>` with content types, no-store, traversal refused, favicon 204; stage-1 API unchanged | R2.1, R2.3, R2.6, R2.8, R2.10, R2.12, R2.13, R2.14 | done fd12bb3 (merged 80f210d); own test BundledPageTest over-strict -> fix in evidence (rework 0, not product) |
| WI-6 | Designer | The page: `static/index.html` (+ `app.js`, `style.css`) with exactly one `counter-value` and one `increment-button`, click semantics per R-7, status element, relative URLs only; RUN.md mentions the page; Playwright UI check | R2.2, R2.4, R2.5, R2.6, R2.7, R2.8, R2.9, R2.10, R2.11 | done f25ce41 (merged cbb9e7a); browser check PASS |
| WI-7 | Optimizer | Image: confirm static assets are in the image and nothing external is fetched; browser e2e under limits: offline (no-egress network), 2 browsers + API client sharing one counter, reload after foreign increments, 20 rapid clicks -> +20, page/asset latency under concurrent API load; stage-1 load check rerun on the stage-2 image | R2.1, R2.2, R2.7, R2.8, R2.10, R2.12, R2.13, R2.14 | assigned (product: after seal) |

## Blocked-on
- Seal on main b22693d (cleared). WI-5, WI-6 merged; forwarded to Optimizer at f781118.
- Candidate 1: f781118 sent to Examiner; awaiting [VERDICT].
- WI-7 evidence: Optimizer.

## Rework / retry budget
(none yet)
