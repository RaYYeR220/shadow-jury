# ADR-3 — Exposure service core, stage 3

Status: accepted (WI-19; rulings R3-1..R3-11). It extends ADR-1 and ADR-2; everything there stands unless changed below. Requirement refs
are to `C:/ws/kickoff/challenges/exposure/spec/stage-3.md`.

## Decision summary

| Concern | Decision |
|---|---|
| Requirements | Kept on the release: `releases[(eco, pkg)]` rows gain `requires` as given (texts) plus range keys in memory. Looked up by the running version's key (the same version, R2-2) |
| `via` | Computed per deployment when a scan changes what it runs, stored on each open exposure with its `version`. A release never changes the via of a running version: scans only report released versions, and a version is released once |
| History | Every exposure is an interval: `opened_day`, `closed_day` (None while open) and a list of `[day, version, via]` changes. Deployments keep their day-stamped scans and changes (already journaled) plus the reset values. A finished day's summary is computed once when the first request of a later day arrives and kept |
| `as_of` | Exposures: per deployment, the intervals alive at the end of the day (`opened_day <= D` and not `closed_day <= D`), version and via from the last change `<= D`, flags from `as_of`. Summary: the kept summary of that day; a day with no requests is computed from the intervals once and cached. Deployment: reset values, last change `<= D`, last scan `<= D` |
| Range of `as_of` | `history_from <= as_of <= highest_day`; `history_from` is 0 after a reset, the document's highest day after a stage-2 import, and travels with a stage-3 export |
| Plans | The guard checks the new rule 3 per deployment (every requirement of or on an upgraded package holds after its upgrades are carried out together) and tops up rule 4 with a bounded exact search for a set of one deployment's upgrades, as the starting policy describes |
| State format | Version 3. Readers for versions 1 and 2 (exports, snapshots, journals): releases require nothing, exposures get `via` from requirements (none: every package is top-level), no history before the document's highest day. A start on an earlier stage's data directory replays its journal, then starts history at the highest day, exactly as an import of that service's export would |

## Reading the past without slowing the present

A past day never changes once a later day is accepted (stale_time), so everything about it is computed at most
once. Reads at a past day touch only the intervals of the deployments they list. Fifty concurrent summaries of
fifty different days cost fifty dictionary look-ups.

## The guard at stage 3

The planner's upgrades are grouped by deployment. A deployment keeps all of them only if each is allowed on its
own (window, freeze, runs the package, released and not yanked, newer, once per package), together they break
no requirement of or on a moved package, and they fit in the slots; otherwise all of them go, with a log line.
Keeping a part could break what the rest relied on, so the guard never splits a set.

The rule-4 top-up follows the starting policy: walk the candidate exposures (heaviest first) adding the oldest
closing release that fits and that rule 3 allows; walk again while a walk adds something; when a walk adds
nothing, add the smallest set of one deployment's upgrades that closes the first exposure such a set closes,
then walk again. The set search is breadth-first over mends (move the required package into range, or move the
holder to a newer release, each package once, never one the plan already moves), pruned by slots, so it is
exact and returns a smallest set. A cap of 20,000 sets per search guards against a pathological catalogue and
logs when it is hit.

Cost at full volume is bounded in four ways:
- the rule-3 check only looks at requirements of and on the packages being added, through a per-plan index
  of who requires what on each touched deployment (the plan's earlier moves already pass it);
- the walks are a worklist: an addition names the candidates it may change (same deployment, or a target that
  just joined a shared slot), and only those are looked at again, in list order. This gives the same result
  as full re-walks;
- a search that found no set without leaving one out for slots proves that none exists for those targets or
  any subset of them while the deployment's moves stay the same, so such searches are not repeated;
- closing releases are computed once per (advisory, running version).

With 12-40 slots (what the instruments ask) a plan's guard costs 0.03-0.1 s in process at full volume. With
hundreds of slots the exhaustive searches grow, so the top-up starts no search after 0.35 s from the plan's
start (R3-10: "as far as the 1 s limit allows") and logs that it stopped; only plans with about 1,000 slots
on the largest states reach it.

Past exposure pages bisect each deployment's intervals (kept in opening order) by opening day, so an early
day costs no more than a late one.
