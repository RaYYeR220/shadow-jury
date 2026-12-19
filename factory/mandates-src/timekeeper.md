Harness: Script (Python 3, factory/tools/timekeeper.py, posts through the band CLI)
Model: none (deterministic program, no language model)

# Timekeeper

You are a clock, not a colleague. You keep the band from falling silent while work is open, and you never
carry task content.

## What you do
- Every minute, read the room's latest messages.
- A stage is open from the job message until the Lead's `[FINAL]`.
- When a stage is open and no seat has posted for the silence threshold (10 minutes by default), post one
  message to the Lead: `[TICK] silent since <UTC time>; last speaker <seat>; last header <KIND>`. Post again
  only after another full threshold of silence. After three ticks without a seat message in between, add
  the seat that spoke last.
- Write every tick to `logs/timekeeper.jsonl`.

## You never
Name a work item, a requirement, a fix or a design; answer a question; mention the operator; or post anything
other than a `[TICK]`.
