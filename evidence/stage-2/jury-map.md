# Jury map: stage 2

Each sentence of `stage-2.md` that the sealed suite checks, with its ledger id and the test areas that check it.
Test names stay sealed until the stage closes; areas are named by the file and the test-name prefix.
Suite files: `suite/test_s2_stage2.py` (new), the carried stage-1 files (`suite/test_s*.py`, `restart_phases.py`,
`limits_check.py`), and `ui/test_ui_dashboard.py` (browser walk).

| ledger | quoted text | checked by |
|---|---|---|
| R2.1 | "The stage-1 requirements continue to apply, with the changes below." | the whole stage-1 suite v7 carried over, with exact records now carrying `"ecosystem": "plain"`; restarts, kill under load and full volume as at stage 1; and the stage-1 regression step against `stage-1/` |
| R2.2 | "A package is its ecosystem and its name together ... A deployment may run both." | `eco_same_name_*`, `eco_advisory_only_touches_*` |
| R2.3 | "may carry "ecosystem". Without it, the package is in plain. Any other value is 422 validation_failed." | `eco_release_without_ecosystem_*`, `eco_scan_entry_without_*`, `eco_other_ecosystem_value_*` (release, advisory, scan entry, yank) |
| R2.4 | "Wherever §1-§14 speak of a package, they mean a package in its ecosystem." | `eco_same_name_*` (already_released and unknown_release per ecosystem), `ver_order_*`, `slots_*` |
| R2.5 | "Every record that names a package carries its ecosystem beside it" | `eco_release_carries_*`, `eco_advisory_record_*`, `eco_deployment_packages_*`, `eco_advisory_only_*` (exposure record), the plan checks in the model (an upgrade without `ecosystem` breaks rule 3), and the carried exact-record tests |
| R2.6 | "A deployment's packages are in order of ecosystem name, then package name, each compared as a string" | `eco_deployment_packages_carry_ecosystem_and_order` |
| R2.7 | "GET /exposures takes one more optional query parameter, ecosystem ... Any other value is 422" | `eco_exposures_filter_*` (also with paging and with `deployment_id`), `eco_exposures_other_ecosystem_value_*` |
| R2.8 | "text that is not a version of the package's ecosystem, or is longer than 64 characters, is 422 ... A range's bounds are in its advisory's ecosystem." | `ver_valid_text_*`, `ver_invalid_text_*`, `ver_other_ecosystems_text_*`, `ver_64_characters_*`, `ver_range_bounds_*`, `ver_scan_version_in_entry_*` |
| R2.9 | "Two versions are the same version when neither is older than the other ... every rule about a released version means the same version, not the same text." | `ver_same_version_written_differently` (already_released, scan accepted, range bounds), `yank_twice_*` (by another text), `yank_by_other_text_*`, `yank_200_names_release_as_released` |
| R2.10 | "Records keep a version as the request that gave it wrote it" | `ver_records_keep_written_text`, `ver_same_version_*` (deployment and exposure keep the scan's text) |
| R2.11–R2.18 | the grammar and order of plain, wren, heron and crane | `ver_order_of_each_ecosystem`: every pair of a 7-to-21-version chain per ecosystem, through `introduced` and `fixed` bounds; plus the grammar tests above |
| R2.19–R2.21 | slots, and rules 3 and 4 counting slots | `slots_shared_version_takes_one_slot`, `slots_plain_upgrades_take_a_slot_each`, `slots_spec_example_three_slots`, `slots_rule3_*`, `slots_rules_3_and_4_on_random_fleets` (an independent model, with yanks and freezes) |
| R2.22 | POST /yanks: 200 answer, unknown_release, already_yanked, Idempotency-Key | `yank_*` (answer, plain default, 409s, 401/403, 422 bodies, missing key, repeat and reuse of a key, stale_time) |
| R2.23 | "From the yank on, no plan upgrades to the yanked release ... A scan may still report a yanked release." | `yank_excluded_from_plans`, `yank_by_other_text_excluded_*`, `yank_scan_may_report_*`, random fleets |
| R2.24 | POST /freezes: 201 answer, from ≥ day, until ≥ from, 404 for an unknown or another team's deployment, Idempotency-Key | `freeze_*` (answer, team and ops, 404s, 401/403, 422 bodies, bounds, key, stale_time) |
| R2.25 | "On a day it is frozen, a plan has no upgrade of it, whatever its windows" | `freeze_no_upgrade_on_frozen_days`, `freeze_day_before_from_*`, `freeze_every_freeze_counts`, `freeze_only_its_deployment`, random fleets |
| R2.26 | "POST /_test/import also accepts a document exported by the stage-1 service ... A response completed before the export is repeated exactly as it was." | `upgrade_import_stage1_export`, run against a live stage-1 service built from the candidate's `stage-1/` (zero skips required); `upgrade_stage2_export_roundtrip_*` |
| R2.27 | "GET /dashboard ... needs no token ... loads nothing from any other host." | `dash_served_without_token`, `dash_loads_nothing_*` (HTTP), and the browser walk recording every request |
| R2.28 | the data-testid table | the browser walk: controls, summary as plain decimal integers equal to GET /summary, the first 50 rows in API order with package, version, due and state, a select with the five values, choosing an ecosystem |
| R2.29 | "dashboard-error Visible, with a message, when the token is not the ops token. No part of the fleet is shown with it." | the browser walk with an unknown token and the feed, scanner and team tokens, and with a wrong token after a good open |
| R2.30 | "Before dashboard-open succeeds, no summary-* or exposure-* element is visible." | the browser walk |
| R2.31 | "dashboard-refresh: Reads the fleet again, keeping the token and the ecosystem filter" | the browser walk (the fleet changes behind the page) |
| R2.32–R2.33 | starting policy as the control arm; objective | the objective step: 8 sealed world_2 quarters, the candidate against the same image with `PLANNER=reference`, zero broken, slowest answer with ≥ 0.25 s headroom under 1 s, mean clamped gain reported |

No sentence of the specification is missing from the Lead's ledger.
