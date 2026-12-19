# Stage 1 jury map

Each row is one sentence of `C:/ws/kickoff/challenges/exposure/spec/stage-1.md`, quoted, with the sealed checks that test it.
Checks are named by file and test-name prefix in the private sealed suite (`<private>/s1/suite/`). Test code is not shared.
Gate parts: `pytest` (in-network suite), `restart` / `kill_under_load` (restart_phases.py), `limits` (limits_check.py), `objective` (sealed quarters, run against the candidate and its control mode), `external` (isolated harness).

| § | Quoted requirement | Sealed checks |
|---|---|---|
| 1.1 | "What a deployment runs is what its latest scan reported. Nothing else changes it." | test_s8_scan_*, test_s10_plan_changes_nothing_a_deployment_runs, objective audit |
| 1.2 | "A deployment is exposed to an advisory exactly while it runs the advisory's package at a version inside one of the advisory's ranges." | test_s3_range_*, test_s9_*, test_s10_exposure_list_matches_model_on_random_fleet, limits (model check at full volume) |
| 1.3 | "A plan upgrades only deployments whose windows include the plan's day, only packages the deployment runs, and only to a released version newer than the one it runs. It makes at most `slots` upgrades and at most one per deployment and package." | test_s10_* (model.check_plan), test_s3_windows_use_day_mod_7, limits (180 plans checked) |
| 1.4 | "A plan makes fewer than `slots` upgrades only when no further upgrade allowed by 3 would close an open exposure." | test_s10_rule4_fill_up_to_slots_when_closable, test_s10_rules_3_and_4_on_random_fleets, limits |
| 1.5 | "An exposure's fix-by day is set when the exposure opens and never changes." | test_s9_change_does_not_move_fix_by, test_s9_exposure_continues_across_vulnerable_versions, test_s13_exposure_opened_day_survives_import |
| 1 | "The following apply to all operations, including concurrent requests and retries" | test_s1_concurrent_*, test_s12_concurrent_*, limits (50 in flight) |
| 2 | "the resulting image is started with `-e PORT=<port>` and a port mapping" | run_gate start (PORT=8080) |
| 2 | "Runtime networking has no outbound access." | service runs on an `--internal` Docker network |
| 2 | Limits table: 2 vCPU, 3 GiB, 60 s to healthy, 50 in flight, data volume, 1 s / 10 s per request | run_gate (`--cpus 2 --memory 3g`), start timing, limits_check (full volume: 20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories, 30 packages per deployment, 180 days; 50 in flight; reset/export/import ≤ 10 s) |
| 2 | "State survives a restart of the container, including one that gives the process no chance to shut down: every response the service has sent stays true after it." | restart (SIGKILL), kill_under_load (every acknowledged write replayed and checked), limits after-kill at full volume |
| 3 | "A request whose `day` is lower than the highest `day` the service has accepted is refused with `409 stale_time`, changing nothing." | test_s3_stale_day_*, test_s3_every_state_change_is_checked_for_stale_time |
| 3 | "The highest accepted `day` rises only with a `200` or `201` response." | test_s3_highest_day_rises_only_with_2xx |
| 3 | "The service takes the day from the request and never from its own clock." | test_s3_day_from_request_not_clock |
| 3 | "A day `d` is in a deployment's windows when `d mod 7` is one of its `windows`." | test_s3_windows_use_day_mod_7 |
| 3 | Version grammar: "three non-negative integers of at most 9 digits each, separated by dots, with no leading zero (`0` itself is allowed) and nothing else" … "Any other text where a version is expected is `422 validation_failed`." | test_s3_invalid_version_*, test_s3_valid_version_accepted, test_s3_non_string_version_is_422 |
| 3 | "Versions compare component by component, as numbers" | test_s3_versions_compare_numerically |
| 3 | Ranges: inside when introduced null or v ≥ introduced, and fixed null or v < fixed; "When both are versions, `introduced` is older than `fixed`." | test_s3_range_*, test_s3_invalid_range_is_422 |
| 3 | Names `^[a-z0-9][a-z0-9-]{0,63}$`, ids `^[A-Za-z0-9_.:-]{1,64}$`; "they compare as strings, character by character" | test_s3_invalid_package_name_*, test_s3_valid_*, test_s3_invalid_advisory_id_*, test_s3_reset_ids_must_match_pattern, test_s3_names_order_character_by_character |
| 4 | "`GET /health` returns `200` once the service is ready." | test_s4_health_returns_200, run_gate wait |
| 4 | Error envelope; "A malformed body, a missing field, a wrong type or a value out of range is `422`"; unknown field (top level or nested) is 422; "An unknown id in a path is `404 not_found`." | conftest.err on every refusal, test_s4_unknown_field_*, test_s4_malformed_body_is_422, test_s4_wrong_type_*, test_s4_unknown_path_id_is_404 |
| 4 | "A request is checked in this order …: the token, what the caller may do, the ids in the path, the body, a repeated key (§12), `stale_time` (§3), then the state the request needs." | test_s4_order_*, test_s12_repeat_recognised_before_stale_time, test_s12_key_reuse_checked_before_stale_time |
| 4 | Reset: replaces all state, `204`; "An invalid body is `422 validation_failed` and changes nothing."; ids/tokens unique non-empty; criticality 1–5; windows non-empty distinct 0–6; team listed; "After a reset the highest accepted `day` is 0 and there are no releases, advisories, scans or plans." | test_s4_reset_* (23 invalid bodies) |
| 5 | Bearer token on every endpoint but /health and /_test; "missing or unknown token is `401 unauthenticated`"; "known but not allowed … `403 forbidden`"; caller table | test_s5_missing_token_is_401, test_s5_unknown_token_is_401, test_s5_non_bearer_*, test_s5_caller_not_allowed_is_403 (4 callers × 11 endpoints) |
| 5 | "Another team's deployment is `404 not_found` to a team, not `403`." | test_s5_other_teams_* |
| 5 | POST /tokens: body names exactly one of `role` (feed/scanner) or `team_id`; unknown team 404; "A token that any caller holds or has held is `409 token_taken`."; old token unknown, new acts; "The answer does not repeat the token." | test_s5_new_*, test_s5_tokens_*, test_s5_token_held_is_409, test_s5_token_once_held_is_409, test_s5_token_rotation_twice |
| 6 | Release 201 shape; "Releasing a package and version that are already released is `409 already_released`." | test_s6_* |
| 7 | Advisory: 1–10 ranges, severity 0–100, likelihood 0–1000, package need not be released, `409 already_exists`, 201 shape; exploited 200 / `409 already_exploited`; GET (ops) | test_s7_* |
| 8 | Scan replaces everything; empty list; duplicate package 422; `409 unknown_release`; record shape, package order, `last_scan_day` null before first scan | test_s8_scan_*, test_s8_unreleased_version_*, test_s8_deployment_record_before_scan |
| 8 | Change: "carries `day` and at least one of `criticality` and `windows`"; new values used by record, weights and later plans; "does not move the fix-by day" | test_s8_change_*, test_s11_summary_risk_weights, test_s9_change_does_not_move_fix_by |
| 9 | Exposure opens through a scan or publication, closes when rule 2 stops holding, reopens as new; fields; fix_by bands; exploited; overdue when highest day > fix_by | test_s9_* |
| 9 | GET /exposures order, team scope, `deployment_id`, `limit` 1–500 default 100, `after`, `has_more`, 404 and 422 cases | test_s9_pagination_*, test_s9_default_limit_is_100, test_s9_bad_query_is_422, test_s9_team_sees_only_own |
| 10 | Plan 201 shape; slots 0–1000; "one plan per day … `409 already_planned`"; "An upgrade closes an exposure when the advisory's ranges do not contain the upgrade's version."; "A plan changes nothing a deployment runs" | test_s10_* |
| 11 | weight formula; summary fields; "`risk` is the sum of the weights of the open exposures on that day"; ops only | test_s11_* |
| 11 | "A quarter's **loss** is the sum, over its days, of the weights of the exposures that hold once that day's plan has been carried out." | objective (world_1 simulator, paired vs control) |
| 12 | Idempotency-Key required on the seven POSTs, 1–200 chars; repeat returns first response, no second effect, refusals included; reuse with other body/path `409 idempotency_key_reuse`; "A repeat is recognised before the `stale_time` check"; keys scoped to caller, kept across new tokens; recognised after restart | test_s12_*, restart, kill_under_load |
| 13 | Export/import restores teams, deployments, tokens, releases, advisories, scans, changes, tokens, exposures, plans, highest day, completed responses; 204; "An import of a document the service did not produce is `422 validation_failed` and changes nothing." | test_s13_*, limits (export/import at full volume ≤ 10 s) |
| 14 | Starting policy as control arm; "A service that plans better than this policy ends the same quarter with a lower one." | objective (candidate vs control mode, clamped gain; zero broken scenarios, latency margin ≥ 0.25 s) |
