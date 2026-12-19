# Stage 1 seal log

| Version | Date (UTC) | Change | Reason |
|---|---|---|---|
| 1 | 2026-12-19 | Initial sealed suite: 28 tests (suite.py + run_gate.py) | Written from the specification only, before product work |

Note for the gate: the external step's require reads `claimed_stage in [1, "1"]` because the harness
copies its `--stage` argument into `claimed_stage`, and its type (number or text) is not documented.
Either way it requires that exactly stage 1 is claimed.
| 2 | 2026-12-19 | `suite.py` request helper: when connecting fails with a client-side local-port shortage (WinError 10048/10049/10055, EADDRINUSE/EADDRNOTAVAIL/ENOBUFS), wait 0.25 s and connect again; the 5 s / 10 s limit is measured from the attempt that got through, including connect. Refused or reset connections are still failures. | The test failed against a correct reference service because the jury machine ran out of local ports; that failure says nothing about the candidate. Made before any candidate existed. |
| 2 | 2026-12-19 | `J1_26_concurrent_reads_during_increments_are_monotonic`: each of 4 readers now does at most 300 reads, 10 ms apart, instead of an unpaced loop. | Same cause: the unpaced loop exhausted client ports. The quoted requirement ("All clients share the same counter") is checked the same way. |
| 2 | 2026-12-19 | `J1_11_health_has_no_effect_on_counter` now also requires each of its GET /health answers to be 200 application/json with status ok. | Fault proxy gap: a mutant turning the 2nd GET response into a 4xx survived. Adds a check; removes none. |
