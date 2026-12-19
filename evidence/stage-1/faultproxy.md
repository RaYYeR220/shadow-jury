# Stage 1: can the jury convict?

Target: the Examiner's private reference counter (not product code), in a container at 127.0.0.1:18410.
Plan: `faultproxy.py plan --seed 41901 --count 30 --delay-s 6` (delay 6 s, above the 5 s per-request limit).
Suite under the proxy: every sealed HTTP test except J1_28 (50 simultaneous clients overflow the proxy's own
listen backlog, so that test measures the proxy, not the mutant).

| Run | Result |
|---|---|
| v1 suite, 30 mutants | control passed; 11 applied, 10 killed (0.91). Survivor: #15 status_2xx_to_4xx on the 2nd GET (an unchecked GET /health in J1_11). 19 unapplied: 4xx, array and bool families, which this API never produces. Several runs failed with unapplied mutants because back-to-back runs exhausted the Windows client ports (WinError 10048); fixed in v2. |
| v2 suite, mutant 15 | control passed; applied, killed. |

Lifecycle negative control: a deliberately broken reference image (counter persisted to disk, port fixed at 8080)
run through `run_gate.py`: 25 passed, 3 failed, exactly the expected three: J1_02 (graceful restart kept 4243),
J1_02b (hard restart kept 4243), J1_03 (PORT=9137 never healthy). Correct reference image: 28/28.
