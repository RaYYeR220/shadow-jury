# Stage 4 faultproxy: can the jury convict?

Run by the examiner on the host against the accepted stage-4 image (4441398, product identical to 3c7f2b7),
started as `examiner-fp4` on 127.0.0.1:18430. The suite command runs `test_s4_stage4.py -x` with the 1 s
per-request limit enforced (EXPOSURE_TIMING=1); the stage-3 import test is left out because it needs a live
stage-3 service.

    python factory/tools/faultproxy.py plan --seed 9191 --count 24 --out fp4-plan.json
    python factory/tools/faultproxy.py run --upstream http://127.0.0.1:18430 --plan fp4-plan.json \
      --suite-cmd "python <private>/fp4_suite.py {url}" --out fp4-kills-1.json --suite-timeout 300

Result: the control run passed (126 passed). 14 faults were applied and 11 were caught (kill rate 0.79).
10 faults never applied, because their triggers were PUT, PATCH or DELETE requests or 4xx arrays, and the
API has none of those.

| id | family | trigger | outcome |
|----|--------|---------|---------|
| 2, 4, 5, 6, 12, 14, 17, 18, 19, 20, 23 | various | various | killed |
| 13 | array_reverse | 3rd JSON 2xx response with a target | survived |
| 15 | int_shift | 3rd JSON response to a POST with status 2xx | survived |
| 22 | delay (1.2 s) | 1st response with status 2xx | survived |

## Why they survived

- 13: the 3rd 2xx JSON answer is the GET of an advisory whose `ranges` has exactly one element. Reversing a
  one-element list changes nothing, so this fault is equivalent to no fault.
- 22: the 1st 2xx response is `POST /_test/reset`, whose limit is 10 s (§2). A 1.2 s delay is within the
  limit, so this is also equivalent to no fault.
- 15: the 3rd JSON answer to a POST is a setup request (the advisory that
  `test_amend_severity_only_keeps_ranges` publishes). That test checks only its status, so a shifted
  `published_day` passes there. The tests that are about publication check the whole advisory record
  (`test_amend_record_shows_new_values_and_amended_day`, `test_withdrawal_record`, the carried §7 tests).

## Gap

Only id 15 is real: a setup answer read for its status alone. It is not a missing requirement, because the
same field is checked whole elsewhere. Stage 4 is the last stage and was accepted on seal v4. The gap is
recorded here and no seal changes.
