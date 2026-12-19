"""HTTP API and page for the shared counter (stage 4). Run as `python -m app.server`."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.assets import Assets
from app.counter import Counter

MAX_BODY = 64 * 1024

# `by` has no upper bound, so the counter can outgrow Python's default 4300-digit int<->str
# limit; lift it so a read never fails. MAX_BODY bounds the digits any one request can carry.
sys.set_int_max_str_digits(0)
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


def parse_increment_amount(raw: bytes) -> int:
    """`by` from an increment body: no body, `{}` or no `by` means 1; otherwise an integer >= 1."""
    if not raw.strip():
        return 1
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BadRequest("body must be JSON") from None
    if not isinstance(doc, dict):
        raise BadRequest("body must be a JSON object")
    if "by" not in doc:
        return 1
    by = doc["by"]
    if isinstance(by, bool) or not isinstance(by, int):
        raise BadRequest("by must be an integer")
    if by < 1:
        raise BadRequest("by must be 1 or more")
    return by


def build_routes(counter: Counter, assets: Assets) -> dict:
    """Path -> {method: action(handler, body)}; built once, so a request does one dict lookup."""

    def health(h, body):
        h.send_json(200, {"status": "ok"})

    def read(h, body):
        h.send_json(200, {"value": counter.read()})

    def increment(h, body):
        h.send_json(200, {"value": counter.increment(parse_increment_amount(body))})

    def reset(h, body):
        counter.reset(parse_reset_value(body))
        h.send(204)

    def no_content(h, body):
        h.send(204)

    def static(data: bytes, content_type: str):
        return lambda h, body: h.send(200, data, content_type)

    routes = {
        "/health": {"GET": health},
        "/counter": {"GET": read},
        "/counter/increment": {"POST": increment},
        "/_test/reset": {"POST": reset},
        "/favicon.ico": {"GET": no_content},
    }
    if assets.page is not None:
        page = assets.page

        def index(h, body):
            h.send(200, page.render(counter.read()), "text/html; charset=utf-8")

        routes["/"] = routes["/index.html"] = {"GET": index}
    for url, (data, content_type) in assets.files.items():
        routes[url] = {"GET": static(data, content_type)}
    return routes


def make_handler(routes: dict):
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

        def send(self, status: int, data: bytes = b"", content_type: str = "") -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")  # a reload always shows the server's current value
            self.end_headers()
            if data:
                self.wfile.write(data)

        def send_json(self, status: int, doc) -> None:
            self.send(status, json.dumps(doc, separators=(",", ":")).encode(), "application/json")

        def _route(self, method: str) -> None:
            try:
                body = self._read_body()
            except BadRequest as exc:
                self.close_connection = True  # framing unknown: do not reuse the connection
                self.send_json(400, {"error": str(exc)})
                return
            methods = routes.get(self.path.split("?", 1)[0])
            if methods is None:
                self.send_json(404, {"error": "not found"})
            elif method not in methods:
                self.send_json(405, {"error": "method not allowed"})
            else:
                try:
                    methods[method](self, body)
                except BadRequest as exc:
                    self.send_json(400, {"error": str(exc)})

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


def build_server(host: str, port: int, counter: Counter, assets: Assets | None = None) -> Server:
    routes = build_routes(counter, Assets() if assets is None else assets)
    return Server((host, port), make_handler(routes))


def main() -> None:
    port = int(os.environ.get("PORT") or 8080)
    server = build_server("0.0.0.0", port, Counter(0))
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
