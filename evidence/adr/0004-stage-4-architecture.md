# ADR 0004 — Stage 4: exposures over time, late scans, what was known, accepted risk

Status: accepted for WI-23 (Engineer), stage 4; rulings R4-1..R4-13. Builds on ADR 0001–0003; runtime, storage, journal,
group commit and the plan worker thread are unchanged.

## Context

Stage 4 restates rule 2, §9 and rule 5 *by moment*: requests are ordered by `day`, then by the
order the service accepted them. A deployment runs what its last scan up to a moment reported;
an advisory has the ranges and severity of its last amendment up to a moment and covers nothing
after its withdrawal. A scan may be dated up to 14 days before the highest accepted day, which
rewrites the days it covers. Reads may ask for a past day as the service knew it at the end of
a later day (`known`). Exposures may be accepted until a day. Fix-by days follow the
advisory's severity on the day read.

## Decisions

1. **Moments.** A persistent counter `order` numbers every scan, publication, amendment and
   withdrawal. A moment is `(day, order)`. Scans of a deployment are kept sorted by moment.
   Each advisory keeps its revisions `[(day, order, bounds, severity, ranges)]` and its
   withdrawal moment.

2. **One judge for all moments.** `State._judge(d, a, day, at)` applies rule 2 for one
   deployment and advisory at one moment: open (opened_day = the moment's day), change (a
   change replaces one made earlier the same day; an unchanged one is not repeated) or close.
   A scan moment judges every advisory of what the deployment now runs plus every exposure it
   holds; an advisory moment judges that advisory on every deployment running its package.

3. **Current moments apply as they come; a late scan rebuilds one deployment.** Anything dated
   at or after the highest accepted day is the latest moment, so it is judged directly. A late
   scan takes the deployment's intervals as they stood at the end of the scan's day (intervals
   alive then are copied and reopened, later ones dropped, closed ones kept), sets what it ran
   then (its last earlier scan), and replays the late scan and every later moment of the
   deployment (its later scans, and the revisions and withdrawals dated later of every advisory
   of any package it ran) in moment order. Cost: one deployment, at most 14 days of moments.

4. **What was known.** Before a rebuild, the deployment's interval list is kept unchanged with
   the day the late scan was received (`superseded`; received = the highest accepted day when
   it was accepted). "As known at the end of day K" for a deployment is the list replaced by
   the first rebuild received after K, else the current list. This is exact for rows of any
   day ≤ K: every request accepted after K other than a late scan is dated after K, so it
   only changes later days. An exploit flag is known at K when its request's day ≤ K.
   Amendments, acceptances and criticality changes are never dated before the highest day, so
   reads of day ≤ K see them identically with or without `known`.

5. **Reads of the past are recomputed, not frozen.** Stage 3's end-of-day summaries are gone (a
   late scan or a late flag changes the past). A past day's summary is worked out from the
   intervals and cached in memory: a `known` one forever (it can never change), a current one
   until a late scan or a flag bumps `past_version`.

6. **Rule 5.** Open-exposure records (read by the views and the planner) carry `fix_by` from the
   advisory's severity now; history rows compute it from the severity on the day read.

7. **Accepted risk.** Acceptances are kept per (deployment, advisory) as `(from, until)`.
   `accepted_until` on a day is the highest `until` covering it. An accepted exposure is not
   overdue and weighs 0 in the summary and in the guard's ordering; the rule-4 top-up leaves
   exposures accepted on the plan's day off its list. The planner (R4-12) receives every open
   row with `accepted_until` on the plan's day, the advisories with `withdrawn_day`, and
   `planned`: the latest upgrade per deployment and package placed by the last 14 days' plans.

8. **Stale time.** Scans: `day < max(highest − 14, known_from)` is `409 stale_time`; every other
   request keeps §3's rule. `known_from` is the highest day of an imported (or upgraded on
   disk) state of an earlier format; `known` below it is 422.

9. **Format 4.** The document adds `revisions`, `withdrawals`, `flags`, `superseded`,
   `acceptances`, `known_from`, `order`, and each scan's `order` and `received`; intervals no
   longer carry `fix_by`; `day_summaries` are dropped. Versions 1–3 are upgraded on read
   (3 → 4: no amendments, withdrawals or acceptances; flags at the exploit day; every earlier
   moment `order` 0; `known_from` = the document's highest day). A data directory of an
   earlier format is left as an import of its export at that point would be.

## Consequences

- Late scans cost a bounded replay of one deployment; everything else is as cheap as stage 3.
- Superseded interval lists grow the state with the number of late scans (each keeps one
  deployment's list); measured in the export size at the largest volume.
- `GET /exposures` and `GET /summary` with `known` cost the same as `as_of` reads.
