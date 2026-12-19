# Stage 3 jury map (toy: no lost increments)

Spec: `C:/ws/kickoff/challenges/toy/spec/stage-3.md`. Suite sealed in `evidence/stage-3/seal.json` (private dir
`{private}/stage-3`, published to `evidence/stage-3/jury/` after PASS).

A burst opens one connection per client, holds them all on a barrier, and then sends every request at the same
moment. Each test runs twice: from the host through the published port (`[host]`), and from a `python:3.12-slim`
container on the candidate's own Docker network (`[docker-network]`). Host port forwarding therefore cannot cause
a failure or hide one. Increment bodies rotate through: empty; `{}` with JSON content type; empty with JSON
content type.

| Jury id | Quote | Sealed tests |
|---|---|---|
| J3.01 | "When 20 clients increment together, all 20 requests must return 200 and the counter must increase by exactly 20." | every burst test: all 200, final read = seed + 20 |
| J3.02 | "Each response returns the value immediately after its own increment: starting at 7, the responses contain each integer from 8 through 27 exactly once, in any arrival order." | J3_01_burst_of_20_from_seed_7_repeated_3_times; every burst checks the sorted values equal seed+1..seed+n |
| J3.03 | "No transport errors or 5xx responses are allowed." | every burst: any transport error or non-200 fails; 5 s per request |
| J3.04 | "The burst is repeated three times, from both zero and a nonzero seed." | J3_01 (7, ×3), J3_02 (0, ×3), J3_03 (1,000,000 and two drawn seeds), J3_04 (three back-to-back bursts without reset), J3_07 (10 bursts, mixed seeds) |
| J3.05 | "Reading the value, adding one, and storing it is one operation, not three." / "Two requests that read the same number and write the same number have lost an increment, and the final read will show it." | J3_06_burst_with_concurrent_reads (reads during a burst stay within seed..seed+20), J3_08_larger_burst_of_50_every_call_counts, all final reads |
| J3.06 | "Stages 1 and 2 must still pass, unchanged." | gate: both seals re-verified, then the stage-1 suite (28) and the stage-2 browser suite (19) run against the stage-3 image |
| J3.07 | stage 1 "The counter starts at 0 when the service starts." + "Reset is synchronous" under bursts | J3_09_first_burst_after_start_counts_from_0, J3_05_burst_right_after_reset_sees_the_seed |
| J3.08 | stage 1 "Limits: 2 CPUs, 3 GiB memory, 5 seconds per request" | both runs use --cpus 2 --memory 3g; J3_10_stays_up_within_2cpu_3gib_through_bursts; every request ≤ 5 s |

"No new endpoints and no new page elements": nothing in this stage needs one. The stage-1 and stage-2 regressions
check that the existing ones are unchanged.

Jury check before sealing:
- Private reference with a lock: 19 of 19.
- Private reference that reads, sleeps 2 ms and writes: 17 of 19 tests fail, both from the host and from the
  Docker network. They report duplicate and missing values. The two that pass are the start and stays-up checks.
