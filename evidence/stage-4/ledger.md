# Requirement ledger: stage 4

Specification: C:/ws/kickoff/challenges/toy/spec/stage-4.md (sha256 ef615bf8fae41446faa9e4305d6aa3f0b29296a23325385fc5a619aa366d5a5f)
Carry: 89c4612b46fc21428c58a3f257c72a0c4eb5d49e (stage-4/ = accepted stage-3/ at 85431cc)
File: `evidence/stage-4/ledger.md` (owned by the Lead)

Stage-1 (R1.*), stage-2 (R2.*) and stage-3 (R3.*) requirements apply unchanged to `stage-4/` through R4.1, except where R4.2–R4.9 widen increment. Ruling R-9 supersedes R-2's "increment ignores its body".

| id | quoted requirement | observable behaviour | error order | acceptance criterion | jury map | ruling |
|----|--------------------|----------------------|-------------|----------------------|----------|--------|
| R4.1 | "Stages 1, 2 and 3 must still pass, and that is most of the work." | All earlier behaviour unchanged on the stage-4 image | n/a | stage-1 (28), stage-2 (19), stage-3 (19) sealed suites pass on stage-4 | | - |
| R4.2 | "`POST /counter/increment` accepts an optional `by` in its request body:" | Body `{"by": n}` is honoured | n/a | `{"by":5}` adds 5 | | R-9 |
| R4.3 | "`{"by": 5}` from 7 -> `200 {"value":12}` Adds 5" | 200, value = old + by | n/a | reset 7; `{"by":5}` -> 200 `{"value":12}`; read 12 | | R-9 |
| R4.4 | "absent, `{}`, or `{"by": 1}` -> `200 {"value":8}` Adds 1, exactly as before" | No body / `{}` / by 1 each add 1 | n/a | reset 7; each of the three -> 8 (after reset each time) | | R-9 |
| R4.5 | "`{"by": 0}`, `{"by": -1}`, `{"by": "5"}` -> `400`, any body; None — the value does not move" | 400, counter unchanged | invalid `by` -> 400 before any state change | reset 7; each -> 400; read 7 | | R-9 |
| R4.6 | "`by` is an integer of 1 or more. Zero, a negative number, a string and a fraction are all rejected with `400` and change nothing; the next request works normally." | 0, negatives, strings ("5"), fractions (1.5) -> 400; next valid request succeeds | 400 checked before the lock; nothing written | each invalid -> 400, value unchanged; then `{}` -> +1 | | R-9 |
| R4.7 | "A request with no body, or with `{}`, still means 1, which is why stages 1 to 3 keep behaving identically." | Default amount 1 | n/a | no body (no Content-Type) and `{}` both +1 | | R-9 |
| R4.8 | "The page from stage 2 is unchanged: its button still adds 1." | Page identical; click adds exactly 1 | n/a | stage-2 suite passes; `stage-4/app/static/` identical to stage 3 | | - |
| R4.9 | "nothing may be lost when 20 clients increment together. It now covers amounts, not just counts. Twenty clients sending `by` of 1 through 20 move the counter by exactly 210, and no two of them may be told the same value." | Amount increments are atomic: 20 simultaneous `by` 1..20 -> +210, 20 distinct values, each response = value right after its own add | n/a | from seed s: final s+210; returned values distinct; sorted by value, each v_i - by_i == v_(i-1) (first: s) | | R-9 |
| R4.10 | "If the amount is added outside the lock, or read before the lock and written after it, this is where it shows." | Validation outside the lock; read-add-store with the amount inside one lock | n/a | code review + R4.9 stress with mixed amounts and interleaved invalid requests: 0 lost, 0 duplicates | | R-9 |
