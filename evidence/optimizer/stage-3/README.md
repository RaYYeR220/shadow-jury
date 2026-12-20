# Optimizer, stage 3: the planner with requirements (WI-20)

Product files: `stage-3/app/planner.py`, `stage-3/tests/test_planner.py`.
Interface: R3-10 (`make_plan(..., requires=...)`), with
`requires = {(eco, pkg): {versions.key(eco, text): [((eco, dep), range), ...]}}`, covering every
release, yanked ones included. Rules: R3-4 (rule 3), R3-5 (rule 4 sets), R3-9 and R3-11
(the reference, with the set tie rule).

## The objective, from the spec

The loss is unchanged (§11): the sum over days of the weights of the exposures still open after
each plan. Stage 3 changes which plans are allowed:

- A deployment's upgrades happen together. Afterwards every requirement of an upgraded package
  must hold, and so must every requirement on one (rule 3).
- Some exposures can only close through a *set* of upgrades of one deployment, for example
  `libz` together with its clients. A set takes one slot per plain upgrade or new shared
  version.
- Rule 4 now asks for sets whenever slots remain.

So the decisions that move the loss are still which slots to spend, now including slots spent
on sets that open the way for an expensive closing.

## Control arm (PLANNER=reference)

This is the stage-3 starting policy, literally:

1. Rank the list as in §14. Walk it, adding single upgrades that rule 3 allows. Each one moves
   to the oldest version that closes the exposure and that rule 3 allows.
2. If a walk added anything, walk again.
3. If a walk added nothing, take the first exposure that some set closes. Add the set with the
   fewest upgrades: the first found, by increasing size, in `world_3.World.closing`'s order
   (R3-11). Then walk again.
4. Stop when there is none.

The "first broken requirement" is read in the deployment's package order, then the release's
requirement order, as `World.broken` reads it.

Speed, with the same decisions: an exposure no single upgrade or set closes stays unclosable
until its deployment's upgrades change. Upgrades elsewhere can never make a set cheaper than the
slots they took. So failed rows are remembered per deployment stamp.

## Candidate (PLANNER=candidate, the default)

This is the stage-2 slot greedy (value of a version over 7 days × gap^0.2, preference over
30 days, shared slots summed over the deployments they move, free riders, rule-4 fill, spare
slots), with these changes:

- **Rule-3-aware options.** Where a requirement can bind a package on a deployment, a version is
  an option only if rule 3 allows it alone. When a slot is taken, each member is checked again
  against the deployment's other upgrades; a member that would break a requirement does not move.
- **Sets in the greedy (the stage-3 idea).** Some closing versions are blocked alone, and some
  of them are worth more than every allowed version. For the best two of those versions, a
  bounded breadth-first search (at most 400 sets visited) finds the smallest set that rule 3
  allows. The set competes in the same heap as the slots, valued by:
  - the weight that all its upgrades remove (each member valued like an option),
  - divided by the slots it takes now.

  A chosen set is locked: later slots never replace its members. Its new shared versions
  become free slots for other deployments.
- **Rule 4.** While slots remain, the single fill and then the reference's walks, set step
  included, run before and after the spare slots. So the plan is complete whenever it takes
  fewer than `slots`.

## Bake-off

Run with `bench/lab3.py`: world_3 quarters, played in process against the product planner,
with 0 broken.

The two candidate ideas are:
- **v1** (9a3536c): singles only in the greedy; sets only to satisfy rule 4.
- **sets** (fb41462): sets weighed per slot in the greedy.

Earlier exploratory runs (seeds 1-4 and 301-303):

| family | seeds | v1 | sets |
|---|---|---:|---:|
| small | 1-3 | 29.1 | 57.3 |
| default | 301-303 | 25.1 | 53.0 |
| shared | 301-303 | 22.6 | 66.7 |
| staggered | 301-303 | 18.9 | 66.7 |

Bake-off with fresh seeds (small 401-406; default, shared and staggered 411-413; large,
large-shared and large-staggered 421). Rows are in `bench/rows/bake1/`, and the summaries are
`summary-v1.json` and `summary-sets.json` (`paired.py compare`):

| metric | v1 | sets |
|---|---:|---:|
| n / broken | 18 / 0 | 18 / 0 |
| score_mean | 26.02 | **59.59** |
| score_min | 13.90 | 30.80 |
| wins / ties / losses | 18/0/0 | 18/0/0 |
| score[small] | 26.72 | 44.78 |
| score[default] | 36.03 | 62.67 |
| score[shared] | 24.07 | 71.13 |
| score[staggered] | 21.83 | 71.40 |
| score[large] | 31.30 | 69.30 |
| score[large-shared] | 17.10 | 57.20 |
| score[large-staggered] | 13.90 | 61.80 |

`slowest_s_max` in the rows (0.60 s for sets) includes garbage-collection pauses of the lab
process, which holds the whole world in one heap and does not freeze it. The table under
"Decision time" measures the plans alone.

**Why sets wins.** Under rule 3, the most valuable closing versions are often blocked alone:
a client pins the old library, or the new release needs a newer dependency. v1 only reaches
them when slots are left over, and slots are almost always binding. The sets arm pays two or
three slots for them when the weight removed per slot beats the next single.

**Where it loses least / could lose.** A set is valued on what it closes now. It ignores
versions it may open later and the requirements it adds for future days.

## Decision time

Measured with `bench/time3.py`, which times both policies on every plan's state during a play.
Garbage collection is kept out of the timed call; the service freezes its heap with `gc.freeze()`.

Each family below is one quarter of 180 plans.

| family, seed | policy | median | p95 | max |
|---|---|---:|---:|---:|
| large 1 | candidate | 34 ms | 58 ms | 78 ms |
| large 1 | reference | 23 ms | 35 ms | 50 ms |
| large-shared 421 | candidate | 51 ms | 149 ms | 216 ms |
| large-shared 421 | reference | 18 ms | 39 ms | 68 ms |
| large-staggered 421 | candidate | 59 ms | 116 ms | 187 ms |
| large-staggered 421 | reference | 19 ms | 31 ms | 42 ms |

The candidate's slowest plans spend most of their time in the bounded set searches (about
500 searches of at most 400 sets each).

## Commands

    python evidence/optimizer/stage-3/bench/lab3.py --seeds 411-413 --family shared \
        --policies reference v1=app.planner:candidate:SETS=0 sets=app.planner:candidate \
        --out evidence/optimizer/stage-3/bench/rows/bake1
    python factory/tools/paired.py summarize --rows evidence/optimizer/stage-3/bench/rows/bake1/sets-*.jsonl \
        --out evidence/optimizer/stage-3/bench/rows/bake1/summary-sets.json
    python evidence/optimizer/stage-3/bench/time3.py --family large --seed 1 --no-gc
