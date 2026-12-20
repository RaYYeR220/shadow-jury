# Jury map: stage 3

Each sentence of `stage-3.md` the sealed suite checks, with the test areas that check it. Test names stay sealed until
the stage closes; areas are named by file and test-name prefix. Files: `suite/test_s3_stage3.py` (new), the
carried stage-1 and stage-2 files, `limits_check.py`, `restart_phases.py`, and `ui/test_ui_dashboard.py`.

| quoted text | checked by |
|---|---|
| "The stage-1 and stage-2 requirements continue to apply, with the changes below." | the whole stage-2 suite v4 carried over (stage-3 record shapes); the restart, kill-under-load and full-volume phases; the dashboard walk; the regression steps (stage-1 v7 on `stage-1/`, stage-2 v4 and its walk on `stage-2/`) |
| "A release may carry "requires": a list of up to 10 requirements, each naming another package of the same ecosystem and a range of its versions" | `req_release_record_*`, `req_up_to_ten`, `req_ranges_in_release_ecosystem`, `req_range_text_of_other_ecosystem_*` |
| "A release without requires requires nothing." / "The release record always shows requires, [] when there is none." | `req_without_requires_*`, `req_empty_list_*`, the carried exact release records |
| "Ranges are as in §3, in the ecosystem's order" | `req_invalid_requires_*` (bounds out of order, not of the ecosystem), the `holds` checks in the plan tests |
| "A requirement names a package other than the release's own, at most once per release." | `req_invalid_requires_*` (own package, a package twice) |
| "The package it names need not have a release yet." | `req_package_need_not_have_a_release` |
| "A package requires another on a deployment when the release of the version the deployment runs lists it. The requirement holds when the deployment runs the required package at a version inside the requirement's range." | `via_uses_release_of_the_same_version`, `via_requirement_counts_even_when_not_holding`, every plan test |
| "A package a deployment runs is top-level when no other package the deployment runs requires it." | `via_*` (cycle, chain, only packages run, ecosystems) |
| "Every exposure gains via ... in package order, without repeats; the list is empty when no top-level package reaches it." | `via_two_clients`, `via_chain`, `via_cycle_*`, `via_in_package_order_*`, `via_follows_the_latest_scan`, `via_shown_with_every_filter`, random fleets (every exposure against the model) |
| Rule 3, third sentence: "every requirement of an upgraded package holds, and so does every requirement on an upgraded package." | `plan_requirement_on_upgraded_package_holds`, `plan_requirement_of_upgraded_package_holds`, `plan_requirement_on_package_not_run_*`, `plan_spec_example_*`, random fleets |
| Rule 4 replaced: "fewer than slots slots only when no set of upgrades of one deployment, which rule 3 allows to be added to the plan together, would close an open exposure." | `plan_spec_example_three_slots_close_it`, `plan_requirement_of_upgraded_package_holds` (two slots), `plan_shared_slot_bundle_on_two_deployments`, random fleets (the model searches every set) |
| "A deployment's upgrades on one day are carried out at the same time." / the worked example | `plan_spec_example_*` (1, 2 and 3 slots) |
| "GET /exposures and GET /summary accept an as_of query parameter: a day, an integer from 0 to the highest accepted day. Anything else is 422" | `asof_out_of_range_*`, `asof_highest_day_counts_only_accepted`, `asof_bad_limit_still_422` |
| "the response shows the fleet as it stood at the end of that day, after every request whose day was at most as_of, and nothing later" (exposures with version and via, exploited, overdue; summary) | `asof_shows_each_day_as_it_stood` (days 0–14 against live end-of-day snapshots), `asof_overdue_and_exploited_by_that_day`; at full volume, the `as_of` reads in `limits_check.py` before and after a SIGKILL |
| "Every other query parameter of GET /exposures applies as without as_of." | `asof_other_query_parameters_apply` (paging, deployment_id, ecosystem, team token) |
| "GET /deployments/{deployment_id} accepts as_of too ... (null when there was none)" | `asof_shows_each_day_as_it_stood`, `asof_deployment_before_any_scan`, `asof_team_reads_own_deployment` |
| "POST /_test/import also accepts a document exported by the stage-2 service ... After such an import, as_of must also be at least the highest day the document records" | `upgrade_import_stage2_export` (live stage-2 service; byte-exact replays; releases require nothing; ecosystems kept; the `as_of` floor; the quarter continues); `asof_survives_export_and_import` |
| "A starting policy" | the control arm `PLANNER=reference` in the objective step: 9 sealed world_3 quarters across the standard, shared and staggered profiles, zero broken, latency headroom ≥ 0.25 s, mean clamped gain reported. world_3's audit also reads the past. |
