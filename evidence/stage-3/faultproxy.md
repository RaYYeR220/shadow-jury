# Stage 3 faultproxy: can the jury convict?

Command (examiner, host, against the stage-3 candidate-1 image 63ca1de started as `examiner-s3c1` on
127.0.0.1:18414; product of candidate 2, 9132486, is identical):

    python factory/tools/faultproxy.py --upstream http://127.0.0.1:18414 --seed 7373 \
      --plan <private>/fp3-plan.json --out <private>/fp3-kills-1.json \
      -- python <private>/fp3-suite.py   # runs the stage-3 test file with -x through the proxy

Result: control run passed (67 passed, 1 skipped); 16 faults applied, 11 killed (kill rate 0.69).

| id | family | trigger | outcome |
|----|--------|---------|---------|
| 1, 6, 8, 9, 10, 12, 14, 16, 17, 21, 23 | various | various | killed |
| 4 | int_shift | 3rd JSON response that has a target | survived |
| 13 | string_swap | 2nd JSON object response to a GET 2xx | survived |
| 15 | bool_flip | 1st JSON object response to a GET 2xx | survived |
| 20 | int_shift | 2nd JSON response that has a target | survived |
| 24 | delay | 2nd response | survived |

## Why they survived

- 4, 20: the 2nd and 3rd JSON responses are release records in the opening requirement tests, which
  check only the `requires` field of the answer; a shifted `day` passes.
- 13, 15: the first GETs that return objects are read in tests that check only one field (`via`, or the
  `requires` echo), so a swapped string or flipped flag elsewhere in the record passes.
- 24: on the host the 1 s limit per request is not enforced (EXPOSURE_TIMING is set only in the gate's
  in-network run), so a delayed answer passes the host run. The gate run does enforce it.

## Gaps closed

All five are partial-record checks, not missing requirements. The stage-4 suite (carried from s3)
compares every release record and every exposure record it receives in these tests as a whole (the
model's record), and runs the faultproxy host check with EXPOSURE_TIMING=1. Stage 3 is judged by
seal v3; the stage-2 survivor (whole advisory record on GET) is covered in v3.
