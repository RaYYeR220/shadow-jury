"""HTTP API for the shared counter (stage 1). Run as `python -m app.server`."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.counter import Counter

MAX_BODY = 64 * 1024
RESET_MIN, RESET_MAX = 0, 1_000_000


class BadRequest(Exception):
    pass


def parse_reset_value(raw: bytes) -> int:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BadRequest("body must be JSON") from None
    if not isinstance(doc, dict):
        raise BadRequest("body must be a JSON object")
    value = doc.get("value")
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRequest("value must be an integer")
    if not RESET_MIN <= value <= RESET_MAX:
        raise BadRequest("value must be between 0 and 1000000")
    return value


def make_handler(counter: Counter):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "counter"
        sys_version = ""

        def log_message(self, fmt, *args):
            pass

        def _read_body(self) -> bytes:
            if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
                raise BadRequest("chunked bodies are not supported")
            length = self.headers.get("Content-Length")
            if not length:
                return b""
            try:
                n = int(length)
            except ValueError:
                raise BadRequest("bad Content-Length") from None
            if n < 0 or n > MAX_BODY:
                raise BadRequest("bad Content-Length")
            return self.rfile.read(n)

        def _send(self, status: int, data: bytes = b"", content_type: str = "") -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _json(self, status: int, doc) -> None:
            self._send(status, json.dumps(doc, separators=(",", ":")).encode(), "application/json")

        def _reset(self, body: bytes) -> None:
            counter.reset(parse_reset_value(body))
            self._send(204)

        def _route(self, method: str) -> None:
            try:
                body = self._read_body()
            except BadRequest as exc:
                self.close_connection = True  # framing unknown: do not reuse the connection
                self._json(400, {"error": str(exc)})
                return
            routes = {
                "/health": {"GET": lambda: self._json(200, {"status": "ok"})},
                "/counter": {"GET": lambda: self._json(200, {"value": counter.read()})},
                "/counter/increment": {"POST": lambda: self._json(200, {"value": counter.increment()})},
                "/_test/reset": {"POST": lambda: self._reset(body)},
            }
            methods = routes.get(self.path.split("?", 1)[0])
            if methods is None:
                self._json(404, {"error": "not found"})
            elif method not in methods:
                self._json(405, {"error": "method not allowed"})
            else:
                try:
                    methods[method]()
                except BadRequest as exc:
                    self._json(400, {"error": str(exc)})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def do_PUT(self):
            self._route("PUT")

        def do_PATCH(self):
            self._route("PATCH")

        def do_DELETE(self):
            self._route("DELETE")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 512


def build_server(host: str, port: int, counter: Counter) -> Server:
    return Server((host, port), make_handler(counter))


def main() -> None:
    port = int(os.environ.get("PORT") or 8080)
    server = build_server("0.0.0.0", port, Counter(0))
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
