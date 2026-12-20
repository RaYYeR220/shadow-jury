# Design direction: Exposure operations dashboard (stage 2)

Owner: Designer. Source: `stage-2.md`, section "Dashboard". This note comes before any screen.

## Who uses it, and for what decision

The operations team, at the start of a maintenance day. They have one question: **how much risk is the fleet carrying today, and which exposures should we patch first?**
They paste the ops token, read the headline numbers, narrow to one ecosystem if it helps, and scan the first rows.
The page is read-only. Its job is to make today's state legible and to be trusted, not to act on the fleet.

## Information hierarchy

1. **Risk** (`summary-risk`) is the one number that answers "how bad is today". It is first and largest.
2. **Exploited open** and **overdue** are the two counts that change today's priorities. They come next and are coloured by severity.
3. **Open exposures** and the **day** (`summary-day`) give context. The day reads as "as of day N" beside the heading, so a stale view is obvious.
4. **The exposure list** is the first 50 rows of `GET /exposures` in service order (deployment, then advisory). Each row reads left to right:
   - deployment and advisory (what);
   - package and version (`heron libz`, `2.0rc1`);
   - fix-by day;
   - state badge (`exploited` > `overdue` > `open`).
5. **Controls** are the token, Open, Refresh and the ecosystem filter. They sit at the top in one compact bar and stay out of the way once opened.

The spec requires each `summary-*` value and each `-due` cell to be a plain decimal integer. So those elements hold bare digits, with no separators, units or extra text. Labels live in sibling elements, and tabular figures keep columns aligned.

## Scales

- **Type:** the system UI stack (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`), with tabular numerals for every number. No web fonts, because nothing may load from another host.

  | Role | Size | Line height | Weight |
  |---|---|---|---|
  | caption and label | 12 px | 16 px | 600 (uppercase labels, 0.04em tracking) |
  | body and table | 14 px | 20 px | 400 |
  | control | 16 px | 24 px | 400 (prevents iOS zoom) |
  | section heading | 20 px | 28 px | 600 |
  | stat value | 28 px | 32 px | 600 |
  | risk value | 40 px | 44 px | 700 |

- **Spacing:** a 4 px base, with steps 4, 8, 12, 16, 24, 32 and 48. Content is at most 1200 px wide. Page padding is 16 px under 640 px and 32 px above.
- **Colour:** WCAG AA. Every text pair is at least 4.5:1, and every non-text boundary at least 3:1.

  | Token | Value | Use | Contrast |
  |---|---|---|---|
  | `--ink` | `#1a1d21` | text | 16.9:1 on white |
  | `--muted` | `#545d68` | labels and secondary text | 6.7:1 on white, 6.2:1 on panel |
  | `--line` | `#c9d0d8` | decorative dividers only (1.6:1); input and card borders use `#6b7480`, 4.7:1 | |
  | `--surface` | `#ffffff` | page | |
  | `--panel` | `#f5f7f9` | stat cards, table header | |
  | `--accent` | `#1f5fbf` | primary button (white on it 6.1:1), focus ring | |
  | `--danger` | `#a8221a` on `#fdecea` | exploited badge, error panel | 6.3:1 |
  | `--warn` | `#7a4a00` on `#fff3dc` | overdue badge | 6.8:1 |
  | `--neutral` | `#3d4653` on `#eceff3` | open badge | 8.3:1 |

  The state is never shown by colour alone: every badge carries its word.

## Layout

- **1280–1440 px:** the control bar runs in one row: token, Open, Refresh, ecosystem select. Below it, four stat cards sit in a row, with Risk wider than the others. Below those is the table.
- **768 px:** the control bar wraps to two rows, and the stats become a 2 × 2 grid.
- **375 px:**
  - Everything stacks.
  - Table rows become cards: each cell is a line with its column label before it, from `data-label`.
  - Long ids wrap with `overflow-wrap: anywhere`, so there is never horizontal scrolling.
- **Table semantics:** a `<table>` with a caption and `<th scope="col">` headers. The `exposures` test id sits on the `<tbody>`, so its children are exactly the exposure rows. Nothing else goes inside it.

## States

| State | What shows | Notes |
|---|---|---|
| **Before use** | Heading, a one-line explanation ("Paste the ops token to read the fleet"), the control bar and the empty table frame. | No `summary-*` or `exposure-*` element exists in the DOM; they are absent, not merely hidden. The select is usable but has nothing to filter yet. |
| **Loading** | An `aria-live="polite"` status line reads "Reading the fleet…". Values from a previous load stay in place. | No layout shift: stat cards keep a fixed height. Buttons stay enabled, and each request carries a sequence number so a late answer can never overwrite a newer one. |
| **Success** | The stat values, "as of day N", and up to 50 rows. The status line reads "Showing N of M open exposures" plus the ecosystem, or "first 50 of M" when there are more. | |
| **Empty** | Stats show (zeros are real values). The table body is empty, and a sibling message under the table reads "No open exposures" plus "in heron" when filtered. | The message sits outside `exposures`, whose children must be rows only. |
| **Refused** (the token is not the ops token: 401 from `/summary`, or 403 for a team, feed or scanner token) | `dashboard-error` is visible as an `role="alert"` panel: "That token is not the operations token. The dashboard needs the ops token." | Every `summary-*` and `exposure-*` element is removed, so no part of the fleet shows beside the error. |
| **Error** (network failure, 5xx, malformed JSON) | A separate `role="alert"` status: "Could not read the fleet (status). Try Refresh." | `dashboard-error` stays hidden, because it is reserved for the wrong-token case. Fleet values already shown are removed, so stale numbers are never mixed with an error. |
| **Stale** | After a Refresh or filter change, "as of day N" updates. The status line shows the time of the last read in the viewer's clock ("Read at 14:02:11"). | That time is display only; the service never uses wall time. |

## Behaviour

- **Open:** a submit on the token form, by button or Enter. It reads `GET /summary` and then `GET /exposures?limit=50[&ecosystem=…]` with `Authorization: Bearer <token>`. Only when `/summary` answers 200 does the fleet render.
- **Refresh:** reads both again with the token stored at the last Open, and with the current filter.
- **Ecosystem change:** after an Open, rereads the exposures, and the summary too so both stay in step. Before an Open it only remembers the choice.
- **The token input** is `type="password"` with `autocomplete="off"` and `spellcheck="false"`. It is never written to storage or the URL.
- **Everything is served from `GET /dashboard`** as one HTML document, with CSS and JS inline. The response carries a CSP whose `connect-src` is `'self'` and that loads nothing else (`default-src 'none'`).

## Accessibility

- **Labels:** every control has a visible `<label>`.
- **Focus:** buttons show a 2 px `--accent` focus ring with a 2 px offset. Tab order follows the visual order.
- **Announcements:** the status line is `aria-live="polite"`, and errors use `role="alert"`.
- **Table:** the caption names the filter ("Open exposures — heron").
- **Motion:** none beyond what `prefers-reduced-motion` allows. There are no animations.

## Verification plan

- **States:** before use, loading, success with a full 50 rows, filtered, empty, refused (a team token and an unknown token), error (service stopped) and stale (after a refresh with new data).
- **Widths:** each state at 375, 768 and 1280 px.
- **Setup:** a running stage-2 build loaded with realistic data from `world_2`, driven by a headless browser on the service network.
- **Output:** screenshots go to `evidence/design/stage-2/`. Each screenshot is read before handoff.
