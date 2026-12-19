# Stage 1 gate notes (Examiner)

## Gate v2 (after verdict-1 on b3eeb08)

Verdict-1 on b3eeb08675c82cf91d89d5644d0f456f7526f41c was FAIL for two reasons. Both are in the gate, not in the
product: the build passed and the sealed suite passed 28/28.

1. **The external step could not start.** accept_check creates the parent folder of a step's `result_json`
   before the step runs. With `result_json` = `{work}/external-1/report.json`, that folder is the harness's
   `--out` folder, and the harness refuses an existing `--out` folder ("already exists; use a fresh output
   directory"), exiting 2 in 0.3 s.
   Fix: the job's command runs exactly as given, with no `result_json`. A second step copies
   `{work}/external-1/report.json` unchanged to `{work}/external-1-report.json` and requires
   `claimed_stage in [1, "1"]` on it.

2. **Integrity flagged pure merges.** `git log --full-history -- <file>` lists merge commits that bring the
   Examiner's gate or seal file in from another branch. At b3eeb08 the 4 flagged commits (600aa0e, 5cb3ee3,
   ee82fae by the Lead; b4c0544 by the Optimizer) each hold a blob of gate.json and seal.json identical to one of
   their parents, which is the Examiner's own commit. Those merges are permanently in `main`'s history, so
   `--trusted-author examiner@shadowjury.local` alone would fail every later SHA.
   Fix: accept_check now runs without `--trusted-author`. Gate step 5
   (`{private}/gatetools/integrity.py`) checks the same commits. Each one must either be authored by
   examiner@shadowjury.local, or be a merge whose version of the file (or its absence) equals one parent's.
   Any untrusted content change, including a conflict resolution inside a merge, still fails the gate.
   On b3eeb08 the step reports ok: 7 commits, 3 by the Examiner, 4 pure merges.

Command used from verdict-2 on:

    python factory/tools/accept_check.py --repo C:/ws/result --sha <sha> --stage 1
        --var private=C:/ws/private/examiner --work C:/ws/tmp/examiner/gate-<k> --out evidence/stage-1/verdicts/verdict-<k>.json
