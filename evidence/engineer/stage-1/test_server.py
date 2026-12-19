"""Engineer unit tests for the stage-1 counter service.

Run from the repository root: python -m unittest discover -s evidence/engineer/stage-1 -v
"""
import http.client
import json
import os
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", "stage-1"))

from app.counter import Counter  # noqa: E402
from app.server import build_server  # noqa: E402


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server = build_server("127.0.0.1", 0, Counter(0))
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


if __name__ == "__main__":
    unittest.main()
