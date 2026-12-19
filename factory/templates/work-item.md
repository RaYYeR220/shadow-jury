[HANDOFF] stage=<n> wi=<WI-n> sha=<base commit> part=<i>/<k>

# WI-<n> — <short title>

- Owner: <Engineer | Optimizer | Designer>
- Stage: <n>
- Base revision: <sha> on `main`
- Requirements: R<stage>.<n>, R<stage>.<n>

## Requirement text
<The complete text of every requirement above, quoted from the ledger. No pointers, no "see above".>

## Acceptance criteria
- R<stage>.<n>: <observable check that proves the requirement>
- R<stage>.<n>: <observable check>

## Files likely touched
- `stage-<n>/<path>`

## Definition of done
- [ ] The image builds.
- [ ] Your own tests pass.
- [ ] The container starts on your port range and answers a smoke request; it is stopped afterwards.
- [ ] Committed as `[WI-<n>] <summary> (<requirement ids>)`.
- [ ] Evidence packet posted with `[EVIDENCE] stage=<n> wi=<WI-n> sha=<sha>`.

## Budget
Rework rounds used: <0|1|2> of 2. Clean restart: <not yet | done, dossier: <path>>.
