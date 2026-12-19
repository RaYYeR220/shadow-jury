# Requirement ledger: stage 3

Specification: C:/ws/kickoff/challenges/toy/spec/stage-3.md (sha256 788291436654bb4486dd8d9e2d9d0730e5fef7c1dd51f5909725b4f55535562b)
Carry: 7a2d197c1fb6a646ac7ba24f65813dd34439fac3 (stage-3/ = accepted stage-2/ at f781118)
File: `evidence/stage-3/ledger.md` (owned by the Lead)

Stage-1 (R1.1–R1.23) and stage-2 (R2.1–R2.14) requirements apply unchanged to `stage-3/` through R3.1.

| id | quoted requirement | observable behaviour | error order | acceptance criterion | jury map | ruling |
|----|--------------------|----------------------|-------------|----------------------|----------|--------|
| R3.1 | "No new endpoints and no new page elements. Stages 1 and 2 must still pass, unchanged." | Same four endpoints, same page with the same two testids; stage-1 and stage-2 acceptance pass on the stage-3 image | n/a | stage-1 (28) and stage-2 (19) sealed suites pass against stage-3; no new routes, no new testids | yes | R-8 |
| R3.2 | "the same API is now called by many clients at the same moment, and every call has to count." | Every concurrent increment is applied exactly once | n/a | N simultaneous increments raise the counter by exactly N | yes | R-8 |
| R3.3 | "When 20 clients increment together, all 20 requests must return 200 and the counter must increase by exactly 20." | 20 barrier-released clients on separate connections: 20 x 200; final read = seed + 20 | n/a | from seed s, 20 simultaneous increments -> 20 x 200, GET /counter = s+20 | yes | - |
| R3.4 | "Each response returns the value immediately after its own increment: starting at 7, the responses contain each integer from 8 through 27 exactly once, in any arrival order." | Returned values are a permutation of s+1..s+20 | n/a | sorted(returned values) == [s+1..s+20] | yes | - |
| R3.5 | "No transport errors or 5xx responses are allowed." | No connection refused/reset/timeout, no 5xx under the burst | transport error or 5xx fails the burst regardless of values | across all bursts: 0 transport errors, 0 status >= 500 (and in fact every status == 200) | yes | R-8 |
| R3.6 | "The burst is repeated three times, from both zero and a nonzero seed." | Repeated bursts from seed 0 and seed > 0 all hold R3.3–R3.5, with reset between | n/a | reset 0 -> 3 bursts; reset s>0 -> 3 bursts; each burst a permutation of the next 20 values; also seed 1,000,000, back-to-back bursts without reset, a burst right after start (1..20), a 50-client burst (jury) | yes | - |
| R3.7 | "Reading the value, adding one, and storing it is one operation, not three. Protect it with a lock or use an atomic database update." | Read-modify-write is atomic | n/a | code review: increment under a single lock (or atomic update); stress: 0 duplicates over >= 1000 concurrent increments | yes | R-8 |
| R3.8 | "Two requests that read the same number and write the same number have lost an increment, and the final read will show it." | Final read after a burst equals seed + count | n/a | GET /counter after every burst == seed + 20 x bursts-so-far | yes | - |
| R3.9 | (carried) "Limits: 2 CPUs, 3 GiB memory, 5 seconds per request (10 for reset)." | Burst requests each answer < 5 s under the limits, including over Docker Desktop port forwarding | n/a | max latency per burst request < 5 s at --cpus 2 --memory 3g | yes | R-8 |
