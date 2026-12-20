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

## v2 (2026-12-20)
- Adds: `ui/test_ui_dashboard.py`, 17 browser tests of the dashboard in headless Chromium (Playwright, inside
  the service's network). They check the controls, that nothing of the fleet shows before open, the error for
  any token that is not the ops token, the summary as plain integers, the first 50 rows in API order with
  package, version, due and state, the ecosystem select, refresh keeping the token and the filter, and that
  nothing loads from another host.
- `run_gate.py` for stage 2: the suite runs beside a live stage-1 service built from the candidate's
  `stage-1/`, with zero skips required. The objective plays world_2 at stage 2. A new `ui` part runs the walk.
- No sealed test was changed or removed.
- Sealed world_2 quarters (private, outside the sealed folder, registered here by hash):
  `objective-s2/scenarios.json` sha256 b657336a643d11457ec610cbf586407176fb78acb085939ec33e9575131bc85c;
  `objective-s2/objective_play.py` sha256 374aa84a165236251e515eff2a0c277aebcb5189719d2188f73e01f4637fb692.
  8 quarters from fresh seeds: default ×3, small ×2, dense, wide and largest (300/20/100/600/180).
- `gate.json` v1: R-13 integrity, the stage-2 and stage-1 builds, the sealed suite, the stage-1 regression
  (suite v7 against the candidate's `stage-1/`), the UI walk, the objective, and the external check
  `--stage 2`. carry_commit is 87f47a6.
