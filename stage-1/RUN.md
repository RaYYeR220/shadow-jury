# toy — stage 1: shared counter

Run from this directory (`stage-1/`). One command builds the image and starts the service on port 8080:

```sh
docker build -t toy-stage1 . && docker run --rm -p 8080:8080 toy-stage1
```

The service binds `0.0.0.0` and listens on `PORT` (default `8080`). To use another port:

```sh
docker build -t toy-stage1 . && docker run --rm -e PORT=9000 -p 9000:9000 toy-stage1
```

The counter is held in memory and starts at `0` every time the service starts. All clients share it.

| Request | Response | Effect |
|---|---|---|
| `GET /health` | `200 {"status":"ok"}` | None |
| `GET /counter` | `200 {"value":N}` | Returns the current value |
| `POST /counter/increment` (empty body or `{}`) | `200 {"value":N+1}` | Adds exactly 1 |
| `POST /_test/reset` with `{"value":V}`, V an integer 0–1,000,000 | `204`, empty body | Replaces the value with V |

JSON responses use `Content-Type: application/json`. A malformed reset body gets `400` with a JSON error and leaves the counter unchanged; an unknown path gets `404`, a wrong method `405`, both with a JSON error.

Quick check once it is running:

```sh
curl -s http://127.0.0.1:8080/health
curl -s -X POST http://127.0.0.1:8080/counter/increment
```
