# Rulings: stage 2

Decided by: Lead. Rulings bind every seat for the rest of the run. Stage-1 rulings R-1..R-13 continue (paths now `stage-2/`).

## R2-1 — The `ecosystem` field
- Requirements: R2.3, R2.7
- Decision: when present it must be one of the strings `plain`, `wren`, `heron`, `crane`; `null`, any other string or any other type → 422. Absent → `plain`. Responses always carry `ecosystem`, including `plain`. On `GET /exposures` the `ecosystem` query parameter accepts exactly the four names (empty value or repeat → 422).
- Rejected: `null` meaning `plain` — the text says "may carry" the field; null is a wrong type (§4).

## R2-2 — "The same version"
- Requirements: R2.9, R2.10, R2.22, R2.23
- Decision: every comparison uses the ecosystem order, and equality means "neither older". So: releasing a version equivalent to a released one → `409 already_released`; a scan of an equivalent text of a released version is accepted and kept as the scan wrote it; a yank names any equivalent text and the answer echoes the release as released; `unknown_release` only when no equivalent release exists. A yank applies to that release (all equivalent texts). Plan targets are always written as released.
- `versions.key(ecosystem, text)` is the single source of order and equality (equal keys ⇔ same version).

## R2-3 — crane parsing
- Requirements: R2.17, R2.18
- Decision: `-` is not an upstream or revision character, so a crane version has at most one `-`, which separates the revision. Epoch: a number (no leading zero, ≤ 9 digits) followed by `:`; at most one `:`. Upstream must start with a digit. Digit runs ≤ 9 digits, leading zeros allowed (`01` == `1`). Whole text ≤ 64 characters. Missing revision = `0`, so `1.2` == `1.2-0`.

## R2-4 — Slot grouping key
- Requirements: R2.19, R2.20
- Decision: non-plain upgrades share a slot when they have the same (ecosystem, package) and the same version (equal `versions.key`); since a plan writes the release text as released, the text is also equal. Every `plain` upgrade costs one slot.

## R2-5 — Rule 4 with shared slots
- Requirements: R2.21
- Decision: a plan is complete only when no further rule-3-allowed upgrade that closes an open exposure fits, where an upgrade that joins an existing shared (non-plain) slot costs 0 slots. So a plan using all `slots` slots must still include every allowed closing upgrade that joins a slot already in the plan. The guard tops up both ways.

## R2-6 — POST /freezes checks
- Requirements: R2.24, R2.25
- Decision: `deployment_id` is in the body, so the order is: token → permission (feed/scanner → 403) → body (shape, `deployment_id` pattern, `from` ≥ `day`, `until` ≥ `from`, all integers ≥ 0, no extra fields → 422) → key → stale_time → state (unknown deployment, or another team's to a team → 404). A deployment_id that breaks the id pattern is 422 (body), unlike a path id (R-4). Freezes are journaled, exported and imported. A freeze whose days are all in the past is still accepted (`from` ≥ `day` makes that impossible anyway).

## R2-7 — Importing a stage-1 export
- Requirements: R2.26, R1.53
- Decision: `POST /_test/import` accepts (a) a stage-2 export and (b) the document exported by our accepted stage-1 build (223cbf3 format: `format`/`version` markers + its HMAC with the stage-1 key). Anything else → 422, changing nothing. After a stage-1 import every package is `plain`; completed §12 responses from before the export replay byte-for-byte as stage-1 wrote them (no `ecosystem` field added); new responses use the stage-2 shapes. A stage-2 export always carries the stage-2 format marker.

## R2-8 — Dashboard behaviour
- Requirements: R2.27–R2.31
- Decision: the page is one self-contained file `stage-2/app/dashboard.html` (Designer; inline CSS/JS, no external URL anywhere). The core serves it at `GET /dashboard`, no token, 200 `text/html; charset=utf-8`, read once at start-up, with header `content-security-policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`. `dashboard-open` calls `GET /summary` and `GET /exposures?limit=50[&ecosystem=…]` with `Authorization: Bearer <token>`; on 401 or 403 (any non-ops token) it shows `dashboard-error` with a message and removes every `summary-*` and `exposure-*` element from the DOM. Network errors and 5xx use a separate alert; `dashboard-error` stays hidden for them. Rows are the first 50 exposures in API order; `-package` is `"<ecosystem> <package>"`; `-state` is `exploited` if exploited, else `overdue` if overdue, else `open` (as reported by the API). Changing `exposures-ecosystem` reloads the rows with the same token; `dashboard-refresh` re-reads summary and rows with the same token and filter. Before a successful open, no `summary-*`/`exposure-*` element is visible.

## R2-9 — Stage-2 planner interface (Optimizer's proposal, adopted)
- Decision: `make_plan(day, slots, *, policy, deployments, releases, advisories, open_exposures, frozen)`; inputs live and read-only; package key `(ecosystem, package)`; `deployments[d]["packages"]` = `{(eco, pkg): text}`; `releases` = `{(eco, pkg): [texts ascending in ecosystem order]}` with yanked releases removed; advisory and open-exposure records carry `ecosystem`; `frozen` = set of deployment ids frozen on `day`; returns `[{"deployment_id","ecosystem","package","version"}]` with the release text as released. Order via `versions.key(ecosystem, text)` (Designer). The core guard counts slots per R2-4/R2-5 and drops anything that breaks rule 3 (incl. frozen, yanked).
