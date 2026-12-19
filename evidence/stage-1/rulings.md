# Rulings: stage 1 (bind every seat for the rest of the run)

## R-1 Stack: Python 3.12 standard library, single file entrypoint
- Ruling: `stage-1/` uses `python:3.12-slim` and the Python standard library only (`http.server.ThreadingHTTPServer`), entrypoint `stage-1/app/server.py`, run as `python -m app.server` from `/srv` in the image. No third-party dependencies, so nothing to fetch at run time (R1.8) and start-up is well under 60 s (R1.6). The Engineer's ADR records the detail and may refine it, but the entrypoint path is fixed so Dockerfile/RUN.md work can proceed in parallel.
- Rejected: a web framework (FastAPI/Flask) — adds a build-time dependency and image size for four endpoints; Node/Go — no benefit, and later stages may grow and the band shares one language.
- Requirements: R1.3, R1.6, R1.8.

## R-2 Request bodies
- Ruling: increment ignores its body entirely (empty, `{}`, or any Content-Type). Reset reads `{"value": <int>}`; fixtures are always valid per spec, so for anything malformed the service answers `400 {"error":"..."}` as JSON and leaves the counter unchanged (safest for stored state).
- Rejected: rejecting increments with a non-empty non-`{}` body (surprising to clients, not required); treating malformed reset as reset-to-0 (destroys state).
- Requirements: R1.18, R1.21.

## R-3 Concurrency and idempotency
- Ruling: one process-wide counter guarded by a lock; every increment request is applied exactly once and returns the value it produced. No idempotency keys honoured. Unknown paths -> 404 JSON, wrong method on a known path -> 405 JSON (least surprising).
- Rejected: per-connection state, dedup by header.
- Requirements: R1.16, R1.19, R1.23.

## R-4 Where seat-owned verification code lives
- Ruling: `stage-*/verify/**` is reserved for the Examiner by the guard (`factory/roles.json`: Engineer, Optimizer and Designer are denied read/write there). Seat-owned checks therefore live under `evidence/<seat>/stage-<n>/` (e.g. `evidence/design/stage-1/contract_check.py`, `evidence/optimizer/stage-1/load_check.py`, `evidence/engineer/stage-1/test_server.py`). They are outside `stage-<n>/`, so they never reach the image. Supersedes the `stage-1/verify/...` paths in WI-2/WI-3/WI-4.
- Rejected: asking another seat to copy files into `stage-1/verify/` (blurs jury ownership; implementers could not read them afterwards).
- Requirements: R1.1 (image contents), protocol boundaries.
