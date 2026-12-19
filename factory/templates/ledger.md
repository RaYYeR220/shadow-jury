[PLAN] stage=<n> part=<i>/<k>

# Requirement ledger: stage <n>

Specification: <absolute path> @ <revision>
File: `evidence/stage-<n>/ledger.md` (owned by the Lead)

| id | quoted requirement | observable behaviour | error order | acceptance criterion | jury map | ruling |
|----|--------------------|----------------------|-------------|----------------------|----------|--------|
| R<stage>.<n> | "<exact sentence from the specification>" | <what a client can observe> | <which error wins when several rules apply, or "n/a"> | <a check that passes only if the behaviour holds> | <yes if the Examiner's jury map lists it, "added" if it came from the map> | <R-n, or "-"> |

Rules:
- One row per sentence that constrains behaviour, including stated limits (time, concurrency, volume, restarts,
  resources). Quote it exactly; never paraphrase in the second column.
- Ids are stable for the run: `R<stage>.<n>`, numbered in reading order. Never reuse a retired id.
- The Lead writes the ledger from the specification alone; the Examiner's jury map is written blind to it. A
  sentence only the jury map has is added with "added" in the jury-map column: those are where requirements
  hide.
