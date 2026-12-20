# Stage 2: can the jury convict? (faultproxy)

- **Target:** candidate 1, the image built from `0beef3e8858af1061d0561778be3eaf2c9205da2`. It ran on 127.0.0.1:18412 under `--cpus 2 --memory 3g`. Candidate 2 has a byte-identical product.
- **Plan:** `python factory/tools/faultproxy.py plan --seed 5151 --count 24`, which gives 24 mutants across 10 families. Mutants triggered only by PUT, PATCH or DELETE cannot fire against this API and were not run: 2, 4, 5, 8, 10, 12, 14, 19, 21, 22, 23 and 24.
- **Suite command:** the sealed stage-2 tests (`suite/test_s2_stage2.py`) against the proxy URL, with `-x`, through the private wrapper `fp2_suite.py`.
- **Run:** `faultproxy.py run --upstream http://127.0.0.1:18412 --mutants 1,3,6,7,9,11,13,15,16,17,18,20 --suite-timeout 300`, inside `bg.py run --lock heavy`. The control run passed. 9 mutants were applied and 8 were killed (kill rate 0.889).

| Mutant | Family | Trigger | Applied | Result |
|---|---|---|---|---|
| 1 | bool_flip | 1st object | yes | killed |
| 3 | drop_key | 2nd POST | yes | killed |
| 7 | status_4xx_to_4xx | 3rd 4xx | yes | killed |
| 9 | status_2xx_to_4xx | 1st GET 2xx | yes | killed |
| 15 | status_4xx_to_4xx | 1st GET 4xx | yes | killed |
| 16 | status_2xx_to_4xx | every POST 2xx | yes | killed |
| 17 | string_swap | every 4xx | yes | killed |
| 18 | status_2xx_to_2xx | 1st POST 2xx | yes | killed |
| 20 | array_truncate | 1st GET 2xx with an array | yes | **survived**: the first such GET is `GET /advisories/{id}` of a heron advisory, and the test read only its `ecosystem` |
| 6, 11, 13 | int_shift, drop_key, array_reverse | 4xx-only triggers with no target to change | no | not counted |

The gap from mutant 20 is closed in the next seal version: a new test requires `GET /advisories/{id}` to answer the
whole record, `ecosystem`, ranges as published and all other fields, equal to the record created by the POST.

Note on timing: stage 2 closed on 191b9c0 with seal v4, and the published jury is that seal. The new
`GET /advisories/{id}` whole-record test therefore goes into the stage-3 suite, which carries this one, so the
mutant-20 gap is closed from stage 3 on.
