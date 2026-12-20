# Rulings: stage 4

Decided by: the Lead. These bind every seat. R-1..R-13, R2-1..R2-9 and R3-1..R3-11 continue, with paths now under `stage-4/`.
The executable reading of the spec is `C:/ws/instruments/world_4.py`. Where a ruling is silent, it follows that instrument.

## R4-1: Amendments
- **Body.** The body is `{day, ranges?, severity?}` with at least one of `ranges` or `severity`. Any other key is 422, including `likelihood`, `package` and `ecosystem`.
  - `ranges`: 1–10 ranges, validated as in §7 in the advisory's ecosystem (R-3).
  - `severity`: an integer from 0 to 100.
  - `null` for either field is 422.
- **Errors, in order:**
  - an unknown or ill-formed advisory id → 404 (R-4);
  - body → 422;
  - Idempotency-Key, as in §12;
  - stale_time;
  - 409 withdrawn.
- **Effect.** The advisory takes the new values from the amendment's moment, and `amended_day` becomes the amendment's day. An amendment that repeats the current values is still accepted and still sets `amended_day`.
- **Response.** 200 `{advisory}` with the current values.

## R4-2: Withdrawals
- **Body.** The body is `{day}` only, and the errors come in the same order as R4-1.
- **Effect.** Every exposure to the advisory closes at that moment. The record keeps its last ranges and severity, and `withdrawn_day` is set.
- **Reading the record.** GET /advisories/{id} still returns the withdrawn advisory, and export carries it.

## R4-3: Flags and `since`
- **Validation.** When `since` is present it must be an integer from 0 to the flag's `day`. `null`, a string, a negative number or anything above `day` is 422.
- **State checks**, after stale, in this order:
  1. 409 withdrawn;
  2. 409 already_exploited (§7);
  3. 409 before_publication when `since` < published_day.
- **Effect.** `exploited_day` becomes `since`, or the flag's `day` when `since` is absent. Every read, as_of included, uses the current `exploited_day`.
- **With `known`.** A read with `known` uses the `exploited_day` as it was known then (R4-6).

## R4-4: Exposures by moment
- **Moments.** A moment is (day, acceptance sequence).
  - At each moment, a deployment runs the set reported by its scan with the highest (day, seq) up to that moment.
  - An advisory has the ranges and severity of its revision with the highest (day, seq) up to that moment. It covers nothing before it is published or from its withdrawal on.
- **Periods.** An exposure period starts at the first moment rule 2 holds and ends at the first moment it stops. A later hold opens a new period with a new `opened_day` (§9).
  - Several moments on one day collapse to the state at the end of that day.
  - So a period that opens and closes within one day never shows on any read. This matches `world_4.World.moment`.
- **fix_by.** `fix_by` = opened_day + the §9 days for the advisory's severity at the end of the read day (`as_of`, or the highest accepted day).
- **Weights.** §11 weights use that day's severity and criticality.
- **Late scans.** A late scan rebuilds the deployment's periods from its first scan, using the advisories as they were at each moment.

## R4-5: Late scans
- **The window.** POST /deployments/{id}/scans accepts `day` ≥ highest accepted day − 14; lower is 409 stale_time. After a stage-1/2/3 import, a scan below the document's highest day is also 409 stale_time (R4-10).
- **Every other state-changing request** still needs `day` ≥ the highest accepted day.
- **The highest accepted day** never decreases: a late scan does not raise it.
- **Current packages and the plan's running set** come from the scan with the highest (day, seq). `last_scan_day` is the highest scan day.
- **Releases.** A late scan's versions must be released at the time of the request; the release day does not matter (§8 unchanged).
- **Retries.** A retry of a late scan replays before the stale check (§12).

## R4-6: `known`
- **Where it is accepted.** On GET /exposures and GET /summary only. GET /deployments/{id} ignores it (R3-11: other parameters are ignored there).
- **Parsing.** Given once and matching `[0-9]{1,9}`, the same rule as `as_of`.
- **When it is 422:**
  - `known` is present without `as_of`;
  - `known` < `as_of`;
  - `known` > the highest accepted day;
  - after an import, `known` < the floor.
- **Check order.** These checks come after all `as_of` checks.
- **What a read with known shows.** The state of a service whose accepted requests are exactly the prefix of the acceptance log that comes before the first accepted request with `day` > known. Day `as_of` is read from that state.
  - That covers late scans, amendments, flags, acceptances and criticality changes.
  - Refused requests never count.
  - Retries add nothing.
- **known equal to the highest accepted day.** The read equals the same read without `known`.

## R4-7: Acceptances
- **Body.** The body is `{deployment_id, advisory_id, until, day}`. Any other key, or any key missing, is 422.
  - The ids must match the id pattern; an ill-formed id is 422.
  - `day` follows the rules for `day`.
  - `until` is an integer of at most 9 digits with `until` ≥ `day`; anything else is 422.
  - `Idempotency-Key` is required, as in §12.
- **Who may call.** Ops for any deployment; a team for its own deployments only. Feed and scanner get 403.
- **Errors, in order:**
  - token;
  - permission (403);
  - body (422);
  - repeated key;
  - stale_time;
  - 404 for an unknown deployment, or another team's deployment when the caller is a team;
  - 409 not_exposed when the deployment has no exposure to the advisory open at the highest accepted day, including an unknown advisory.
- **Response.** 201 `{"acceptance": {deployment_id, advisory_id, from: day, until}}`.
- **Accepted days.** Acceptances belong to the (deployment, advisory) pair and are never rewritten by late scans. An exposure is accepted on day d when some acceptance has from ≤ d ≤ until.
  - `accepted_until` is the highest such `until`, or `null`.
  - On an accepted day the exposure is not overdue and its weight is 0.
  - It still counts in `open_exposures`, and in `exploited_open` when its advisory is exploited.
- **Export.** Acceptances are part of state: journal, snapshot, export and import.

## R4-8: Plans, rule 4 and the reference
- **Rule 4.** It ignores exposures accepted on the plan's day. A plan may still close them.
- **The reference.** The stage-3 reference (R3-9, R3-11), with accepted exposures removed from the ranked list only. The set step chooses only among listed exposures.
- **The core guard.** The guard's rule-4 top-up also ignores accepted exposures.
- **Planner input** (extends R3-10). `make_plan` gains `accepted`, a set of (deployment_id, advisory_id) pairs accepted on the plan's day.
  - It is read-only.
  - Advisory records carry the current severity and ranges.
  - Open-exposure rows carry `fix_by` as of the plan's day.

## R4-9: Failed upgrades
- **The service never infers what a deployment runs from a plan.** Only scans change what a deployment runs (rule 1).
- **No new endpoint.** There is nothing to build for failed upgrades.
- **Benches and probes.** They must use world_4, which fails 10% of planned upgrades and makes whole teams unavailable on some days.

## R4-10: Imports
- **Accepted documents.** Exports from stage 1, 2, 3 and 4 are accepted.
- **Documents from stages 1 to 3** come in with:
  - every advisory having `amended_day` = `withdrawn_day` = null;
  - no acceptances;
  - every response replayed byte for byte as stored (stage-1 responses in stage-1 field order, R2-7).
- **Floors after importing an earlier-stage document**, with D = the highest day the document records:
  - a scan with day < D is 409 stale_time;
  - `known` < D is 422.
- **The as_of floor.** It stays as in R3-8 for stage-1/2 documents. A stage-3 document carries its history, so it has no as_of floor.
- **A stage-4 export** carries the full acceptance log, so `known` and late scans keep working after its import.

## R4-11: Limits and carried work
- **Limits.** All R1/R2/R3 limits apply at full volume in-network:
  - 1 s per response;
  - restarts;
  - 2 vCPU / 3 GiB.
- **Reads with `known` and late-scan rebuilds** must stay within these limits.
- **The held stage-3 improvements** may be re-applied to `stage-4/` after the seal, by their owners:
  - Engineer 6a04d52: worklist top-up, 0.35 s search budget, interval bisection;
  - Optimizer 40d514e: faster rule-3 check.

## R4-12: Planner inputs, the Optimizer's proposal adopted (supersedes the `accepted` kwarg in R4-8)
- **Accepted exposures.** Each `open_exposures` row carries `accepted_until`: the highest `until` among the acceptances covering the plan's day, or None. A row is accepted on the plan's day when `accepted_until` is not None. There is no separate `accepted` kwarg.
- **Revisions.**
  - Row `fix_by` uses the severity on the plan's day.
  - `advisories[a]` carries the current `ranges`, `severity`, `exploited_day` (with `since` applied) and `withdrawn_day`.
  - Withdrawn advisories cover nothing and have no open rows.
- **`planned` (optional, only if cheap for the core).**
  - Shape: `{deployment_id: {(eco, pkg): (day, version_text)}}`, the latest upgrade per deployment and package placed by the stored plans of the last 14 days.
  - It is read-only. The reference ignores it, and the candidate may use it only to avoid re-spending slots.
  - It never changes what a deployment runs (rule 1).
- **Everything else** is as in stage 3: deployments as last told (late scans included), releases, requires, frozen.

## R4-13: The response to a late scan, and points already ruled (answers the Examiner's seal-v1 questions)
- **(c) A late scan's 200 `{"deployment"}`.** It shows the deployment **now**, the same record GET /deployments/{id} returns right after it: the current packages (from the scan with the highest (day, seq)), the current criticality and windows, and `last_scan_day` = the highest scan day. Reason: §8 answers a scan with the deployment record, and "now" is the record a client can read back. Rejected: the deployment as of the scan's day.
- **(a)** `since: null` is 422 (R4-3).
- **(b)** POST /acceptances goes token → 403 → 422 → repeated key → stale_time → 404 → 409 not_exposed (R4-7).
- **(d)** A withdrawn advisory that is also already flagged is 409 withdrawn (R4-3: withdrawn → already_exploited → before_publication).
- **(e)** `known` on GET /deployments/{id} is ignored (R4-6, R3-11).
