# Requirement ledger: stage 2

Specification: C:/ws/kickoff/challenges/toy/spec/stage-2.md @ kickoff eaa253c (sha256 d67a9daa746c37137bd38ebf8bc9051523ec0274dbba6904eafb9748054c1a4a)
Carry: 8d6533911805c53a350513430d80127731f481c6 (stage-2/ = accepted stage-1/ at f199d65)
File: `evidence/stage-2/ledger.md` (owned by the Lead)

Stage-1 requirements R1.1–R1.23 (`evidence/stage-1/ledger.md`) apply unchanged to `stage-2/` through R2.1 and R2.14.

| id | quoted requirement | observable behaviour | error order | acceptance criterion | jury map | ruling |
|----|--------------------|----------------------|-------------|----------------------|----------|--------|
| R2.1 | "Keep the stage 1 API working." | All four stage-1 endpoints behave exactly as R1.4–R1.23 on the stage-2 image | n/a | stage-1 sealed suite and contract/load checks pass against the stage-2 image | yes | - |
| R2.2 | "The deliverable is unchanged: the service source, a `Dockerfile`, and a short `RUN.md` in one directory, and the command in `RUN.md` builds and starts the service with no manual steps." | `stage-2/` has source, Dockerfile, RUN.md; one RUN.md command builds+starts | n/a | `docker build stage-2` exit 0; RUN.md command yields healthy service | yes | - |
| R2.3 | "Add a page at `/` with these two elements:" | `GET /` -> 200 `text/html` page | n/a | `GET /` returns 200, Content-Type `text/html` (charset ok), body contains both testids | yes | R-5 |
| R2.4 | "`counter-value` — Visible text containing only the current integer, e.g. `7`" | Exactly one element `[data-testid=counter-value]`, visible, its text (trimmed) matches `^\d+$` and equals the server value | n/a | in a browser: element visible; innerText.trim() == str(GET /counter value) at every observable moment after load, never empty/placeholder; 1000000 shown as `1000000` (no separators) | yes | R-6 |
| R2.5 | "`increment-button` — A button that adds 1" | Exactly one visible, enabled `<button data-testid="increment-button">` | n/a | locator by testid is a button, visible, enabled; clicking adds exactly 1 on the server | yes | R-7 |
| R2.6 | "On page load, read the value from `GET /counter`." | After load the displayed value equals the server's value; page issues GET /counter | n/a | reset N via API; open `/`; counter-value shows N; the page actually issues GET /counter on load | yes | R-6 |
| R2.7 | "Clicking the button calls `POST /counter/increment` once and displays the returned value." | One click -> exactly one POST; displayed text becomes the response value | n/a | reset N; click; within 5 s display shows N+1 and server value is N+1 (not N+2); k clicks -> server N+k and display N+k; after another client or a reset changed the server, a click shows the returned value (not a local count) | yes | R-7 |
| R2.8 | "Reloading the page shows the server's current value, including increments made by another client." | No stale cached value on reload | n/a | open page (N); increment via API m times; reload; display N+m | yes | R-5 |
| R2.9 | "Any layout is fine." | Layout free | n/a | — (permission) | n/a (permission) | - |
| R2.10 | "Serve all assets from the container; no CDN is available at run time." | Every script/style/font/image URL the page loads is same-origin; works with `--network none` | n/a | page served from a no-egress container works; HTML/JS contain no absolute external URLs; browser sees no failed requests; every cross-origin request is blocked and recorded, page still works | yes | R-5 |
| R2.11 | "Elements are located by the exact `data-testid` values above and by nothing else." | Testids exact (case, hyphen); exactly one element each; no reliance on ids/classes/text for location | n/a | `[data-testid="counter-value"]` and `[data-testid="increment-button"]` each match exactly one element | yes | R-6 |
| R2.12 | "Stage 1 must still pass." | Stage-1 acceptance (sealed + external stage 1) passes on stage-2 image | n/a | stage-1 checks green against stage-2 | yes | - |
| R2.13 | (carried) "Bind `0.0.0.0` and read the listening port from `PORT`, defaulting to `8080`." | The page and its API calls work on any PORT | n/a | with PORT=9123 the page loads and increments (relative URLs only) | yes | R-5 |
| R2.14 | (carried) "Limits: 2 CPUs, 3 GiB memory, 5 seconds per request (10 for reset)." / "up to 60 seconds to become healthy" / "no internet is available at run time" | Page and assets also answer < 5 s under limits | n/a | GET / and assets < 5 s under load | yes | - |
