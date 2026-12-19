# Design direction — toy counter page (stage 2)

## Who and what for
Anyone with the link opens `/` to see one shared number and add 1 to it. The single decision on
the screen is "press the button or not", and the single fact they need is the current value. The
page also has to be trustworthy: the number shown is the server's number, and when the page cannot
confirm that, it says so.

## Interface (fixed by the specification)
| `data-testid` | Element | Rule |
|---|---|---|
| `counter-value` | `<output>` text | Only the integer, plain digits, no grouping separators, no units, no whitespace. `1000000` is shown as `1000000`. |
| `increment-button` | `<button type="button">` | Each activation sends exactly one `POST /counter/increment` and shows the returned `value`. |

No other element carries a `data-testid`. Everything else on the page is plain text.

Data flow:
- `GET /` returns the page with the current value already rendered into `counter-value` (server
  replaces `__COUNTER_VALUE__`). Served `no-store`, so a reload always shows the server's value.
- On page load the script calls `GET /counter` once and shows that value (spec: "On page load,
  read the value from GET /counter").
- A click sends one POST and displays the value it returns. Clicks are never dropped or merged: the
  button is not disabled while a request is in flight. When several clicks overlap, the display
  shows the highest value returned in that burst, so the final number is the last increment.
- When a tab returns from the background or from the back/forward cache, the script reads
  `GET /counter` again so the number is not stale.

## Information hierarchy
1. The number: largest element, centred, tabular figures.
2. The button directly below it, full-width on small screens.
3. One footer line: normally the quiet note "Shared by everyone who opens this page."; when
   something fails, the same slot shows the error and an inline "Refresh" button instead.

## Scales
- Type: system UI stack (no web fonts, nothing loaded from other hosts). Number sized to fit its digits on one line,
  `min(7rem, card width / (digits × 0.62))`, never below 2rem, weight 650, `font-variant-numeric: tabular-nums`, wraps with
  `overflow-wrap: anywhere` so very large values never cause horizontal scroll. Label 0.875rem
  uppercase tracking 0.08em. Body 1rem / 1.5. Button 1.125rem weight 600.
- Spacing: 4 px base, steps 4 / 8 / 16 / 24 / 40 / 64. Card padding 40 px (24 px under 480 px).
- Colour (light): background `#f5f5f2`, surface `#ffffff`, text `#1b1b1b`, muted `#5c5c58`
  (6.6:1 on white), accent `#1f4fd1` (white text on it 6.9:1), accent hover `#173ea6`,
  error `#b42318` (6.0:1 on white), border `#e2e2dc`. Dark scheme via `prefers-color-scheme`:
  background `#141414`, surface `#1e1e1e`, text `#f2f2ee`, muted `#a8a8a2`, accent `#7aa2ff` with
  `#0b1a3f` text, error `#ff8a80`. All text pairs meet WCAG AA.
- Focus: 3 px solid accent outline, 3 px offset, on every focusable element (`:focus-visible`).
- Shape: card radius 16 px, button radius 10 px, button min height 48 px (touch target).

## States
| State | What the person sees |
|---|---|
| Before use / loading | The server-rendered value is already in place at first paint; the on-load read replaces it silently. No spinner, no placeholder text, no layout shift. |
| Success (loaded / after click) | The number; after a click it shows the returned value. The number's live region announces the new value politely to screen readers. |
| In flight | Button stays enabled; `aria-busy` on the number while requests are pending. No visual change (requests finish in milliseconds). |
| Load error | Number keeps the last known value, dimmed to muted colour (stale). Footer: "Couldn't load the latest value." plus a "Refresh" button that re-reads `GET /counter`. |
| Increment error | Number keeps the last confirmed value. Footer: "Couldn't confirm your click." plus "Refresh", which re-reads the value (never re-sends the increment, so nothing is double-counted). |
| Refused (4xx/5xx) | Same as the matching error above; the status line is the same wording (there are no accounts, so no permission state exists). |
| Empty | Not applicable: the counter always has a value (0 at start). |
| Stale | Returning to the tab re-reads the value; if that read fails, the load-error state applies. |

The note and the error share one footer slot of fixed minimum height, so the number and button never move when a message appears.

## Accessibility
- One `<main>` landmark, one `<h1>` ("Shared counter"), the number in `<output>` with
  `aria-live="polite"` and labelled by the heading.
- Button text "Add 1" is its accessible name; native `<button>` gives Enter/Space.
- The error text sits in a `role="status"` element that is always present; "Refresh" is a real `<button>` (24 px minimum target).
- Respects `prefers-reduced-motion` (only a 120 ms colour transition exists).

## Verification
Headless Chromium (Playwright) against the built container, screenshots at 375, 768 and 1280 px
for: loaded, after increment, large value (1000000), load error, increment error, keyboard focus.
Saved under `evidence/design/stage-2/`.
