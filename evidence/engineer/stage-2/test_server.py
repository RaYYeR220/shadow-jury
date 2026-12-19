"""Engineer unit tests for the stage-2 counter service.

Run from the repository root: python -m unittest discover -s evidence/engineer/stage-2 -v
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "stage-2"))

from app.assets import Assets  # noqa: E402
from app.counter import Counter  # noqa: E402
from app.server import build_server  # noqa: E402


class ServerTest(unittest.TestCase):
    assets = None  # None: the real bundled app/static/

    def setUp(self):
        self.server = build_server("127.0.0.1", 0, Counter(0), self.assets)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, headers=None, conn=None):
        own = conn is None
        conn = conn or http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        if own:
            conn.close()
        return resp, data

    def value(self):
        resp, data = self.call("GET", "/counter")
        self.assertEqual(resp.status, 200)
        return json.loads(data)["value"]

    def test_health(self):
        resp, data = self.call("GET", "/health")
        self.assertEqual((resp.status, json.loads(data)), (200, {"status": "ok"}))
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))

    def test_starts_at_zero_and_read_does_not_change(self):
        self.assertEqual(self.value(), 0)
        self.assertEqual(self.value(), 0)

    def test_increment_bodies(self):
        cases = [(None, {}), (b"{}", {"Content-Type": "application/json"}), (b"junk", {"Content-Type": "text/plain"})]
        for expected, (body, headers) in enumerate(cases, start=1):
            resp, data = self.call("POST", "/counter/increment", body=body, headers=headers)
            self.assertEqual((resp.status, json.loads(data)), (200, {"value": expected}))
            self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(self.value(), 3)

    def test_reset_then_increments(self):
        resp, data = self.call("POST", "/_test/reset", body=b'{"value":7}', headers={"Content-Type": "application/json"})
        self.assertEqual((resp.status, data, resp.getheader("Content-Length")), (204, b"", "0"))
        for expected in (8, 9):
            resp, data = self.call("POST", "/counter/increment")
            self.assertEqual((resp.status, json.loads(data)), (200, {"value": expected}))
        self.assertEqual(self.value(), 9)

    def test_reset_bounds_and_repeats(self):
        for v in (1_000_000, 0, 42):
            resp, _ = self.call("POST", "/_test/reset", body=json.dumps({"value": v}).encode())
            self.assertEqual(resp.status, 204)
            self.assertEqual(self.value(), v)

    def test_malformed_reset_is_400_and_keeps_value(self):
        self.call("POST", "/_test/reset", body=b'{"value":5}')
        bad = (b"", b"nope", b"[]", b'{"value":"3"}', b'{"value":true}', b'{"value":1.5}',
               b'{"value":-1}', b'{"value":1000001}', b"\xff")
        for body in bad:
            resp, data = self.call("POST", "/_test/reset", body=body)
            self.assertEqual(resp.status, 400, body)
            self.assertIn("error", json.loads(data))
        self.assertEqual(self.value(), 5)

    def test_unknown_path_and_wrong_method(self):
        resp, data = self.call("GET", "/nope")
        self.assertEqual((resp.status, "error" in json.loads(data)), (404, True))
        resp, data = self.call("POST", "/counter")
        self.assertEqual((resp.status, "error" in json.loads(data)), (405, True))
        resp, _ = self.call("GET", "/counter/increment")
        self.assertEqual(resp.status, 405)
        self.assertEqual(self.value(), 0)

    def test_keep_alive_reuses_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.call("POST", "/_test/reset", body=b'{"value":10}', conn=conn)
        self.call("POST", "/counter/increment", body=b"{}", conn=conn)
        resp, data = self.call("GET", "/counter", conn=conn)
        conn.close()
        self.assertEqual(json.loads(data), {"value": 11})

    def test_concurrent_increments_are_exact_and_distinct(self):
        self.call("POST", "/_test/reset", body=b'{"value":100}')

        def inc(_):
            return json.loads(self.call("POST", "/counter/increment")[1])["value"]

        with ThreadPoolExecutor(max_workers=32) as pool:
            values = list(pool.map(inc, range(200)))
        self.assertEqual(sorted(values), list(range(101, 301)))
        self.assertEqual(self.value(), 300)


class AssetTest(ServerTest):
    """Page routes (R-5, R-6), using a stub template so the test does not depend on the page's content."""

    TEMPLATE = '<p>n=<span data-testid="counter-value">__COUNTER_VALUE__</span></p>'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "index.html").write_text(self.TEMPLATE, encoding="utf-8")
        (root / "app.js").write_text("void 0;", encoding="utf-8")
        (root / "notes.txt").write_text("skip me", encoding="utf-8")
        self.assets = Assets(root)
        super().setUp()

    def tearDown(self):
        super().tearDown()
        self.tmp.cleanup()

    def page(self, path="/"):
        resp, data = self.call("GET", path)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "text/html; charset=utf-8")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        return data.decode("utf-8")

    def test_page_renders_live_value_on_every_request(self):
        self.assertEqual(self.page(), self.TEMPLATE.replace("__COUNTER_VALUE__", "0"))
        self.call("POST", "/_test/reset", body=b'{"value":1000000}')
        self.assertIn(">1000000</span>", self.page("/index.html"))
        self.call("POST", "/counter/increment")
        self.assertIn(">1000001</span>", self.page("/?reload=1"))
        self.assertEqual(self.value(), 1000001)  # rendering does not change the value

    def test_script_unknown_assets_and_favicon(self):
        resp, data = self.call("GET", "/static/app.js")
        self.assertEqual((resp.status, resp.getheader("Content-Type"), data),
                         (200, "application/javascript; charset=utf-8", b"void 0;"))
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        for path in ("/static/notes.txt", "/static/../app/counter.py", "/static/%2e%2e/server.py", "/static/index.html", "/app.js"):
            resp, data = self.call("GET", path)
            self.assertEqual((resp.status, "error" in json.loads(data)), (404, True), path)
        self.assertEqual(self.call("POST", "/")[0].status, 405)
        resp, data = self.call("GET", "/favicon.ico")
        self.assertEqual((resp.status, data), (204, b""))

    def test_counter_reads_are_not_cacheable(self):
        resp, _ = self.call("GET", "/counter")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_concurrent_page_loads_and_increments(self):
        with ThreadPoolExecutor(max_workers=32) as pool:
            pages = list(pool.map(lambda i: self.page() if i % 2 else self.call("POST", "/counter/increment"), range(200)))
        self.assertEqual(len(pages), 200)
        self.assertEqual(self.value(), 100)


class BundledPageTest(unittest.TestCase):
    """Whatever page app/static/ ships must carry the value token exactly once, inside counter-value."""

    def test_bundled_template(self):
        page = Assets().page
        if page is None:
            self.skipTest("app/static/index.html not present yet")
        self.assertEqual(len(page._parts), 2)
        html = page.render(42).decode("utf-8")
        self.assertEqual(html.count('data-testid="counter-value"'), 1)
        self.assertEqual(html.count('data-testid="increment-button"'), 1)

if __name__ == "__main__":
    unittest.main()
