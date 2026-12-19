# Rulings: stage 3 (R-1..R-7a still bind)

## R-8 Concurrency hardening without changing behaviour
- Ruling: keep the single process-wide `threading.Lock` around read-add-store (already in `app/counter.py`); the response value is the one computed inside the lock. Harden the transport so a 20-client simultaneous burst never sees a refused or reset connection: a listen backlog of at least 128 (`request_queue_size`), daemon threads per connection, `allow_reuse_address`, no per-request blocking I/O while the lock is held, and robust keep-alive / connection-close handling. No new endpoints, routes, headers that change semantics, or page elements (R3.1). Stage-1/2 behaviour is byte-for-byte unchanged in responses.
- Rejected: a multi-process server (would need shared state; the in-process lock is the simplest atomic operation); a database (not required, adds start-up time and dependencies); serialising all requests through one thread (correct but latency-risky under the 5 s limit).
- Requirements: R3.1, R3.2, R3.5, R3.7, R3.9.
