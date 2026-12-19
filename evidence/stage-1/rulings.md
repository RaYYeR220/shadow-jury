# Rulings: stage 1

Decided by: Lead. Rulings bind every seat for the rest of the run.

## R-1 — Language and file ownership
- Requirements: R1.9
- Ambiguity: "Language, framework and storage are unrestricted." Parallel work needs fixed module boundaries before the ADR lands.
- Options: (1) let the ADR choose everything, seats wait; (2) fix language + module ownership now, ADR decides internals.
- Decision: Python 3.12 in `stage-1/`, package `stage-1/app/`. Designer owns `app/versions.py`, `app/validate.py` and their tests; Optimizer owns `app/planner.py` and its tests; Engineer owns everything else in `stage-1/`. Unit tests live in `stage-1/tests/` with one file per owner (`test_versions.py`/`test_validate.py`, `test_planner.py`, `test_service*.py`).
- Rejected: (1) idles two seats while the ADR is written.

## R-2 — Control arm
- Requirements: R1.49
- Decision: env `PLANNER=reference` runs the §14 starting policy exactly as written; unset or `PLANNER=candidate` runs the Optimizer's policy. Both satisfy rules 3 and 4.

## R-3 — Range objects
- Requirements: R1.25, R1.29
- Ambiguity: may a range omit `introduced`/`fixed`; may both be null?
- Decision: both keys are required (value version or null); any other key is 422. Both null is allowed (every version inside). When both are versions, `introduced` must be strictly older than `fixed`, else 422.
- Rationale: literal shape `{"introduced": <version or null>, "fixed": <version or null>}` names both fields; "missing field" is 422. Rejected: treating a missing key as null (accepts bodies the text does not describe).

## R-4 — Path ids that break the id pattern
- Requirements: R1.26, R1.29
- Decision: a path id that does not match the id pattern (or contains `/`) is `404 not_found` (it cannot be a known id). Query `deployment_id` that breaks the pattern is also `404 not_found`.
- Rejected: 422 — the text says "An unknown id in a path is 404".

## R-5 — Token uniqueness at reset
- Requirements: R1.31, R1.35
- Decision: all tokens in a reset (teams, feed, scanner, ops) must be pairwise distinct, else 422. Team ids distinct, deployment ids distinct, all ids match the id pattern, unknown fields 422. Reset clears idempotency records and the "ever held" token history (history then starts with the reset's tokens).

## R-6 — POST /tokens body
- Requirements: R1.35
- Ambiguity: "names exactly one of `role`, `feed` or `scanner`, and `team_id`".
- Decision: the body is `{"role": "feed"|"scanner", "token", "day"}` or `{"team_id", "token", "day"}` — exactly one of `role` and `team_id`. Any other role value (including "ops"), both, or neither → 422. Response 200 `{"token": {"role": "feed", "day": d}}` or `{"token": {"team_id": "t1", "day": d}}` — never the token. `token` is a non-empty string. Checks: body 422 → key → stale_time → unknown team 404 → token_taken 409. "Held or has held" includes every token any caller ever had since the last reset/import, including the reset's tokens and the current ones (re-giving a caller its own current token is 409).
- Rationale: matches the simulator's calls (`{"role": "feed"}` / `{"team_id": ...}`).

## R-7 — /exposures query errors
- Requirements: R1.44
- Decision: query validation order: unknown query parameter → 422; `limit` not an integer 1..500 → 422; `after` not `<id>/<id>` → 422; then `deployment_id` unknown / other team's / bad pattern → 404. Rationale: §4 orders "the ids in the path" before "the body", but query params are not path ids; we treat `deployment_id` as a state lookup after syntax checks. `after` need not name an existing exposure.

## R-8 — Idempotency mechanics
- Requirements: R1.50, R1.51, R1.52
- Decision: key record = (caller identity, key) → (method+path, canonical body JSON, status, response body). Caller identity is `feed`, `scanner`, `ops` or `team:<id>`. "Same body" compares the parsed JSON value (key order/whitespace insensitive); an unparseable body compares as raw bytes. Refusals at the body step (422) are NOT recorded since the key check comes after the body check; every response from the key step on (409 stale_time, 404 unknown team, 409 domain codes, 200/201) is recorded and replayed. Replay happens even if the day is now stale. Record and state change commit atomically and durably before the response.

## R-9 — Export/import authenticity
- Requirements: R1.53
- Decision: the export document carries a format marker and an HMAC-SHA256 over its canonical content with a fixed key constant in the source, so any container of this service (fresh volume included) accepts a document another instance exported, and any modified or foreign document → 422 and changes nothing. Rejected: a per-volume key — an outside check may export from one container and import into a fresh one, which must work. Import replaces all state, including idempotency records, token history and highest day.

## R-10 — Rescan to another version still inside the range
- Requirements: R1.3, R1.6, R1.42, R1.43
- Decision: if a scan moves a deployment to another version of the package that is still inside one of the advisory's ranges, rule 2 never stopped holding: the exposure stays open with the same `opened_day` and `fix_by`; its `version` shows the new running version. (Raised by the Engineer; consistent with world_1.)

## R-11 — Unknown routes and methods
- Decision: an unknown route is `404 not_found`; a known route with a wrong method is `405 method_not_allowed`; both in the §4 error shape.

## R-12 — Engineer ADR reconciliation (keeps R-1, R-2, R-7)
- The Engineer's ADR proposed `app/policy/` with the Engineer writing the reference policy and env `EXPOSURE_POLICY`. Rejected: it moves the control arm out of the Optimizer's ownership and renames the switch already handed to every seat. Kept: R-1 (Optimizer owns `app/planner.py`, both policies), R-2 (env `PLANNER=reference|candidate`). Accepted from the ADR: single-process in-memory state, synchronous apply+journal with group-commit fsync before every response, snapshot+journal replay on start, digest-protected export, and a core-side guard that drops any upgrade breaking rule 3 and tops up to rule 4.
- `/exposures`: R-7 stands — `deployment_id` is a query parameter, not a path id, so syntax checks of the query (422) come before the deployment lookup (404).
- The ADR file belongs in `evidence/adr/0001-stage-1-architecture.md`.

## R-13 — Gate integrity and merge commits (binds every stage)
- Requirements: gate integrity (`accept_check.py --trusted-author`)
- Ambiguity: `git log --full-history -- <gate|seal>` lists ordinary merges that only carry the Examiner's files along (0d76048, d28c602, e15c3d4 by the Lead; 6299ed5 by the Engineer). They are in `main` permanently, so examiner-only trust fails every candidate for a reason that is not about who changed the jury.
- Options: (a) trust the merge authors too, with compensating checks; (b) examiner-only trust and record a blocker for every stage.
- Decision: (a). The Examiner runs the gate with `--trusted-author` for examiner, lead, engineer, designer and optimizer `@shadowjury.local`, and on every candidate also verifies and records in the verdict: (1) every commit not authored by the Examiner that `git log --full-history` lists for `evidence/stage-<n>/gate.json` or `seal.json` is a merge commit whose blob of that file equals the blob in one of its parents (it introduced no content); (2) both files at the candidate SHA are byte-identical to the Examiner's latest seal commit. Any failure of (1) or (2) is an integrity FAIL.
- Rationale: the purpose of the check — no seat but the Examiner changes the jury's files — is enforced exactly by (1)+(2); (b) blocks all four stages on a property of merge history that cannot be rewritten (history rewrites are forbidden).
