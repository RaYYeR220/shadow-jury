# Rulings: stage 2 (bind every seat for the rest of the run; R-1..R-4 from stage 1 still bind)

## R-5 Page and asset serving
- Ruling: `GET /` (and `GET /index.html`) returns `200 text/html; charset=utf-8` built from `stage-2/app/static/index.html`. Other assets live in `stage-2/app/static/` and are served at `/static/<name>` with correct Content-Types (`.js` application/javascript, `.css` text/css, `.svg` image/svg+xml, `.ico` image/x-icon). Path traversal is refused (404). `/`, `/index.html`, `/static/*` and `/counter` send `Cache-Control: no-store` so a reload always shows the server's value. The page uses only relative, same-origin URLs (`/counter`, `/counter/increment`, `/static/...`): no CDN, no web fonts, no absolute `http(s)://` URL. Unknown paths stay 404 JSON (R-3). `/favicon.ico` -> 204 (or a served icon) so browsers log no failed request.
- Rejected: inlining everything vs separate files (either is fine; separate files allowed); a front-end framework or build step (needs internet/tooling; a few lines of vanilla JS suffice).
- Requirements: R2.3, R2.8, R2.10, R2.13.

## R-6 What `counter-value` shows, always
- Ruling: the server renders the current value into the HTML it returns for `/` (the template contains the token `__COUNTER_VALUE__` inside the `counter-value` element; the server substitutes the integer at request time). On load the script also calls `GET /counter` once and displays the result (R2.6). So the element's visible text is the current integer from the first paint onward and is never empty, `…`, `Loading` or `NaN`. The element's text node holds only the digits: no label, unit, or whitespace inside it (labels go in sibling elements). Exactly one element carries each testid; no other element reuses them.
- Rejected: an empty or "Loading…" placeholder until JS runs (a reader polling the element could see non-integer text); putting a label inside the element.
- Requirements: R2.4, R2.6, R2.11.

## R-7 Click semantics
- Ruling: each click sends exactly one `POST /counter/increment` (empty body), with no retry, debounce, or optimistic +1. The button is never disabled (rapid clicks each count). The display shows the value returned by the response; when responses come back out of order, a response older than the one already shown is ignored (sequence numbers), so the display ends on the newest server value. On a failed POST the shown value stays unchanged and a message appears in a separate status element (not inside `counter-value`).
- Rejected: disabling the button while in flight (drops clicks: k clicks must give +k); optimistic local +1 (can disagree with the server).
- Requirements: R2.5, R2.7.

## R-7a Overlapping clicks (amends R-7)
- Ruling: while clicks overlap (a burst of in-flight POSTs), the page shows the highest value returned in that burst. A burst starts when no request is in flight. This keeps every R-7 goal: one POST per click, no stale overwrite, and the display ends on the newest server value even when the server answers out of order. The first click after any other change (reset, another client) starts a new burst, so it shows exactly that response's value.
- Rejected: plain sequence numbers. The last-issued request can be served before an earlier one, so the display would end at N+k-1 while the server holds N+k.
- Requirements: R2.7.
