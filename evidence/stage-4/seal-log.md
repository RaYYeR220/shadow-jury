# Stage 4 seal log

| Version | Date (UTC) | Change | Reason |
|---|---|---|---|
| 1 | 2026-12-19 | Initial sealed suite: by_suite.py (13 tests, run from host and Docker network) + run_gate.py (J4_00, J4_14, J4_15) | Written from the specification only, before stage-4 product work |
| 2 | 2026-12-19 | Added J4_16–J4_20 for ruling R-9 (evidence/stage-4/rulings.md at c84cbd1): non-integer `by` (2.0, 1e3, true, false, null, array, object), invalid JSON, non-UTF-8 and non-object bodies are 400 and change nothing; whitespace, `{}`, objects without `by` and `{"by":1}` add 1; extra keys ignored; Content-Type ignored; the next request works on the same keep-alive connection unless the server announced `Connection: close`; `by` has no upper bound (5,000 digits, 2**63). The client lifts Python's int-digit limit for that. Nothing changed or removed. | The Lead's ruling decides cases the spec leaves open; each is consistent with "`by` is an integer of 1 or more" |
