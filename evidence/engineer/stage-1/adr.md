# ADR-1 — Exposure service core, stage 1

Status: proposed (Engineer). Requirement refs are to `C:/ws/kickoff/challenges/exposure/spec/stage-1.md`.

## Decision summary

| Concern | Decision |
|---|---|
| Runtime | Python 3.12 (`python:3.12-slim`), one process, one worker |
| HTTP | `uvicorn` (with `httptools`, `uvloop`) serving a hand-written ASGI app (no framework: full control of every status/error body, §4) |
| State | Entire model in memory (largest volume §2 is tiny: ≤300 deployments × 30 packages, ≤600 advisories, ≤54k open exposures worst case) |
| Persistence | Append-only journal of *mutations* + versioned snapshot, in `/var/lib/exposure` inside the container FS (kept across restart, §2) |
| Durability | Every response waits until the journal is fsynced past the last mutation it could have observed (group commit) |
| Concurrency | All validation/check/apply runs synchronously on the single asyncio event loop: no `await` between validate → check → apply → journal-append, so requests never interleave. Only the fsync wait is async |
| Startup | Load snapshot, replay journal (drop torn tail), write a fresh snapshot, truncate journal, then serve. `/health` answers only after recovery |
| Decision logic | `app/policy/` behind one function `plan(PlanInput) -> list[Upgrade]`; the core enforces rules 3 and 4 around it. Policy chosen at start-up by `EXPOSURE_POLICY` (`reference` = §14 control arm, `optimized` = Optimizer's) |
| Upgrades across versions | Snapshot, journal records and export document carry `format` + `version`; each later stage keeps readers for every earlier version |

## Why this stack

- Limits (§2): 1 s per request, 50 in flight, 2 vCPU. With state in memory every request is a few dict
  operations; the heavy reads (`/summary` over ≤54k exposures) are cached per mutation sequence number, so 50
  concurrent reads cost one computation. Target: p99 ≤ 500 ms at the largest volume with 50 in flight —
  measured with `factory/tools/burst.py` before handoff.
- The single event loop gives serialisation for free and is easy to reason about; there is no lock to forget.
- Python matches the instruments (`world_1.py`, `held.py`) and the Optimizer's bench, so the policy module runs
  unchanged in the bench and in the service.
- Dependencies are pip-installed at `docker build` (network available), nothing is fetched at run time.

## Request pipeline (§4 order)

1. token → caller (`feed`, `scanner`, `ops`, `team:<id>`); missing/unknown → 401
2. caller may make the call → else 403
3. ids in the path (and the `deployment_id` query filter of `GET /exposures`) → 404; a team asking for another
   team's deployment → 404
4. body: JSON object, exact field set, types (bool is not int, no floats, no NaN), ranges, versions, names; and
   the `Idempotency-Key` header (1–200 chars) → 422
5. repeated key (§12): same caller + key → same method/path/canonical body → replay stored (status, body);
   otherwise 409 `idempotency_key_reuse`
6. `day` < highest accepted → 409 `stale_time`
7. state checks (409 `already_released`, `unknown_release`, `already_exists`, `already_exploited`,
   `already_planned`, `token_taken`, 404 unknown team in `POST /tokens`)
8. apply mutation(s), append to journal, record (caller,key) → response if steps 1–5 passed; raise highest day on
   200/201; await durability; respond.

A request that fails at steps 1–4 never records its key (it never reached the key check). Refusals at 6–7 are
recorded and replayed (§12 "includes a first response that was a refusal").

## Model

- `deployments[id]`: team, criticality, windows (as given), `packages: {name: version}`, `last_scan_day`.
- `releases[package]`: sorted list of version tuples (+ day).
- `advisories[id]`: package, ranges (parsed), severity, likelihood, published_day, exploited_day; index
  `advisories_by_package`.
- `running_by_package[package] -> set(deployment)` for publication fan-out.
- `open[(deployment, advisory)] -> {package, version, opened_day, fix_by}`; per-deployment sorted index for
  `GET /exposures` paging. A scan re-evaluates only that deployment; a still-holding exposure keeps
  `opened_day`/`fix_by` and takes the new running version (§9); a non-holding one is deleted; a new one opens on
  the scan day. A publication opens exposures on the publication day.
- `plans[day]`, `tokens` (current token → caller), `ever_tokens` (every token ever held, for `token_taken`),
  `idem[(caller,key)]`, `highest_day`.

## Persistence and crash safety

- Journal line = `crc32 \t json` of `{"v":1,"t":<kind>, ...}`; kinds: `reset`, `release`, `advisory`,
  `exploited`, `scan`, `change`, `token`, `plan` (stores the computed upgrades, never recomputed on replay, so a
  later policy cannot rewrite history), `idem`, `day`.
- Writer: appended records are batched by a flusher that does `write + fsync` in a thread; each response awaits
  the flush covering the highest sequence number it observed (reads included, so no response ever reflects
  undurable state). A crash loses only un-acknowledged work.
- Recovery: snapshot (atomic: tmp + fsync + rename + dir fsync) + journal replay; a record whose CRC fails at the
  tail is discarded.
- `POST /_test/reset` and `POST /_test/import` write a fresh snapshot and truncate the journal before `204`.

## Export / import (§13)

`GET /_test/export` → `{"format":"exposure-state","version":1,"state":{...},"digest":"sha256:<hex of canonical
state>"}`. Import validates format, version, digest and full structure; anything else is 422 and changes nothing.
The digest is unkeyed so any instance of the service can import any instance's export.

## Policy interface (owned by the Optimizer)

```python
# app/policy/base.py  (core-owned types, read-only views)
class PlanInput:
    day: int; slots: int
    deployments: Mapping[str, DeploymentView]   # team_id, criticality, windows, packages{name: "x.y.z"}, in_window: bool
    advisories:  Mapping[str, AdvisoryView]     # package, ranges[(intro|None, fixed|None) as tuples], severity,
                                                # likelihood, published_day, exploited_day
    releases:    Mapping[str, Sequence[Release]]  # per package, ascending: (vtuple, "x.y.z", day)
    exposures:   Sequence[ExposureView]         # open: deployment_id, advisory_id, package, version, opened_day,
                                                # fix_by, weight (on `day`)
def plan(inp: PlanInput) -> list[tuple[str, str, str]]   # (deployment_id, package, version)
```

The core's `planning.py` drops any upgrade that breaks rule 3, then, while fewer than `slots` upgrades and some
allowed upgrade would close an open exposure, appends the §14 choice (rule 4). Policy time budget: ≤ 150 ms at the
largest volume. `reference.py` (§14, control arm) is written by the Engineer; `optimized.py` by the Optimizer.

## Layout

`stage-1/Dockerfile`, `RUN.md`, `requirements.txt`, `app/{main,http,validate,model,journal,planning}.py`,
`app/policy/{base,reference,optimized}.py`, `tests/` (pytest, excluded from the image).
