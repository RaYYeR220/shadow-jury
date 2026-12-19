"""Engineer unit tests for the stage-4 counter service.

Run from the repository root: python -m unittest discover -s evidence/engineer/stage-4 -v
"""
import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, os.environ.get("STAGE_DIR") or os.path.join(os.path.dirname(__file__), "..", "..", "..", "stage-4"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import burst_check  # noqa: E402  (same directory)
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

    def test_increment_bodies_meaning_one(self):
        cases = [(None, {}), (b"", {"Content-Type": "application/json"}), (b"{}", {"Content-Type": "application/json"}),
                 (b'{"by": 1}', {}), (b'{"other": 9}', {"Content-Type": "text/plain"}), (b" \r\n", {})]
        for expected, (body, headers) in enumerate(cases, start=1):
            resp, data = self.call("POST", "/counter/increment", body=body, headers=headers)
            self.assertEqual((resp.status, json.loads(data)), (200, {"value": expected}), body)
            self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(self.value(), len(cases))

    def test_increment_by_amount(self):
        self.call("POST", "/_test/reset", body=b'{"value":7}')
        resp, data = self.call("POST", "/counter/increment", body=b'{"by": 5}', headers={"Content-Type": "application/json"})
        self.assertEqual((resp.status, json.loads(data)), (200, {"value": 12}))
        resp, data = self.call("POST", "/counter/increment", body=b'{"by": 1}')
        self.assertEqual(json.loads(data), {"value": 13})
        resp, data = self.call("POST", "/counter/increment", body=json.dumps({"by": 10**30}).encode())
        self.assertEqual(json.loads(data), {"value": 13 + 10**30})
        self.assertEqual(self.value(), 13 + 10**30)

    def test_invalid_by_is_400_and_changes_nothing(self):
        self.call("POST", "/_test/reset", body=b'{"value":7}')
        bad = [  # R-9 rows, in the ruling's order
            b'{"by": 0}', b'{"by": -1}', b'{"by": -1000000}',      # zero or negative
            b'{"by": "5"}', b'{"by": "x"}',                         # strings
            b'{"by": 1.5}',                                         # fraction
            b'{"by": 2.0}', b'{"by": 1e3}', b'{"by": 1E0}', b'{"by": 1e400}', b'{"by": NaN}',  # float tokens
            b'{"by": true}', b'{"by": false}',                      # bools
            b'{"by": null}',                                        # null
            b'{"by": [1]}', b'{"by": {"n": 1}}',                    # array or object
            b"junk", b'{"by": 1', b"\xff\xfe", b'{"by": 1}\xff',   # invalid JSON or non-UTF-8
            b"[]", b"5", b'"x"', b"null",                           # JSON that isn't an object
        ]
        for body in bad:
            resp, data = self.call("POST", "/counter/increment", body=body, headers={"Content-Type": "application/json"})
            self.assertEqual(resp.status, 400, body)
            self.assertIn("error", json.loads(data))
            self.assertEqual(self.value(), 7, body)
        resp, data = self.call("POST", "/counter/increment")  # the next request works normally
        self.assertEqual((resp.status, json.loads(data)), (200, {"value": 8}))

    def test_extra_keys_next_to_valid_by_are_ignored(self):
        resp, data = self.call("POST", "/counter/increment", body=b'{"by": 3, "note": "x", "by2": -1}')
        self.assertEqual((resp.status, json.loads(data)), (200, {"value": 3}))

    def test_keep_alive_survives_a_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.call("POST", "/_test/reset", body=b'{"value":7}', conn=conn)
        for body in (b'{"by": 0}', b"junk"):
            self.assertEqual(self.call("POST", "/counter/increment", body=body, conn=conn)[0].status, 400)
        resp, data = self.call("POST", "/counter/increment", body=b'{"by": 5}', conn=conn)
        self.assertEqual((resp.status, json.loads(data)), (200, {"value": 12}))
        self.assertEqual(json.loads(self.call("GET", "/counter", conn=conn)[1]), {"value": 12})
        conn.close()

    def test_burst_chain_check_rejects_a_lost_update(self):
        ok = [(200, 1, 0, 1), (200, 3, 0, 2)]
        lost = [(200, 1, 0, 1), (200, 2, 0, 2)]  # the second request's +2 was applied to a stale read
        dup = [(200, 2, 0, 2), (200, 2, 0, 2)]
        self.assertTrue(burst_check.chained(0, ok))
        self.assertFalse(burst_check.chained(0, lost))
        self.assertFalse(burst_check.chained(0, dup))

    def test_huge_values_never_break_reads(self):
        by = int("9" * 5000)
        for _ in range(12):
            self.assertEqual(self.call("POST", "/counter/increment", body=json.dumps({"by": by}).encode())[0].status, 200)
        self.assertEqual(self.value(), 12 * by)

    def test_amount_bursts_chain_exactly(self):
        for seed in (0, 7, 1_000_000):
            self.call("POST", "/_test/reset", body=json.dumps({"value": seed}).encode())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(burst_check.run(self.port, bursts=3, clients=20, seeds=["current"], amounts=True), 0)
            self.assertEqual(self.value(), seed + 3 * 210)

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


    def burst(self, clients):
        """`clients` threads, each on its own connection, released together by a barrier."""
        barrier = threading.Barrier(clients)

        def one(_):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.connect()
            barrier.wait()
            try:
                resp, data = self.call("POST", "/counter/increment", conn=conn)
                return resp.status, json.loads(data)["value"]
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=clients) as pool:
            return list(pool.map(one, range(clients)))

    def test_simultaneous_bursts_lose_nothing(self):
        for seed in (0, 7, 999_990, 0, 7, 999_990):
            resp, _ = self.call("POST", "/_test/reset", body=json.dumps({"value": seed}).encode())
            self.assertEqual(resp.status, 204)
            for round_ in range(3):
                start = seed + 20 * round_
                results = self.burst(20)
                self.assertEqual({status for status, _ in results}, {200})
                self.assertEqual(sorted(v for _, v in results), list(range(start + 1, start + 21)))
                self.assertEqual(self.value(), start + 20)

    def test_raw_socket_bursts_from_zero_and_seven(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(burst_check.run(self.port, bursts=10, clients=20, seeds=[0, 7]), 0)

    def test_large_simultaneous_burst(self):
        results = self.burst(200)
        self.assertEqual({status for status, _ in results}, {200})
        self.assertEqual(sorted(v for _, v in results), list(range(1, 201)))
        self.assertEqual(self.value(), 200)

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


class TestIdElements(HTMLParser):
    """Collects the elements carrying a data-testid, with the text directly inside each."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self.elements = []  # [testid, tag, text]
        self._open = []  # stack of (tag, element or None)

    def handle_starttag(self, tag, attrs):
        testid = dict(attrs).get("data-testid")
        element = [testid, tag, ""] if testid is not None else None
        if element:
            self.elements.append(element)
        if tag not in self.VOID:
            self._open.append((tag, element))

    def handle_endtag(self, tag):
        while self._open:
            if self._open.pop()[0] == tag:
                break

    def handle_data(self, data):
        if self._open and self._open[-1][1] is not None:
            self._open[-1][1][2] += data


class BundledPageTest(unittest.TestCase):
    """The shipped page: the value token once, inside the only counter-value element (R-6, R2.11)."""

    def test_bundled_template(self):
        page = Assets().page
        if page is None:
            self.skipTest("app/static/index.html not present yet")
        self.assertEqual(len(page._parts), 2, "__COUNTER_VALUE__ must appear exactly once")
        parser = TestIdElements()
        parser.feed(page.render(4242).decode("utf-8"))
        by_id = {}
        for testid, tag, text in parser.elements:
            by_id.setdefault(testid, []).append((tag, text))
        self.assertEqual(len(by_id.get("counter-value", [])), 1, by_id)
        self.assertEqual(len(by_id.get("increment-button", [])), 1, by_id)
        self.assertEqual(by_id["counter-value"][0][1], "4242")
        self.assertEqual(by_id["increment-button"][0][0], "button")


if __name__ == "__main__":
    unittest.main()
