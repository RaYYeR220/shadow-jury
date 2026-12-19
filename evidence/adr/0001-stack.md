# ADR 0001: stack and service shape

- Status: accepted (stage 1); binds later stages unless a later ADR supersedes it.
- Rulings: R-1 (stack), R-2 (bodies), R-3 (concurrency) in `evidence/stage-1/rulings.md`.
- Requirements: R1.3, R1.5, R1.6, R1.8, R1.19.

## Decision

| Concern | Choice |
|---|---|
| Runtime | Python 3.12, `python:3.12-slim` base image |
| Framework | Standard library only: `http.server.ThreadingHTTPServer`, `json`, `threading` |
| Layout | `stage-1/app/` package: `counter.py` (state + rules), `server.py` (HTTP routing, parsing, entrypoint) |
| Start in container | `WORKDIR /srv`, `CMD ["python", "-m", "app.server"]` |
| Bind / port | `0.0.0.0`, port from `PORT`, default `8080` when unset or empty (R1.5) |
| Storage | In memory; one `Counter` object per process, starting at 0 (R1.3, R1.4) |
| Write serialisation | One `threading.Lock` inside `Counter`; read, increment and reset each hold it for the whole read-modify-write |

## Why

- **R1.8 (no network at run time).** No third-party packages, so the image needs nothing beyond the base
  layer and the build itself fetches nothing but the base image.
- **R1.6 (healthy within 60 s).** Interpreter start plus socket bind is well under one second; `/health`
  answers as soon as the socket is listening and touches no state.
- **R1.7 (5 s per request, 2 CPUs).** Every handler does O(1) work under a lock held for a few microseconds.
  `ThreadingHTTPServer` gives one thread per connection, so a slow or idle keep-alive client never blocks
  others; `request_queue_size` is raised to 512 so connection bursts are not refused. The GIL is not a
  bottleneck at this cost per request.
- **R1.19 (every request is a new increment).** The lock makes increment one atomic step: the value it
  returns is the value it wrote, so N concurrent increments from v end at v+N with N distinct responses. No
  request is deduplicated (R-3, R1.23).
- **HTTP correctness.** HTTP/1.1 with an explicit `Content-Length` on every response (0 for the 204 reset),
  keep-alive honoured, the full request body read before any response so the next request on the
  connection is framed correctly. Unframeable input (bad `Content-Length`, chunked) gets 400 and the
  connection is closed. Malformed reset bodies get `400 {"error": ...}` and leave the value unchanged
  (R-2); unknown paths 404 JSON, wrong methods 405 JSON (R-3). No input path raises a 500.

## Rejected

- FastAPI/Flask/aiohttp: build-time dependency and image size for four endpoints; no gain at this load.
- asyncio raw server: more code to get HTTP framing right; threading is simpler and sufficient.
- Node/Go: no benefit; the band shares one language across stages.

## How later stages grow

- **Decision logic.** If a stage defines an objective, the Optimizer's policy plugs in behind a narrow
  interface in its own module (e.g. `app/policy.py`, a pure function of a state snapshot), selected at
  start-up by an environment variable, with the specification's reference policy kept as the control arm.
  The HTTP layer never contains decision rules.
- **Persistence.** If a stage requires state to survive restarts, `Counter` (and its successors) gains a
  store behind the same lock: an append-only, fsync'd journal or an atomically replaced snapshot file
  (write temp, fsync, rename) under a data directory, written before the response is sent so an answer,
  once sent, survives a crash. Every stored record carries a `format` version and the loader reads every
  earlier version.
- **Throughput.** If a later limit outgrows one interpreter thread pool, the storage interface stays and
  the serving layer changes; measure first against the stated limits.
