# Stage 4 seal log

## v1

- New `test_s4_stage4.py` (stage-4 requirements), new `conftest.py` (stage-4 helpers; carried tests read
  records after checking the stage-4 fields are present and null), `run_gate.py` (assembles the suite from
  the sealed stage-3 files, verified by sha256 against `carried.json`, plus this folder; starts live
  stage-1, stage-2 and stage-3 services).
- Two carried stage-3 tests are deselected, because each contradicts the quoted stage-4 text "A scan's `day`
  may be up to 14 lower than the highest accepted `day`. Any lower is `409 stale_time`.":
  - `test_s3_days_versions.py::test_s3_every_state_change_is_checked_for_stale_time[scan]` expects a scan
    1 day lower than the highest day to be `409 stale_time`. Replaced by
    `test_late_scan_more_than_14_lower_is_stale_and_changes_nothing` and
    `test_late_requests_other_than_scans_keep_stale_time`.
  - `test_s4_contract.py::test_s4_order_stale_time_before_state` expects the same for a scan 1 day lower.
    Replaced by `test_late_scan_order_stale_time_before_state`.

## v2

Additions only; no sealed test changed or removed.
- Plans with accepted exposures, amended or withdrawn advisories, and late scans (5 tests).
- Whole release and exposure records (2 tests; closes the stage-3 faultproxy survivors).
- `restart4.py`: stage-4 state and repeats across a kill. `limits4.py`: stage-4 requests at full volume and
  across a kill there. `run_gate.py` runs both as suite steps `restart4` and `limits4`.

## v3

One sealed test changed:
- `test_upgrade_import_stage3_export` expected `as_of=5&known=6` to be 422 after importing a stage-3 document
  whose highest day is 6. That contradicts the quoted text: the stage-4 "Upgrades" section sets floors only
  for scans ("a scan dated before the highest `day` the document records is `409 stale_time`") and for
  `known` ("`known` must also be at least that day"), not for `as_of`. R4-10 confirms it: "A stage-3 document
  carries its history, so it has no as_of floor." The test now expects `known` below 6 to be 422
  (`as_of=5&known=5`, `as_of=3&known=4`) and `as_of=5&known=6` to equal the plain `as_of=5` read.

Additions (rulings R4-1, R4-3, R4-6, R4-7, R4-13): null fields and an `ecosystem` key in amendments (422),
`since: null` (422), the amendment and withdrawal error order, an amendment that repeats the current values,
withdrawn before already_exploited before before_publication, `known` ignored on GET /deployments/{id},
the acceptance error order and id/`until` limits, accepted exposures still counted in `open_exposures` and
`exploited_open`, late scans never rewriting acceptances, and a late scan answering the deployment now.

## v4

One sealed check changed, in `conftest.py`. The carried tests' check that every advisory record carries
`amended_day` and `withdrawn_day`, and every exposure record carries `accepted_until`, was also applied to the
answers of the live stage-1 and stage-2 services that the carried import tests use. That contradicts the
quoted text: those fields are stage-4 requirements ("The advisory record ... always carries `amended_day`"),
and stage-1 and stage-2 services are judged by their own stages. The check now applies only to the service
under test (EXPOSURE_BASE). Seen on stage-4 candidate 1 (3c7f2b7): `test_upgrade_import_stage1_export` and
`test_upgrade_import_stage2_export` failed at the stage-1/stage-2 service's own advisory answer, before
anything reached the candidate. With v4 the whole suite passes on that candidate's images (833 passed, host run).
