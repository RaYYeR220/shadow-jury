# ADR-2 — Exposure service core, stage 2

Status: accepted with rulings R2-1..R2-9 (`evidence/stage-2/rulings.md`). It extends ADR-1 (`evidence/adr/0001-stage-1-architecture.md`); everything there stands unless
changed below. Requirement refs are to `C:/ws/kickoff/challenges/exposure/spec/stage-2.md` (and `stage-1.md`
for §n).

## Decision summary

| Concern | Decision |
|---|---|
| Runtime, HTTP, concurrency, durability | Unchanged: Python 3.12, uvicorn + hand-written ASGI, one event loop, group-commit fsync before every response, plans computed off the loop behind a write gate |
| Package identity | The pair `(ecosystem, name)` everywhere inside the core; a request without `ecosystem` means `plain`. JSON documents write it as two fields (records) or a two-element list (state dumps) |
| Version order | `versions.key(ecosystem, text)`: an ecosystem-specific comparable key, cached. Equal keys = "the same version". Every comparison (ranges, newer-than, released, yanked, slot sharing) uses keys; records keep the text as written |
| Releases | Per package: versions sorted by key, plus `key -> (text, day, yanked_day)`. `already_released`, `unknown_release`, `already_yanked` and the yank answer all look up by key |
| Yanks | New mutation `yank`; a yanked release stays released (scans may report it) but rule 3 no longer allows an upgrade to it |
| Freezes | New mutation `freeze`; per deployment a list of `(from, until)`; `frozen(d, day)`; rule 3 allows no upgrade of a frozen deployment |
| Slots | `slot(upgrade)`: `plain` → the upgrade itself; other ecosystems → `(ecosystem, package, version key)`. The guard counts distinct slots, not upgrades |
| State format | Snapshot/journal/export `version` 2. Readers for version 1 (stage-1 snapshots, journals and exports) convert every package to `plain` and keep stored idempotent responses byte-for-byte |
| Dashboard | `GET /dashboard`, no token: `app/dashboard.html` (Designer's, one self-contained file) read once at start-up and served as `text/html; charset=utf-8` with the R2-8 content-security-policy; the page calls `/summary` and `/exposures` on the same origin with the token the operator types |

## Planner interface (R2-9)

`make_plan(day, slots, *, policy, deployments, releases, advisories, open_exposures, frozen)`: live, read-only
state; packages keyed `(ecosystem, name)`; `releases` lists texts ascending without yanked ones; `frozen` is
the set of deployments frozen on `day`. Returns `[{"deployment_id", "ecosystem", "package", "version"}]`.

## Versions

One function per ecosystem turns valid text into a key; text that does not parse, or is longer than 64
characters, is 422. Keys of one package are always of one ecosystem, so they are only compared with each other.

- `plain`: `(MAJOR, MINOR, PATCH)`.
- `wren`: `((MAJOR, MINOR, PATCH), 1, ())` without a pre-release, `(…, 0, ids)` with one; a numeric id is
  `(1, n)`, an alphanumeric one `(0, s)`, so numeric is newer and a prefix is older (tuple order). Build metadata
  is dropped.
- `heron`: `(epoch, release with trailing zeros removed, rank, n)` with rank dev 0, a 1, b 2, rc 3, none 4,
  post 5.
- `crane`: `(epoch, part(upstream), part(revision or "0"))`; a part is its alternating (non-digit, digit) runs,
  non-digit characters weighted `~` < end < letters < `.` < `+`, digits as numbers, then an end marker so a part
  that runs out compares as followed by empty runs.

## Plans (rules 3 and 4, slots)

Rule 3 allows an upgrade when the deployment is in a window and not frozen on the day, it has no other upgrade
of that package in the plan, it runs the package, and the target is the same version as a released, not
yanked, version newer than the one it runs. The plan takes at most `slots` distinct slots.

The guard keeps the planner's upgrades in order while they fit, then tops up (rule 4) with the §14 walk: heaviest
exposure first; the target is the oldest closing release whose slot is already used, or that still fits;
exposures no such version closes are passed over and the walk goes to the end of the list. An upgrade names the
release as it was released.

## State transfer and upgrades

- Export: `{"format": "exposure-state", "signature", "state", "version": 2}`, signed as in R-9.
- Import: a version 2 document as before (signature, load, round trip). A version 1 document (a stage-1 export):
  verify its signature with the same key, load it with the stage-1 reader, convert, then re-check by dumping
  the converted state as version 2 and loading that again. Idempotent responses are kept as stored, so "a
  response completed before the export is repeated exactly as it was".
- On disk: a snapshot or journal written by stage 1 is read the same way at start-up, so a stage-2 image started
  on a stage-1 volume continues.

## Request order for the new calls (§4)

`POST /yanks` and `POST /freezes`: token, role, body (422, including `from >= day`, `until >= from`, version
text of the ecosystem), repeated key, `stale_time`, then state: `409 unknown_release` / `409 already_yanked`
for a yank; `404 not_found` for an unknown deployment, or another team's deployment to a team, in a freeze. The
freeze's `deployment_id` is in the body, not the path, so its 404 is a state check after `stale_time` and is
recorded for retries, as R-7 placed the `deployment_id` query filter after query validation.

## Performance

Unchanged targets (every request < 1 s, plans ≤ 0.3 s, reads during a plan ≤ 0.3 s, export ≤ 0.5 s, import
≤ 3 s). Version keys are cached and warmed at start-up, reset and import. `GET /exposures?ecosystem=` skips
deployments with no open exposure in the ecosystem using a per-deployment count, so a page of a rare ecosystem
does not walk the whole fleet.
