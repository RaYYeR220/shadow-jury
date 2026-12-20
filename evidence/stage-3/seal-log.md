# Seal log: stage 3

Sealed directory: `{private}/s3` (Examiner only). Every version is registered in `evidence/stage-3/seal.json`
by `factory/tools/seal.py make`.

## v1 (2026-12-20)
- 708 API tests plus the 17-test dashboard walk (`ui/`).
- The stage-2 suite v4 is carried over. The exact records it expects now carry the stage-3 fields: a release
  carries `"requires": []` ("The release record always shows `requires`, `[]` when there is none"), and an exposure
  with no requirements carries `"via": [<its package>]` (the package is top-level).
- New, `test_s3_stage3.py`, covering:
  - Requirements: the record, `[]`, a package with no release yet, the limit of 10, the 422s (own package, a
    package twice, bounds out of order or not of the ecosystem, shapes), and a repeated Idempotency-Key.
  - `via`: none, two clients, a chain, a cycle, a requirement that does not hold, a package not run, other
    ecosystems, the same version written differently, package order, a later scan, and every filter.
  - Plans with requirements: the spec's example with 1, 2 and 3 slots, requirements on and of an upgraded
    package, a required package the deployment does not run, a shared-slot bundle on two deployments, and random
    fleets in each ecosystem. These are checked against an independent model of rules 3 and 4; for rule 4 the
    model searches every set of upgrades of one deployment.
  - Reading the past: `as_of` validation and the highest accepted day; each day 0–14 read back as it stood at
    that day's end (exposures, summary and deployments), compared with live snapshots taken at each day's end;
    filters; exploited and overdue as of the day; a deployment before its first scan; team access; and history
    surviving export and import.
  - The import of a stage-2 export against a live stage-2 service built from the candidate's `stage-2/`. It
    checks byte-exact replays, that releases require nothing, the floor on `as_of`, and that the quarter
    continues.
  - The gap faultproxy found at stage 2 (mutant 20): `GET /advisories/{id}` must answer the whole record that
    the POST created.
- `run_gate.py` for stage 3: the suite runs beside live stage-1 and stage-2 services, and the objective plays
  world_3 at stage 3.
- Sealed world_3 quarters (private, outside the sealed folder, registered here by hash):
  `objective-s3/scenarios.json` sha256 21c463e6dcce30b6d56e2d96208280243664063a5f9f3a486a6a7bba1aa6eb8e;
  `objective-s3/objective_play.py` sha256 e3d7db9f1b739f7b406438cfd7fb06e6df677e14f65c5396b305a56126cce0a4.
  9 quarters from fresh seeds across every family and every profile (standard, shared, staggered), including
  the largest size of both the standard and the shared profile.
- `gate.json` v1 runs, in order:
  - R-13 integrity;
  - builds of `stage-3/`, `stage-2/` and `stage-1/`;
  - the sealed stage-3 suite;
  - regressions: the stage-1 suite v7, the stage-2 suite v4 and the stage-2 dashboard walk;
  - the stage-3 dashboard walk;
  - the objective;
  - the external check with `--stage 3`.
  carry_commit is f75ce7a.
- Dry run against the accepted stage-2 build (191b9c0): the stage-3 tests fail where stage 3 adds behaviour.
  The tests themselves raised no error other than the missing `requires` and `via` keys.

## v2 (2026-12-20)
- `limits_check.py` adds reading the past at full volume. At 42,297 open exposures it reads `as_of` 0, 30, 60,
  90 and 119 for exposures (every page), the summary and a deployment, and holds each to the 1 s limit. It
  checks that each summary's count matches the exposures listed, and that `as_of` 119 equals the live state.
  After the SIGKILL restart, the same reads must give the same answers.
- No sealed test was changed or removed.

## v3 (2026-12-20): one correction, because the test contradicted the quoted text; the objective trimmed for time
- `test_plan_requirement_of_upgraded_package_holds` required the one-slot plan to be empty. Stage-1 rule 3 lets a
  plan upgrade any package the deployment runs "to a released version newer than the one it runs". Candidate 1
  (63ca1de) upgraded `zlib` alone to 2.0.0, which breaks no requirement and is allowed. The test now checks that
  one-slot plan against the model of rules 3 and 4, and that it does not move `libz` (libz alone breaks its own
  requirement, and the pair takes two slots). The two-slot assertion is unchanged. The corrected test passes
  against candidate 1's image.
- Objective: the step took 1,246 s on candidate 1, over the 20-minute bound. Two quarters are removed:
  s3-default-standard-a and s3-default-shared-a. The standard and shared profiles are still covered at small,
  wide and largest size, and both largest quarters stay. The 7 quarters took about 1,075 s on candidate 1.
  `objective-s3/scenarios.json` is now sha256 8280ceff42e9c3e7c3c648641217316235a6b69e42c5c5293494284ae04e2146;
  `objective_play.py` is unchanged.
- No other test was changed or removed.
