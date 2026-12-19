# Stage 1 seal log

| Version | What changed | Why |
|---|---|---|
| v1 | First sealed suite: contract, callers, days/versions/ranges/names, records, exposures, plans (rules 3–4 against an independent model), summary, retries, transfer, restart phases. 434 tests. | Initial seal, before any stage-1 product commit. |
| v6 | Added `integrity_check.py` and a first gate step that runs it. The gate is now run with `--trusted-author` for examiner, lead, engineer, designer and optimizer @shadowjury.local. No test changed. | Ruling R-13: merges by other seats are trusted only when (i) each non-Examiner commit listed for gate.json or seal.json is a merge whose blob equals a parent's blob, and (ii) both files at the candidate equal the Examiner's latest commit of each. A failure of either is an integrity FAIL. |
| v5 | conftest: `all_exposures` fails when `has_more` is true and no exposure follows, or when a page exceeds `limit`. Every response must match its status (a 4xx or 5xx carries the §4 envelope, a 2xx carries no `error`). With `EXPOSURE_TIMING=1` every request is held to §2's limit (1 s; 10 s for POST /_test/reset and /_test/import). run_gate sets `EXPOSURE_TIMING=1` in-network. limits_check: GET /_test/export is held to 1 s instead of 10 s. No test was removed or loosened. | Faultproxy found mutants 6, 12 and 19 surviving (evidence/stage-1/faultproxy.md). The export limit was wrong: §2 says "1 s (10 s for `POST /_test/reset` and `POST /_test/import`)", so export gets 1 s. |
| v4 | Added `ext_wrap.py`. gate.json now runs the prescribed external command, unchanged, through it. No test changed. | accept_check creates the parent folder of `result_json` (`{work}/external-1/`) before the step runs, and the external harness refuses an existing `--out` ("already exists; use a fresh output directory"). So the step could never run (gate runs 1 and 2 on ca6a446). The wrapper removes that folder only when it is empty. |
| v3 | `run_gate.py`: the control arm is started with `-e PLANNER=reference` instead of `EXPOSURE_POLICY=control`. No test changed. | The runner contradicted the Lead's ruling R-2 ("env `PLANNER=reference` runs the §14 starting policy"). |
| v2 | Added `run_gate.py` (in-network runner: 2 vCPU, 3 GiB, internal Docker network, SIGKILL restarts) and `limits_check.py` (full data volume, 180 days, 50 in flight, reset/export/import ≤ 10 s, kill at full volume). No v1 test was changed or removed. | Adds tests for §2 limits and restarts. |

## Sealed objective scenarios (private until the run ends)

These are kept outside the sealed suite folder so that publishing the suite after a PASS does not show them. They are registered here by hash:

- `objective-s1/scenarios.json` sha256 `0f7876ec27bbecf7f3eaeb8946a0a9c69c93049a43c51fec58659d27c91dee9d`: 8 quarters from fresh seeds across the families default, small, dense, wide and largest (300 deployments, 20 teams, 100 packages, 600 advisories, 180 days).
- `objective-s1/objective_play.py` sha256 `09ad52cbce4719c9e6c10199f312bee9ac080d0c35624ca7f35cc6c96bd5c792`: plays each quarter with `world_1` against the candidate and against the same image in its control mode, then writes `paired.py` rows.
