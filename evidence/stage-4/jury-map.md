# Stage 4 jury map (toy: increment by a chosen amount)

Spec: `C:/ws/kickoff/challenges/toy/spec/stage-4.md`. Ruling R-9: `evidence/stage-4/rulings.md` (at c84cbd1).
Suite sealed in `evidence/stage-4/seal.json` (private dir `{private}/stage-4`, published to `evidence/stage-4/jury/`
after PASS). Every by_suite test runs from the host (`[host]`) and from a `python:3.12-slim` container on the
candidate's Docker network (`[docker-network]`).

| Jury id | Quote | Sealed tests |
|---|---|---|
| J4.01 | "`{"by": 5}` from 7 → `200 {"value":12}` Adds 5" | J4_01_by_5_from_7_returns_12 |
| J4.02 | "absent, `{}`, or `{"by": 1}` → `200 {"value":8}` Adds 1, exactly as before" / "A request with no body, or with `{}`, still means 1" | J4_02_absent_empty_object_and_by_1_add_exactly_1, J4_17 (R-9) |
| J4.03 | "`{"by": 0}`, `{"by": -1}`, `{"by": "5"}` → `400`, any body; None — the value does not move" / "Zero, a negative number, a string and a fraction are all rejected with `400` and change nothing" | J4_03_invalid_by_rejected_with_400_value_unchanged (0, -1, -100, "5", "abc", "", 1.5, 0.5) |
| J4.04 | "the next request works normally" | J4_04_next_request_works_normally_after_a_rejection, J4_19 (same keep-alive connection, R-9) |
| J4.05 | "`by` is an integer of 1 or more." | J4_05_each_response_is_the_value_after_its_own_amount, J4_06_large_amounts, J4_16 and J4_20 (R-9) |
| J4.06 | "nothing may be lost when 20 clients increment together. It now covers amounts" / "Twenty clients sending `by` of 1 through 20 move the counter by exactly 210, and no two of them may be told the same value." | J4_07 (from 7, ×3), J4_08 (from 0 ×3 and from 1,000,000), J4_09 (back-to-back), J4_10 (mixed plain and amounts), J4_13 (8 random amount bursts). Each requires distinct values that, sorted, step by each client's own amount. |
| J4.07 | "If the amount is added outside the lock, or read before the lock and written after it, this is where it shows." | the amount bursts above; J4_11_rejections_inside_a_burst_change_nothing |
| J4.08 | "Stages 1, 2 and 3 must still pass" / "The page from stage 2 is unchanged: its button still adds 1." | J4_12_plain_burst_of_20_still_counts_exactly; gate: the three earlier seals re-verified, then the stage-1 (28), stage-2 browser (19) and stage-3 (19) suites run against the stage-4 image |
| J4.09 | stage 1 start at 0, 60 s health, 2 CPUs / 3 GiB, 5 s per request | J4_00, J4_14_first_amount_after_start_counts_from_0, J4_15_stays_up_within_2cpu_3gib; every request ≤ 5 s |
| R-9 | Lead's ruling on the cases the spec leaves open | J4_16 (2.0, 1e3, true, false, null, array, object, invalid JSON, non-UTF-8, non-object bodies → 400, no change), J4_17 (whitespace, `{}`, object without `by`, `{"by":1}` add 1), J4_18 (extra keys and Content-Type ignored), J4_19 (keep-alive), J4_20 (5,000-digit `by`, 2**63) |

Jury check before sealing:
- v1: the correct reference passes 29 of 29. Without validation it fails 6. Reading before the lock fails 12.
- v2: the R-9 reference passes 39 of 39. The v1 reference (non-object body accepted; 5,000-digit `by` refused) fails
  4. Without validation it fails 12.
