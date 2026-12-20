# Stage 4: Designer design notes (written before the seal; no product code)

Written from spec/stage-4.md (kickoff 5dd6bbe). These are proposals for my files
(app/validate.py, app/versions.py, app/dashboard.html). The Lead's work items and rulings decide.

## Validation (validate.py)

| Function | Body or params | Shape rules (422 validation_failed) | Left to the core |
|---|---|---|---|
| `amendment(body)` | `{"day", "ranges"?, "severity"?}` | exactly these keys; `day` as in §3; at least one of `ranges` and `severity`; `ranges` as §7 in the advisory's ecosystem (that needs the core to pass the ecosystem in); `severity` as §7 | 404 unknown advisory, 409 withdrawn, stale_time |
| `withdrawal(body)` | `{"day"}` | exactly `day` | 404, 409 withdrawn, stale_time |
| `exploited(body)` | `{"day", "since"?}` | `since` an integer 0..`day` | 409 before_publication (since < published_day), 409 withdrawn |
| `acceptance(body)` | `{"deployment_id", "advisory_id", "until", "day"}` | ids as in §5; `until` a day ≥ `day` | 404 unknown or other team's deployment, 409 not_exposed, stale_time |
| `exposures_query` / `as_of_query` | `known` | parsed exactly like `as_of` (`[0-9]{1,9}`, given once); `known` without `as_of` is 422; checked after `as_of` | as_of ≤ known ≤ highest; known ≥ the stage-3 import floor |

Settled by R4-6: /deployments/{id} ignores `known`; order on /exposures is limit, after,
as_of, known, then the rest; `known < as_of` is checked here. /summary gets
`summary_query(params)`; `as_of_query` stays for /deployments.

## Dashboard (dashboard.html)

- Rows gain `accepted_until`, shown in its own `<row>-accepted` cell as a green badge
  "accepted until day N" (an em dash when null). `-state` keeps the stage-2 spec's three
  values (exploited, overdue, open); an accepted exposure is never overdue, so it reads
  "open" or "exploited" there.
- Eight columns need about 900 px, so below 900 px each row is a labelled two-column card,
  and below 720 px a one-column card.
- "Known on day" (`dashboard-known`) sits between "As of day" and Today. It is disabled and
  cleared while as-of is empty, and goes into both reads as `known`. A known day before the
  as-of day is an inline error, and a 422 from the service is an alert naming both days.
  Today clears both. Enter in either field applies them with the open token.
- Amended or withdrawn advisories need no new column: withdrawn ones simply leave the list.
