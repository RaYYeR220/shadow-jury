# Rulings: stage 3

Decided by: the Lead. Rulings bind every seat for the rest of the run. R-1..R-13 and R2-1..R2-9 continue; their paths are now `stage-3/`.

## R3-1: The `requires` field
- Requirements: R3.2–R3.7
- **Absent field.** Absent means `[]`.
- **Invalid lists.** Each of these is `422 validation_failed`, with nothing stored:
  - `null`, or any value that is not a list;
  - a list of more than 10 entries.
- **Entries.** Each entry must be an object with exactly the keys `package` and `range`. Any other key, including `ecosystem`, is 422; this matches how the other bodies treat unknown fields.
  - `package` follows the stage-1 name pattern.
  - `range` is validated as an advisory range (R-3: both keys are required) in the release's ecosystem.
- **Package rules.** Naming the release's own package is 422, and so is naming the same package twice.
- **Release record.** The record echoes `requires` in the order given, with each range's texts as given.
- **Replays and conflicts.** An idempotent replay is byte-exact. A second release of the same version is `409 already_released`, whatever `requires` it carries.
- **Rejected:** sorting the list (it is not literal), and ignoring unknown keys (it hides client mistakes).

## R3-2: Which release's requirements apply
- Requirements: R3.8
- **Which release.** The release whose version equals the running text under `versions.key` (R2-2), whether or not it is yanked. A scan only ever names released versions, so such a release always exists.
- **Required package not run.** If the deployment does not run the required package, the requirement does not hold.
- **Ecosystem.** Requirements stay inside the release's ecosystem.

## R3-3: `via`
- Requirements: R3.9, R3.10
- **Graph.** There is an edge A→B when the release A runs lists B and the deployment runs B. Whether the requirement holds does not matter.
- **Top-level.** A package is top-level when it has no incoming edge.
- **Value.** `via` is the set of top-level names that reach the exposure's package, including itself, sorted as strings. With no top-level package (for example a cycle), it is `[]`.
- **Recomputed** after every scan of the deployment, and after any release that changes what a running version requires. Releases are immutable, so in practice only scans change it.

## R3-4: Rule 3 with requirements
- Requirements: R3.11, R3.12
- **Running set after the plan.** Start from the running set; for each of the deployment's upgrades in the plan, replace that package's version.
- **Requirements of an upgraded package.** Each must hold.
- **Requirements on an upgraded package.** For every running package, each of its requirements that names an upgraded package must hold, using the versions after the plan.
- **Requirements not checked.** Those that neither belong to nor name an upgraded package, even if they are broken now.
- **Stage-1/2 parts of rule 3 still apply:** the window, packages the deployment runs, a newer released and unyanked version, the freeze, at most one upgrade per deployment and package, and slots.

## R3-5: Rule 4, sets of upgrades
- Requirements: R3.13
- **What counts as a set:** upgrades of one deployment, for packages the plan does not yet upgrade on it, each allowed by the per-upgrade parts of rule 3. Together with that deployment's upgrades already in the plan, they must pass R3-4.
- **Slots.** The whole plan plus the set must still fit in `slots`, counted under R2-4/R2-5 (joining an existing shared slot costs 0).
- **Closing.** The set closes an open exposure when one of its upgrades moves the exposure's package outside every range of that advisory.
- **Completeness.** A plan is complete when no such set exists.
- **The instrument agrees.** `world_3.World.closing` decides this in the same way: it repairs a broken requirement by moving the required package into range or moving the requiring package to any newer release.

## R3-6: The `as_of` parameter
- Requirements: R3.14, R3.19, R3.21
- **Parsing.** Exactly like `limit`: a single, non-empty decimal integer with no sign, no leading zero (except `0`) and no spaces. Then it must satisfy 0 ≤ as_of ≤ highest accepted day, and as_of ≥ the import floor (R3-8). Anything else is `422 validation_failed`.
- **Order on GET /exposures:** limit, after, as_of, then the other query checks, then the deployment_id 404 (R-7).
- **GET /deployments/{id}:** a bad path id or an unknown deployment is 404 before the as_of 422 (R1.30: path ids before the query).
- **Permissions** are unchanged, and the team scope applies.

## R3-7: Meaning of the past
- Requirements: R3.15–R3.19
- **State.** The state is the result of every accepted state-changing request whose `day` ≤ as_of, in acceptance order. Refused requests never count.
- **Exposure rows.** Rows as of D carry everything a current row carries, with `version` and `via` as of the end of D, `exploited` = (exploited_day ≠ null and exploited_day ≤ D), and `overdue` = D > fix_by. `fix_by` never changes (rule 5).
- **Summary.** Its `risk` uses the §11 weights for day D.
- **Releases** published after D do not change the requirements of versions run on D. Releases are immutable, so they never do.
- **History survives** restart (journal and snapshot), the stage-3 export and its import, and the 1 s limit at full volume.
- **Reset** starts the quarter over, with history.

## R3-8: Importing older documents
- Requirements: R3.20, R3.21
- **Documents accepted:** stage-1, stage-2 and stage-3 exports. A stage-1 or stage-2 document has every release requiring `[]`, keeps every package's ecosystem (a stage-1 document is `plain`), and replays its responses byte for byte, as given. As in R2-7, stage-1 responses come back in stage-1 field order and stage-2 responses exactly as stored.
- **The as_of floor** after importing a stage-1 or stage-2 document is the highest `day` the document records. Below the floor is 422. Applying it to stage-1 documents as well is the safe reading, because such a document holds no history either.
- **A stage-3 export** carries the full history, so it has no floor beyond what it recorded itself.

## R3-9: Reference policy (the control arm)
- Requirements: R3.22
- **List.** As in §14: open exposures on deployments in a window and not frozen, which some newer unyanked released version would close. Rank by weight on the plan's day, highest first; ties go to the lower deployment_id, then the lower advisory_id.
- **Walk.** For each entry, add one upgrade if the plan has none yet for that deployment and package, it fits, and rule 3 (R3-4) allows it. The target is the oldest newer unyanked version that lies outside every range of the advisory and that rule 3 allows. An entry with no such version is passed over. If the walk added anything, walk again.
- **When a walk adds nothing:**
  - Find the first entry that some R3-5 set closes.
  - Add a set with the fewest upgrades.
  - Ties between equal-size sets: fewest slots, then the oldest versions, compared package by package in package order.
  - Then walk again.
- **Stop** when no entry has a set, or the slots are used up.
- **Owner and use.** The Optimizer implements it, and it must be literal: it is the control arm.

## R3-10: Planner inputs (extends R2-9)
- Requirements: R3.12, R3.13, R3.22
- **New argument.** `make_plan` gains `requires = {(eco, pkg): {versions.key(eco, text): [((eco, dep_pkg), range), ...]}}`.
  - It covers every release, yanked ones included.
  - A release with no requirements may be omitted.
  - `range` is `{"introduced": text|None, "fixed": text|None}` as released.
  - It is live and read-only, like the other inputs.
- **The core guard** (Engineer, planning.py) re-checks rule 3 (R3-4) on every plan and drops a breaking deployment's whole set. It tops up for rule 4 as far as the 1 s limit allows.
- **Limits.** Plans, as_of reads and the guard keep within R1/R2's time limits at full volume.

## R3-11: Amendments after the seats' interface proposals (bind everyone; supersede the parts of R3-6 and R3-9 they name)
- **as_of text (amends R3-6).** "Exactly like `limit`" wins over the leading-zero clause. `as_of` must be given once and match `[0-9]{1,9}`, so `07` means 7. Anything else is 422: `-1`, `+3`, ` 3`, `1.0`, `1e3`, an empty value, a repeat, or 10 digits. Then the bounds apply (core). Reason: "a day, an integer". `07` names the integer 7, and treating it like `limit` is the least surprising for a client. Rejected: refusing leading zeros only for as_of.
- **Other query parameters on GET /summary and GET /deployments/{id}** stay ignored, as in stages 1–2. Only `as_of` is validated there. Reason: don't change accepted behaviour the spec doesn't touch. Rejected: 422 for unknown parameters.
- **Order on GET /deployments/{id}.** 404 for the path, then the as_of parse 422, then the as_of bounds 422.
- **`"requires": null`.** 422, as already ruled in R3-1.
- **Reference set tie (amends R3-9; the Optimizer's proposal is adopted).** Among the sets with the fewest upgrades, take the first one found in this order:
  - the exposure's package at each closing version, oldest first;
  - then mend the first broken requirement by moving the required package into the range (versions oldest first), or else by moving the package that holds the requirement to a newer release (oldest first);
  - each package at most once.
  - This is the search order of `world_3.World.closing`, run by increasing set size. Rejected: fewest slots first, which the instrument does not use.
- **Guard (confirms R3-10, the Engineer's design).** The guard checks rule 3 per deployment on its upgrades as a set, and drops and logs a failing deployment's whole set. It still tops up rule 4 with the reference walk and set search, so a planner can make a plan worse but never invalid. It measures the cost of the top-up at full volume.
