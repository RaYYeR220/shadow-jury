# Seal log: stage 2

Sealed directory: `{private}/s2` (Examiner only). Every version is registered in `evidence/stage-2/seal.json`
by `factory/tools/seal.py make`.

## v1 (2026-12-20)
- 640 tests. The stage-1 suite v7 carried over, with each exact record it expects now carrying
  `"ecosystem": "plain"` ("Every record that names a package carries its ecosystem beside it").
- New, `test_s2_stage2.py`: ecosystems in records, the `ecosystem` filter and its 422, version grammar and
  order of each ecosystem (chains checked pair by pair through ranges), the same version written differently,
  the 64-character limit, slots (shared and plain, spec example, random fleets with yanks and freezes checked
  against an independent model of rules 3 and 4), yanks, freezes, the import of a stage-1 export (run against
  a live stage-1 service), a stage-2 export round trip, and the dashboard page at the HTTP level.
- Dry run against the accepted stage-1 build (223cbf3): the new tests fail as expected, with no error raised
  by the tests themselves.
- Still to come in later versions: the browser walk of the dashboard, restarts and the full-volume limits at
  stage 2, the gate orchestration for stage 2, and the sealed world_2 quarters.
