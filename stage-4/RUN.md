# toy — stage 4: increment by a chosen amount

Run from this directory (`stage-4/`). One command builds the image and starts the service on port 8080:

```sh
docker build -t toy-stage4 . && docker run --rm -p 8080:8080 toy-stage4
```

Then open <http://127.0.0.1:8080/>: the page shows the shared counter and an "Add 1" button. The page and
everything it needs are served by the container; it loads nothing from other hosts.

The service binds `0.0.0.0` and listens on `PORT` (default `8080`). To use another port:

```sh
docker build -t toy-stage4 . && docker run --rm -e PORT=9000 -p 9000:9000 toy-stage4
```

The counter is held in memory and starts at `0` every time the service starts. All clients share it.

Concurrency: each increment is one atomic step, so simultaneous increments add up exactly (20 clients sending `by` 1 to 20 move the counter by exactly 210) and no two responses carry the same value.

| Request | Response | Effect |
|---|---|---|
| `GET /` | `200` HTML page | None; shows the current value |
| `GET /health` | `200 {"status":"ok"}` | None |
| `GET /counter` | `200 {"value":N}` | Returns the current value |
| `POST /counter/increment` (optional `by`, see below) | `200 {"value":N+by}` | Adds `by` (default 1) |
| `POST /_test/reset` with `{"value":V}`, V an integer 0–1,000,000 | `204`, empty body | Replaces the value with V |

## Increment amount

`POST /counter/increment` takes an optional `by`: a JSON integer of 1 or more. The page's button sends no body, so it still adds 1.

| Request body | Response from 7 | Effect |
|---|---|---|
| none, whitespace, `{}` or `{"by": 1}` | `200 {"value":8}` | Adds 1 |
| `{"by": 5}` | `200 {"value":12}` | Adds 5 (other keys next to `by` are ignored) |
| `by` of `0`, `-1`, `"5"`, `1.5`, `2.0`, `1e3`, `true`, `null`, `[]` or `{}` | `400 {"error":"..."}` | None |
| invalid JSON, or JSON that is not an object (`[]`, `5`) | `400 {"error":"..."}` | None |

After a `400` the next request works normally, on the same connection too.

JSON responses use `Content-Type: application/json`. A malformed reset body gets `400` with a JSON error and leaves the counter unchanged; an unknown path gets `404`, a wrong method `405`, both with a JSON error.

Quick check once it is running:

```sh
curl -s http://127.0.0.1:8080/health
curl -s -X POST http://127.0.0.1:8080/counter/increment
curl -s -X POST -H 'Content-Type: application/json' -d '{"by":5}' http://127.0.0.1:8080/counter/increment
```
