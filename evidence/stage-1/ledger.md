# Requirement ledger: stage 1

Specification: C:/ws/kickoff/challenges/toy/spec/stage-1.md @ kickoff eaa253c (sha256 ea545decfac82e698c22e7c13f4de92a62673ebddc477b88cb5a4913d9cf355a)
File: `evidence/stage-1/ledger.md` (owned by the Lead)

| id | quoted requirement | observable behaviour | error order | acceptance criterion | jury map | ruling |
|----|--------------------|----------------------|-------------|----------------------|----------|--------|
| R1.1 | "Create the service source, a `Dockerfile`, and a short `RUN.md` in one directory." | `stage-1/` contains source, `Dockerfile`, `RUN.md` | n/a | all three files exist in `stage-1/`; `docker build stage-1` succeeds | yes | - |
| R1.2 | "The command in `RUN.md` must build and start the service with no manual steps." | One command in RUN.md builds the image and starts the container | n/a | running the RUN.md command verbatim from a clean clone yields a healthy service | yes | - |
| R1.3 | "Stage 1 needs only an API. Any language or framework is fine; memory-only storage is fine." | HTTP JSON API only; in-memory state allowed | n/a | no UI required; service works without volumes | n/a (permission/example) | R-1 |
| R1.4 | "The counter starts at **0** when the service starts." | First `GET /counter` after start returns `{"value":0}` | n/a | fresh container: `GET /counter` -> 200 `{"value":0}`; also after graceful restart and hard kill+start (jury J1.02) | yes | - |
| R1.5 | "Bind `0.0.0.0` and read the listening port from `PORT`, defaulting to `8080`." | Listens on all interfaces at `$PORT` or 8080 | n/a | container with `PORT=9123` answers on 9123; without PORT answers on 8080; reachable from another container | yes | - |
| R1.6 | "Your `Dockerfile` is built and the container started, with up to 60 seconds to become healthy." | `/health` 200 within 60 s of container start | n/a | time from `docker run` to first 200 on `/health` < 60 s (target < 5 s) | yes | - |
| R1.7 | "Limits: 2 CPUs, 3 GiB memory, 5 seconds per request (10 for reset)." | Runs under `--cpus 2 --memory 3g`; every request answers in < 5 s, reset < 10 s | n/a | under those limits, with concurrent load, max latency < 5 s (reset < 10 s) | yes | - |
| R1.8 | "Install dependencies during the Docker build; no internet is available at run time." | No network fetch at start-up | n/a | container started with `--network none` (port check via exec) still becomes healthy | yes | - |
| R1.9 | "All endpoints are public." | No auth headers needed | n/a | every endpoint succeeds with no credentials | yes | - |
| R1.10 | "JSON responses use `Content-Type: application/json`; adding `charset=utf-8` is fine." | JSON bodies carry `Content-Type: application/json` (optionally `; charset=utf-8`) | n/a | header media type == `application/json` on /health, /counter, /counter/increment | yes | - |
| R1.11 | "`GET /health` -> `200 {"status":"ok"}`, Effect: None" | 200, body exactly `{"status":"ok"}`, counter unchanged | n/a | body parses to `{"status":"ok"}`; counter same before/after | yes | - |
| R1.12 | "`GET /counter` -> `200 {"value":0}` Returns the current value; does not change it" | 200 `{"value":<int>}`; repeated reads equal | n/a | two reads without writes return the same integer | yes | - |
| R1.13 | "`POST /counter/increment` -> `200 {"value":1}` Adds exactly 1 and returns the new value" | 200 `{"value":v+1}`; counter is now v+1 | n/a | from v, increment returns v+1 and next read returns v+1 | yes | - |
| R1.14 | "`POST /_test/reset` with `{"value":7}` -> `204`, empty body, Replaces the value with 7" | 204, zero-length body, value replaced | n/a | reset 7 -> 204, no body; next read 7 | yes | - |
| R1.15 | "The numbers above are examples." | Values are not hard-coded | n/a | reset to arbitrary N, read N | n/a (permission/example) | - |
| R1.16 | "All clients share the same counter." | One global counter across connections/clients | n/a | increments from client A visible to client B | yes | - |
| R1.17 | "Two successive increments from 7 return 8, then 9; the next read returns 9." | Sequential consistency | n/a | reset 7; inc -> 8; inc -> 9; read -> 9 | yes | - |
| R1.18 | "Increment accepts an empty request body or `{}`." | Both bodies -> 200 increment (any/absent Content-Type) | n/a | empty body (no Content-Type, Content-Length 0) and `{}` both increment by 1 | yes | R-2 |
| R1.19 | "Every request is a new increment." | No dedup/idempotency; N requests (incl. concurrent) -> +N | n/a | 200 concurrent increments from v -> final v+200, returned values are distinct and form {v+1..v+200} | yes | R-3 |
| R1.20 | "Reset is synchronous: once it returns, the next read must see the seeded value." | After 204, read returns seeded value | n/a | reset N; immediate read N (repeat 100x with varied N) | yes | - |
| R1.21 | "Reset fixtures are always valid: an object with an integer `value` between 0 and 1,000,000." | Accepts 0..1,000,000 inclusive | n/a | reset 0 and 1000000 both work and read back exactly | yes | R-2 |
| R1.22 | "Reset is called repeatedly, and no earlier state may remain." | Each reset fully replaces state | n/a | inc several times, reset N, read N; inc -> N+1 | yes | - |
| R1.23 | "There are no accounts, passwords, tokens, idempotency keys, or database requirements." | None of these are required or honoured | n/a | requests with an `Idempotency-Key` header still each increment | yes | R-3 |
