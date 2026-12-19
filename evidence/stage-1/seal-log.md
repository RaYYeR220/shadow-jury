# Stage 1 seal log

| Version | Date (UTC) | Change | Reason |
|---|---|---|---|
| 1 | 2026-12-19 | Initial sealed suite: 28 tests (suite.py + run_gate.py) | Written from the specification only, before product work |

Note for the gate: the external step's require reads `claimed_stage in [1, "1"]` because the harness
copies its `--stage` argument into `claimed_stage`, and its type (number or text) is not documented.
Either way it requires that exactly stage 1 is claimed.
