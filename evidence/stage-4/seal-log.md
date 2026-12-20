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
