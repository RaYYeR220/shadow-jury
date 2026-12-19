[VERDICT] stage=<n> sha=<sha> result=PASS|FAIL

# Verdict <k>: stage <n>

- Candidate: <full sha>
- Gate: `python factory/tools/accept_check.py --sha <sha> --stage <n> ...`, exit <code>
- Gate output: `evidence/stage-<n>/verdicts/verdict-<k>.json`
- Seal: version <v>, digest <digest>, first sealed at <commit> before the first product commit <commit>

## Gate steps
| step | kind | result | duration | detail |
|------|------|--------|----------|--------|
| <name> | build / suite / regression / external / objective / ui | <pass/fail/skipped> | <s> | <counts or threshold> |

## Jury
- Sealed suite: passed <n>, failed <n>
- Fault calibration (faultproxy): applied <n>, caught <n>
- Objective (sealed scenarios): n <n>, broken <n>, mean clamped gain <x>, slowest <s> s (limit <s> s)
- External acceptance: claimed stage <n>; failures: <n> (as requirement findings below, never as test names)

## Findings
- F-<n>
  - requirement: R<stage>.<n>: "<quoted text>"
  - request: <exact request or action>
  - expected: <what the requirement says>
  - actual: <what the candidate did>
  - reproduce: `<command>`

## Result
result=<PASS|FAIL>: <one sentence why>
