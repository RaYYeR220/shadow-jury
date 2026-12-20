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

## v3 (2026-12-20)
- Full volume at stage 2: `limits_check.py` now spreads the 100 packages over the four ecosystems, 25 each,
  with 30 releases each in that ecosystem's grammar: pre-releases, rc, .post, .dev and ~rc texts. Records,
  scans and plans carry `ecosystem`. The volume, the 50 requests in flight, the 0.5 s plan margin before and
  after a SIGKILL, and the 1 s and 10 s limits are unchanged. There are 42,297 open exposures at load.
- `model.py`: comparisons now use one sort key per version, so 180 full-volume plan checks stay fast. The
  step-by-step comparison is kept beside it. The sort key, the step-by-step comparison and world_2's `order`
  agree on all 4,145 pairs of the suite's version lists.
- No sealed test was changed or removed.

## v4 (2026-12-20): two corrections, each because the test contradicted the quoted text
Candidate 1 (0beef3e) made both errors visible. Each test is corrected to the specification's text:
- `test_eco_advisory_record_carries_ecosystem` and `test_ver_range_bounds_in_advisory_ecosystem` published the
  heron range `{"introduced": "1!0.3", "fixed": "2.0rc1"}`. Epoch 1 is newer than epoch 0, so `introduced` was
  newer than `fixed`. That contradicts stage-1 §Ranges, "When both are versions, `introduced` is older than
  `fixed`", and stage-2 heron rule 1, "The epoch, as a number". The range is now
  `{"introduced": "1!0.3", "fixed": "1!2.0rc1"}`; the 422 for a bound in another ecosystem is still checked.
- `test_yank_without_token_is_401` and `test_freeze_without_token_401` expected the code `unauthorized`. That
  contradicts stage-1: "A missing or unknown token is `401 unauthenticated`". They now expect
  `unauthenticated`.
- No other test was changed or removed. The corrected tests were run against candidate 1's image: 5 passed.
