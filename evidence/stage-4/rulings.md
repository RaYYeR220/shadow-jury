# Rulings: stage 4 (R-1, R-3..R-8 still bind; R-9 supersedes the increment half of R-2)

## R-9 Parsing and validating `by`
- Ruling: the increment body is parsed before the lock; only a valid amount reaches the counter, and the add happens inside the same single lock as before (read, add `by`, store, return the new value).
  - Amount 1: no body (Content-Length 0 or absent), a body that is only whitespace, `{}`, or `{"by": 1}`. Content-Type is ignored, as in stages 1-3.
  - Valid `by`: a JSON integer >= 1 (the JSON token has no fraction or exponent, so Python's json gives `int`), not a boolean. No upper bound (Python integers); a number Python's json cannot parse into an int -> 400.
  - 400 with JSON body `{"error": "..."}` and no state change for: `by` 0 or negative; `by` a string (including "5"), a fraction (1.5), a float written with a decimal point or exponent (2.0, 1e3), `true`/`false`, `null`, an array or object; a body that is not valid JSON or not UTF-8; a JSON body that is not an object (`[]`, `5`, `"x"`). Other keys alongside a valid `by` are ignored.
  - Error order: framing errors (bad Content-Length, chunked) -> 400 and close (as before); then JSON parse -> 400; then `by` validation -> 400. All 400, none touches state, and the connection stays usable for the next request after a JSON/`by` 400.
- Rejected: accepting `"5"` (the spec lists it as 400); accepting `2.0` as 2 (literal reading: "a fraction" and "integer" — a JSON float is not an integer token; rejecting is safer for stored state); treating `null` as absent (it is present and not an integer); ignoring an unparseable body as in R-2 (now the body carries meaning; an unparseable one may be a malformed `by`, so refusing it is safest).
- Requirements: R4.2-R4.7, R4.9, R4.10.
