# Stage 4 jury map (sealed suite v1)

Tests in `test_s4_stage4.py` unless noted. Stage-1..3 sentences stay covered by the carried stage-3 suite
(files verified by sha256 against `carried.json`; map: evidence/stage-3/jury-map.md). In those carried
tests the stage-4 record fields must be present and null (no amendment, withdrawal or acceptance).

| Quote (stage-4.md) | Tests |
|---|---|
| "An amendment carries `day` and at least one of `ranges` and `severity`, each as in §7." | test_amend_invalid_body_is_422_and_changes_nothing (17 bodies), test_amend_severity_only_keeps_ranges |
| "From then on, the advisory has the new values." | test_amend_record_shows_new_values_and_amended_day, test_amended_ranges_close_and_open_exposures, test_amended_severity_moves_fix_by_on_the_day_read |
| "A withdrawal carries `day` only. From then on, the advisory exposes nothing." | test_withdrawal_invalid_body_is_422, test_withdrawal_exposes_nothing_from_then_on, test_late_scan_respects_withdrawal |
| "Both take an `Idempotency-Key` as in §12." | test_amend_and_withdraw_need_idempotency_key, test_amend_repeat_returns_first_response |
| "Amending, withdrawing or flagging (§7) a withdrawn advisory is `409 withdrawn`." | test_withdrawn_advisory_refuses_amend_withdraw_and_flag, test_withdrawn_order_body_and_stale_time_first |
| feed caller (endpoint table); §5 401/403; §4 404 for an unknown path id | test_amend_and_withdraw_are_feed_only, test_amend_and_withdraw_unknown_advisory_404 |
| "The advisory record shows its current `ranges` and `severity`, and always carries `amended_day` ... and `withdrawn_day` (or `null`)." | test_amend_record_shows_new_values_and_amended_day, test_withdrawal_record; carried tests (null) |
| "A flag may carry `since`: ... an integer from 0 to the flag's `day`. Anything else is `422 validation_failed`." | test_since_bounds_inclusive, test_since_out_of_range_is_422 |
| "A `since` earlier than the advisory's `published_day` is `409 before_publication`." | test_since_before_publication_is_409 |
| "The advisory's `exploited_day` becomes `since`; without it, the flag's `day`" | test_since_sets_exploited_day, test_since_counts_from_that_day_as_known_now |
| "Requests are ordered by `day`, and requests with the same `day` by the order the service accepted them." | test_late_scan_same_day_follows_acceptance_order, timeline tests |
| "A deployment runs, at a moment, what its last scan up to that moment reported." | test_late_scan_changes_only_until_the_later_scan, test_late_scan_that_is_the_latest_changes_now |
| "An advisory has, at a moment, the `ranges` and `severity` of its last amendment ... It covers nothing before its publication or after its withdrawal." | test_amended_ranges_close_and_open_exposures, test_late_scan_before_publication_opens_at_publication, test_late_scan_respects_withdrawal |
| "An exposure ... runs from the moment rule 2 starts to hold until the moment it stops. Its `opened_day` is the day of its first moment." | test_late_scan_backdates_opened_day, test_timeline_now_and_past_as_known_now |
| "Rule 5 becomes: ... `fix_by` is its `opened_day` plus the days §9 gives for the advisory's `severity` on the day read" | test_amended_severity_moves_fix_by_on_the_day_read |
| "An open exposure is one that holds now. 'Reading the past' shows each day as it is known now" | test_timeline_now_and_past_as_known_now, test_since_counts_from_that_day_as_known_now |
| "A scan's `day` may be up to 14 lower than the highest accepted `day`. Any lower is `409 stale_time`. Every other request keeps §3's rule." | test_late_scan_up_to_14_days_lower, test_late_requests_other_than_scans_keep_stale_time (9 kinds), test_late_scan_more_than_14_lower_is_stale_and_changes_nothing, test_late_scan_order_stale_time_before_state |
| "`last_scan_day` is the highest `day` among the deployment's scans." | test_late_scan_backdates_opened_day, test_late_scan_changes_only_until_the_later_scan |
| "`known` together with `as_of`: a day from `as_of` up to the highest accepted `day`. Anything else, or `known` without `as_of`, is `422`" | test_known_out_of_range_is_422, test_known_bounds_inclusive |
| "With `known`, the response shows day `as_of` as the service knew it at the end of day `known`" | test_known_hides_what_was_accepted_later, test_known_shows_the_past_as_it_was_read_then, test_since_counts_from_that_day_as_known_now |
| "`POST /acceptances` team (own deployments), ops" and the 201 record | test_acceptance_record, test_acceptance_callers |
| "`until` is a day, at least `day`." | test_acceptance_invalid_body_is_422 |
| "An unknown deployment, or another team's to a team, is `404 not_found`." | test_acceptance_unknown_or_other_teams_deployment_is_404 |
| "An advisory to which the deployment has no open exposure, including an unknown one, is `409 not_exposed`." | test_acceptance_needs_an_open_exposure |
| "An acceptance is idempotent as in §12." | test_acceptance_needs_idempotency_key_and_repeats |
| "accepted on a day when an acceptance ... has `from` at most that day and `until` at least that day" / "`accepted_until`: the highest `until` among the acceptances covering the day read" | test_accepted_until_is_the_highest_covering_until, test_acceptance_covers_the_deployment_and_advisory_not_one_exposure, test_team_reads_accepted_until |
| "On a day it is accepted, an exposure is not `overdue` and its weight (§11) is 0." | test_accepted_exposure_is_not_overdue_and_weighs_nothing |
| "`POST /_test/import` also accepts a document exported by the stage-3 service ... A response completed before the export is repeated exactly as it was." | test_upgrade_import_stage3_export (live stage-3 service) |
| "After such an import, a scan dated before the highest `day` the document records is `409 stale_time`, and `known` must also be at least that day" | test_upgrade_import_stage3_export |
| §13 state transfer with stage-4 state | test_timeline_survives_export_and_import |

## Added in v2

| Quote | Tests |
|---|---|
| "Rule 4 does not count an exposure accepted on the plan's day." | test_plan_rule4_does_not_count_an_accepted_exposure, test_plan_may_leave_only_accepted_exposures_open, test_plan_counts_an_exposure_whose_acceptance_ended |
| rules 3/4 with amended, withdrawn advisories and late scans ("An open exposure is one that holds now") | test_plan_after_amendment_and_withdrawal_uses_current_advisories, test_plan_uses_what_runs_now_after_a_late_scan |
| §2 "every response the service has sent stays true after it" with stage-4 state; §12 repeats of amendments, withdrawals, flags with `since`, late scans and acceptances after a kill | restart4.py (gate step `restart4`) |
| §2 limits with stage-4 requests at full volume: `known` reads on every page, 50 late scans in flight, 100 acceptances, 20 amendments, 3 withdrawals; answers after a kill at full volume | limits4.py (gate step `limits4`) |
| stage-3 faultproxy survivors (partial record checks) | test_release_records_are_whole, test_via_records_are_whole |

## Added in v3 (rulings)

| Ruling | Tests |
|---|---|
| R4-1 body (null, other keys) and order 404 → 422 → key → stale → withdrawn; repeat of current values | BAD_AMEND 17–20, test_r4_1_amend_order_404_before_body_and_body_before_key_and_stale, test_r4_1_amendment_repeating_current_values_sets_amended_day |
| R4-3 `since: null`; withdrawn → already_exploited → before_publication | test_since_out_of_range_is_422[None], test_r4_3_withdrawn_before_already_exploited_before_before_publication |
| R4-6 `known` ignored on /deployments | test_r4_6_known_is_ignored_on_deployments |
| R4-7 order token → 403 → 422 → key → stale → 404 → not_exposed; id and `until` limits; counts | test_r4_7_acceptance_order, test_r4_7_accepted_exposures_still_count_open_and_exploited, test_r4_7_late_scans_never_rewrite_acceptances |
| R4-10 no as_of floor after a stage-3 import; `known` floor | test_upgrade_import_stage3_export (corrected in v3, see seal-log) |
| R4-13 (c) a late scan answers the deployment now | test_r4_13_late_scan_answers_the_deployment_now |

"A team may fail to carry out an upgrade of a plan" is not observable through the API alone; the sealed
world_4 quarters (every profile, including `interrupted`, one at the largest size) cover it in the objective.
"A starting policy" is the control arm (`PLANNER=reference`).
