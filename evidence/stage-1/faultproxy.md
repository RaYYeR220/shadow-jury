# Stage 1: can the jury convict? (faultproxy)

Target: candidate 1, image built from `ca6a446f6c0a53edc459077b6f491c4f18fd029b`. It was started on 127.0.0.1:18401 with `--cpus 2 --memory 3g`.
Plan: `python factory/tools/faultproxy.py plan --seed 4242 --count 24` (24 mutants across 10 families).
Suite command: the sealed pytest suite against the proxy URL, `-x` (private wrapper `fp_suite.py`).
Runs: `faultproxy.py run --upstream http://127.0.0.1:18401 --mutants <batch> --suite-timeout 300|400`, each inside `bg.py run --lock heavy`.

| Mutant | Family | Trigger | Applied | Result with suite v4 | Result with suite v5 |
|---|---|---|---|---|---|
| 2 | status_4xx_to_4xx | every 4xx | yes | killed | killed |
| 4 | int_shift | every 2xx JSON | yes | killed | killed |
| 6 | bool_flip | 2nd GET object | yes | **survived** (`has_more` flipped on a one-page list) | killed |
| 7 | string_swap | every 2xx object | yes | killed | killed |
| 8 | status_2xx_to_4xx | 3rd POST 2xx | yes | killed | killed |
| 11 | status_4xx_to_4xx | 3rd POST 4xx | yes | killed | killed |
| 12 | delay 1.2 s | 3rd GET | yes | **survived** (the functional suite had no time limit) | caught in-network only, see below |
| 14 | drop_key | 1st POST 4xx | yes | killed | killed |
| 15 | string_swap | 1st GET 2xx | yes | killed | killed |
| 16 | status_2xx_to_2xx | 1st 2xx | yes | killed | killed |
| 19 | status_2xx_to_4xx | 1st GET 2xx | yes | **survived** (status not read at that call site) | killed |
| 21 | status_2xx_to_4xx | 1st 2xx | yes | n/a | killed |
| 23 | drop_key | 2nd GET 2xx | yes | n/a | killed |
| 1, 3, 5, 9, 10, 13, 17, 18, 20, 22, 24 | various | PUT, PATCH or DELETE triggers, or no target | no | not counted | not counted |

Gaps closed in seal v5 (see seal-log.md):
- Paging: after a page with `has_more` true, the next page must not be empty. A page never exceeds `limit`.
- §4 consistency on every response: a 4xx or 5xx carries the error envelope, and a 2xx never carries `error`.
- §2 per-request limit inside the suite: 1 s, or 10 s for POST /_test/reset and /_test/import. It runs only in-network (`EXPOSURE_TIMING=1`, set by run_gate). Host-side timing is not evidence on this machine: one host-side control run saw a 2.56 s outlier on POST /releases. So mutant 12 is caught by the gate's in-network run, not by this host-side proxy run.
- Full-volume check: GET /_test/export is held to 1 s (§2 gives 10 s only to reset and import).

Notes:
- Kill rate over applied mutants: 10/13 with suite v4. With suite v5, 12/12 host-side, plus the delay mutant in-network.
- Two batches were invalidated by Windows ephemeral-port exhaustion in the host proxy (`WinError 10048`, a 502 on the control run). They were rerun after a pause.
